"""Push-уведомления через Firebase Cloud Messaging HTTP v1.

Мобильное приложение присылает FCM-токен на /api/push/devices, а сервер
отправляет уведомление получателям нового сообщения. Без настроенного
Firebase-проекта модуль тихо ничего не делает: чаты и WebSocket работают
как обычно.

Конфигурация (переменные окружения):

    FIREBASE_SERVICE_ACCOUNT_JSON
        JSON сервисного аккаунта целиком или путь к JSON-файлу.
    GOOGLE_APPLICATION_CREDENTIALS
        Альтернативный путь к тому же JSON (стандартная переменная Google).
    FIREBASE_PROJECT_ID
        Необязателен: по умолчанию берётся из сервисного аккаунта.

HTTP v1 требует OAuth2-токен. Его подписывает сам сервисный аккаунт
(RS256, PyJWT + cryptography), поэтому дополнительные SDK не нужны.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import jwt
from sqlalchemy import inspect

import models
from database import SessionLocal

try:
    from pywebpush import WebPushException, webpush
except ImportError:  # локальная установка без Web Push: остальное работает
    WebPushException = Exception  # type: ignore[assignment, misc]
    webpush = None  # type: ignore[assignment]

logger = logging.getLogger("messenger.push")

_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
_TOKEN_URL = "https://oauth2.googleapis.com/token"
_FCM_URL = "https://fcm.googleapis.com/v1/projects/{project_id}/messages:send"

_lock = threading.Lock()
_account_loaded = False
_account: dict | None = None
_access_token: str | None = None
_access_expires_at = 0.0

_vapid_loaded = False
_vapid: dict | None = None


def _load_account() -> dict | None:
    """Читает сервисный аккаунт один раз за жизнь процесса."""
    global _account_loaded, _account
    if _account_loaded:
        return _account
    with _lock:
        if _account_loaded:
            return _account
        _account_loaded = True

        raw = (
            os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON")
            or os.getenv("FIREBASE_SERVICE_ACCOUNT")
            or os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
        )
        if not raw:
            return None

        try:
            text = raw.strip()
            if text.startswith("{"):
                data = json.loads(text)
            else:
                with open(text, encoding="utf-8") as handle:
                    data = json.load(handle)
        except (OSError, ValueError) as error:
            logger.warning("Не удалось прочитать сервисный аккаунт Firebase: %s", error)
            return None

        if not data.get("client_email") or not data.get("private_key"):
            logger.warning("В сервисном аккаунте Firebase нет client_email/private_key")
            return None

        _account = data
        return _account


def _load_vapid() -> dict | None:
    """Читает VAPID-ключи Web Push один раз за жизнь процесса.

    Ожидается JSON с полями private_key, public_key и subject. private_key —
    base64url-представление 32-байтного ключа P-256, public_key — такой же
    base64url для несжатой точки (65 байт). Формат понимает pywebpush.
    """
    global _vapid_loaded, _vapid
    if _vapid_loaded:
        return _vapid
    with _lock:
        if _vapid_loaded:
            return _vapid
        _vapid_loaded = True

        raw = os.getenv("WEB_PUSH_VAPID_JSON") or os.getenv("WEB_PUSH_VAPID")
        if not raw:
            return None

        try:
            text = raw.strip()
            if text.startswith("{"):
                data = json.loads(text)
            else:
                with open(text, encoding="utf-8") as handle:
                    data = json.load(handle)
        except (OSError, ValueError) as error:
            logger.warning("Не удалось прочитать ключи Web Push: %s", error)
            return None

        if not data.get("private_key") or not data.get("public_key"):
            logger.warning("В ключах Web Push нет private_key/public_key")
            return None

        data.setdefault("subject", "mailto:admin@example.com")
        _vapid = data
        return _vapid


def configured() -> bool:
    return _load_account() is not None


def web_configured() -> bool:
    return webpush is not None and _load_vapid() is not None


def web_public_key() -> str | None:
    vapid = _load_vapid()
    return vapid.get("public_key") if vapid else None


def _access_token_for(account: dict) -> str | None:
    """OAuth2 access token с кэшем до истечения."""
    global _access_token, _access_expires_at
    now = time.time()
    if _access_token and now < _access_expires_at - 60:
        return _access_token

    with _lock:
        now = time.time()
        if _access_token and now < _access_expires_at - 60:
            return _access_token

        issued_at = int(now)
        try:
            assertion = jwt.encode(
                {
                    "iss": account["client_email"],
                    "scope": _SCOPE,
                    "aud": _TOKEN_URL,
                    "iat": issued_at,
                    "exp": issued_at + 3600,
                },
                account["private_key"],
                algorithm="RS256",
            )
            body = urllib.parse.urlencode(
                {
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "assertion": assertion,
                }
            ).encode()
            request = urllib.request.Request(
                _TOKEN_URL,
                data=body,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            with urllib.request.urlopen(request, timeout=10) as response:
                payload = json.load(response)
        except Exception as error:  # сеть, подпись, формат ответа
            logger.warning("Не удалось получить токен Firebase: %s", error)
            return None

        token = payload.get("access_token")
        if not token:
            logger.warning("Firebase вернул ответ без access_token")
            return None

        _access_token = token
        _access_expires_at = now + int(payload.get("expires_in", 3600))
        return token


def _send_to_token(project_id: str, access_token: str, token: str, title: str, body: str, data: dict) -> str:
    """Отправляет одно уведомление.

    Возвращает "ok", "invalid" (токен больше не действителен) или "error"
    (временная ошибка — токен надо сохранить).
    """
    message = {
        "token": token,
        "notification": {"title": title, "body": body},
        "data": {key: str(value) for key, value in data.items()},
        "android": {
            "priority": "high",
            "notification": {
                "channel_id": "messages",
                "sound": "default",
                "default_vibrate_timings": True,
            },
        },
        "apns": {
            "payload": {
                "aps": {
                    "sound": "default",
                    "badge": 1,
                    "mutable-content": 1,
                }
            }
        },
    }
    request = urllib.request.Request(
        _FCM_URL.format(project_id=project_id),
        data=json.dumps({"message": message}).encode(),
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=utf-8",
        },
    )

    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            response.read()
            return "ok"
    except urllib.error.HTTPError as error:
        try:
            detail = error.read().decode("utf-8", "replace")
        except Exception:
            detail = ""
        if error.code == 404 or "UNREGISTERED" in detail or "INVALID_ARGUMENT" in detail:
            return "invalid"
        logger.warning("FCM ответил %s: %s", error.code, detail[:300])
        return "error"
    except Exception as error:
        logger.warning("FCM недоступен: %s", error)
        return "error"


def _send_web_push(
    endpoint: str,
    p256dh: str,
    auth: str,
    title: str,
    body: str,
    data: dict,
) -> str:
    """Отправляет Web Push в браузер.

    Возвращает "ok", "invalid" (подписка отозвана) или "error" (временная
    ошибка — подписку надо сохранить).
    """
    if webpush is None:
        return "error"

    vapid = _load_vapid()
    if not vapid:
        return "error"

    payload = {"title": title, "body": body, **data}
    try:
        webpush(
            subscription_info={
                "endpoint": endpoint,
                "keys": {"p256dh": p256dh, "auth": auth},
            },
            data=json.dumps(payload, ensure_ascii=False),
            vapid_private_key=vapid["private_key"],
            vapid_claims={"sub": vapid["subject"]},
            ttl=3600,
            timeout=10,
            headers={"Urgency": "high"},
        )
        return "ok"
    except WebPushException as error:
        response = getattr(error, "response", None)
        status = getattr(response, "status_code", None)
        if status in (404, 410):
            return "invalid"
        logger.warning("Web Push ответил %s", status or "ошибкой")
        return "error"
    except Exception as error:
        logger.warning("Web Push недоступен: %s", error)
        return "error"


def revoke_all_for_user(user_id: int) -> None:
    """Удаляет все push-токены и подписки пользователя (выход/удаление)."""
    db = SessionLocal()
    try:
        db.query(models.DeviceToken).filter(models.DeviceToken.user_id == user_id).delete(synchronize_session=False)
        db.query(models.WebPushSubscription).filter(models.WebPushSubscription.user_id == user_id).delete(
            synchronize_session=False
        )
        db.commit()
    except Exception as error:
        db.rollback()
        logger.warning("Не удалось отозвать push-токены пользователя %s: %s", user_id, error)
    finally:
        db.close()


def _dispatch_push(recipient_ids: list[int], title: str, body: str, payload: dict) -> None:
    """Отправляет готовое уведомление на телефоны и в браузеры.

    Общая часть для сообщений и реакций: получателей, тексты и данные
    события формируют вызывающие функции.
    """
    if not recipient_ids:
        return

    account = _load_account()
    project_id = None
    access_token = None
    if account is not None:
        project_id = os.getenv("FIREBASE_PROJECT_ID") or account.get("project_id")
        if project_id:
            access_token = _access_token_for(account)
        else:
            logger.warning("Не задан FIREBASE_PROJECT_ID, push на телефоны пропущен")

    db = SessionLocal()
    try:
        token_rows = (
            db.query(models.DeviceToken)
            .join(models.User, models.User.id == models.DeviceToken.user_id)
            .filter(
                models.DeviceToken.user_id.in_(recipient_ids),
                models.User.is_banned.is_(False),
            )
            .all()
            if access_token
            else []
        )
        tokens = [(row.id, row.token) for row in token_rows]
        web_rows = []
        # Локальная база может не знать о подписках: Web Push тогда просто
        # пропускаем, доставка на телефоны продолжает работать.
        if inspect(db.get_bind()).has_table(models.WebPushSubscription.__tablename__):
            web_rows = (
                db.query(models.WebPushSubscription)
                .join(models.User, models.User.id == models.WebPushSubscription.user_id)
                .filter(
                    models.WebPushSubscription.user_id.in_(recipient_ids),
                    models.User.is_banned.is_(False),
                )
                .all()
            )
        web_subscriptions = [(row.id, row.endpoint, row.p256dh, row.auth) for row in web_rows]
    finally:
        db.close()

    if not tokens and not web_subscriptions:
        return

    title = (title or "Messenger").strip() or "Messenger"
    body = (body or "").strip() or "Новое уведомление"
    if len(body) > 140:
        body = body[:137].rstrip() + "…"

    payload = {**payload, "title": title, "body": body}

    invalid_ids: list[int] = []
    if access_token and project_id:
        for row_id, token in tokens:
            status = _send_to_token(project_id, access_token, token, title, body, payload)
            if status == "invalid":
                invalid_ids.append(row_id)

    invalid_web_ids: list[int] = []
    for row_id, endpoint, p256dh, auth in web_subscriptions:
        status = _send_web_push(endpoint, p256dh, auth, title, body, payload)
        if status == "invalid":
            invalid_web_ids.append(row_id)

    if invalid_ids or invalid_web_ids:
        cleanup = SessionLocal()
        try:
            if invalid_ids:
                cleanup.query(models.DeviceToken).filter(models.DeviceToken.id.in_(invalid_ids)).delete(
                    synchronize_session=False
                )
            if invalid_web_ids:
                cleanup.query(models.WebPushSubscription).filter(
                    models.WebPushSubscription.id.in_(invalid_web_ids)
                ).delete(synchronize_session=False)
            cleanup.commit()
        except Exception as error:
            cleanup.rollback()
            logger.warning("Не удалось удалить недействительные push-токены: %s", error)
        finally:
            cleanup.close()


def _unmuted_recipients(recipient_ids: list[int], chat_id: int | None) -> list[int]:
    """Убирает получателей, включивших «без звука» для этого чата.

    Настройка хранится в chat_members, поэтому её видно с любого устройства.
    При сбое базы уведомление всё же отправляем: пропустить push из-за
    временной ошибки хуже, чем показать его лишний раз.
    """
    if not recipient_ids or not chat_id or chat_id < 0:
        return recipient_ids

    db = SessionLocal()
    try:
        muted = {
            user_id
            for (user_id,) in db.query(models.ChatMember.user_id).filter(
                models.ChatMember.chat_id == chat_id,
                models.ChatMember.user_id.in_(recipient_ids),
                models.ChatMember.is_muted.is_(True),
            )
        }
    except Exception as error:
        db.rollback()
        logger.warning("Не удалось проверить «без звука» для чата %s: %s", chat_id, error)
        return recipient_ids
    finally:
        db.close()

    return [user_id for user_id in recipient_ids if user_id not in muted]


def notify_new_message(
    recipient_ids: list[int],
    chat_id: int,
    sender_nickname: str | None,
    text: str | None,
    media_url: str | None,
    message_id: int,
) -> None:
    """Отправляет push получателям сообщения (вызывается в фоне).

    Получатели, выключившие уведомления чата, пропускаются: бейдж
    непрочитанных от этого не перестаёт обновляться.
    """
    recipient_ids = _unmuted_recipients(recipient_ids, chat_id)
    if not recipient_ids:
        return

    body = (text or "").strip()
    if media_url:
        body = f"📷 {body}".strip()
    if not body:
        body = "Новое сообщение"

    _dispatch_push(
        recipient_ids,
        sender_nickname or "Messenger",
        body,
        {
            "type": "message",
            "chat_id": chat_id,
            "message_id": message_id,
        },
    )


def notify_message_reaction(
    recipient_ids: list[int],
    chat_id: int,
    message_id: int,
    actor_nickname: str | None,
    emoji: str,
    message_preview: str | None,
) -> None:
    """Сообщает автору, что другой пользователь поставил реакцию.

    Вызывается только когда реакция появилась или сменилась: снятие
    собственной реакции не должно присылать уведомление.
    """
    preview = " ".join((message_preview or "").split())
    if len(preview) > 80:
        preview = preview[:77].rstrip() + "…"

    body = f"Поставил(а) реакцию {emoji} на ваше сообщение"
    if preview:
        body = f"{body}: «{preview}»"

    recipient_ids = _unmuted_recipients(recipient_ids, chat_id)
    if not recipient_ids:
        return

    _dispatch_push(
        recipient_ids,
        actor_nickname or "Пользователь",
        body,
        {
            "type": "reaction",
            "chat_id": chat_id,
            "message_id": message_id,
            "emoji": emoji,
        },
    )
