"""Рассылка событий по WebSocket.

Модуль нужен, потому что отправка идёт двумя путями: обычным POST из приложения
и с самого сокета. Событие должно уйти подписчикам в обоих случаях, поэтому
рассылка живёт здесь, а не внутри ws-обработчика.
"""

import asyncio
import json
from datetime import datetime

from fastapi import WebSocket
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

import models
import schemas
import services


class ConnectionManager:
    def __init__(self):
        self.active: dict[int, list[WebSocket]] = {}  # user_id -> список сокетов
        # Event loop, в котором принят каждый сокет (ключ — id(ws)). В обычном
        # запуске loop один, но тестовый клиент Starlette держит каждый сокет
        # в своём loop, и отправка из чужого loop не будит получателя.
        self._loops: dict[int, asyncio.AbstractEventLoop] = {}

    async def connect(self, ws: WebSocket, user_id: int) -> bool:
        """Подключает сокет и сообщает, был ли пользователь до этого офлайн.

        Несколько вкладок одного пользователя не должны давать повторный
        «вошёл в сеть»: событие шлём только на переходе 0 → 1 сокет.
        """
        await ws.accept()
        self._loops[id(ws)] = asyncio.get_running_loop()
        was_online = bool(self.active.get(user_id))
        self.active.setdefault(user_id, []).append(ws)
        return not was_online

    def is_online(self, user_id: int) -> bool:
        return bool(self.active.get(user_id))

    def disconnect(self, user_id: int, ws: WebSocket) -> bool:
        """Убирает сокет и сообщает, ушёл ли пользователь в офлайн.

        Последняя закрытая вкладка — переход 1 → 0; тогда собеседникам нужно
        отправить событие. Пока остаётся хотя бы один сокет, пользователь онлайн.
        """
        sockets = self.active.get(user_id)
        if not sockets:
            return False
        if ws in sockets:
            sockets.remove(ws)
            self._loops.pop(id(ws), None)
        if sockets:
            return False
        self.active.pop(user_id, None)
        return True

    async def disconnect_all(self, user_id: int) -> bool:
        """Разрывает все сокеты пользователя. True — если он был в сети."""
        sockets = self.active.pop(user_id, [])
        for ws in list(sockets):
            self._loops.pop(id(ws), None)
            try:
                # WebSocket.close в Starlette — корутина: без await сокет
                # останется открытым, а клиент продолжит получать события.
                await ws.close()
            except Exception:
                pass
        return bool(sockets)

    async def send_to_users(self, user_ids: list[int], message: dict):
        payload = json.dumps(message, default=str)

        async def send(user_id: int, ws: WebSocket):
            try:
                loop = self._loops.get(id(ws))
                if loop is None or loop is asyncio.get_running_loop():
                    await ws.send_text(payload)
                else:
                    future = asyncio.run_coroutine_threadsafe(ws.send_text(payload), loop)
                    await asyncio.wrap_future(future)
            except Exception:
                self.disconnect(user_id, ws)

        # Отправляем всем сразу: медленный клиент не задерживает остальных.
        targets = [(user_id, ws) for user_id in user_ids for ws in list(self.active.get(user_id, []))]
        if targets:
            await asyncio.gather(*(send(user_id, ws) for user_id, ws in targets))

    async def send_error(self, ws: WebSocket, detail: str):
        await ws.send_text(json.dumps({"error": detail}))


manager = ConnectionManager()


def recipients_for(db: Session, msg, chat_id: int) -> list[int]:
    # В избранное сообщение видно только автору, в обычном чате — всем участникам
    if services.is_favorites(chat_id):
        return [msg.sender_id]
    return services.chat_member_ids(db, msg.chat_id)


def _event_reactions(msg) -> list[dict]:
    return [{"emoji": item.emoji, "count": item.count} for item in (getattr(msg, "reactions", None) or [])]


def build_event(msg, chat_id: int, sender_nickname: str | None) -> dict:
    return {
        "type": "message",
        "id": msg.id,
        # chat_id для избранного приходит как -1: бэк хранит NULL,
        # а клиенту удобнее знать тот же id, по которому он писал
        "chat_id": chat_id,
        "sender_id": msg.sender_id,
        "sender_nickname": sender_nickname,
        "text": msg.text,
        "media_url": msg.media_url,
        "media_urls": services.message_media_urls(msg),
        "audio_url": getattr(msg, "audio_url", None),
        "audio_duration": getattr(msg, "audio_duration", None),
        "video_note_url": getattr(msg, "video_note_url", None),
        "video_note_duration": getattr(msg, "video_note_duration", None),
        "music_url": getattr(msg, "music_url", None),
        "music_name": getattr(msg, "music_name", None),
        "music_size": getattr(msg, "music_size", None),
        "video_url": getattr(msg, "video_url", None),
        "video_name": getattr(msg, "video_name", None),
        "video_size": getattr(msg, "video_size", None),
        "video_thumbnail_url": getattr(msg, "video_thumbnail_url", None),
        # Именно isoformat, а не str: браузер не понимает "2026-10-13 10:16:18"
        # через пробел и показал бы Invalid Date. Формат совпадает с REST.
        "created_at": schemas.as_utc(msg.created_at).isoformat(),
        "reply_to_id": msg.reply_to_id,
        "reply_to_nickname": msg.reply_to_nickname,
        "reply_to_text": msg.reply_to_text,
        "edited_at": schemas.as_utc(msg.edited_at).isoformat() if msg.edited_at else None,
        "forwarded_from_nickname": msg.forwarded_from_nickname,
        "is_deleted": bool(msg.is_deleted),
        "is_pinned": bool(getattr(msg, "is_pinned", False)) and not bool(msg.is_deleted),
        "read_by_count": getattr(msg, "read_by_count", 0),
        "views_count": getattr(msg, "views_count", 0),
        "reactions": _event_reactions(msg),
    }


def build_response_event(event_type: str, msg) -> dict:
    """Событие по готовому ответу API (редактирование, заглушка удаления)."""
    return {
        "type": event_type,
        "id": msg.id,
        "chat_id": msg.chat_id,
        "sender_id": msg.sender_id,
        "sender_nickname": msg.sender_nickname,
        "text": msg.text,
        "media_url": msg.media_url,
        "media_urls": services.message_media_urls(msg),
        "audio_url": getattr(msg, "audio_url", None),
        "audio_duration": getattr(msg, "audio_duration", None),
        "video_note_url": getattr(msg, "video_note_url", None),
        "video_note_duration": getattr(msg, "video_note_duration", None),
        "music_url": getattr(msg, "music_url", None),
        "music_name": getattr(msg, "music_name", None),
        "music_size": getattr(msg, "music_size", None),
        "video_url": getattr(msg, "video_url", None),
        "video_name": getattr(msg, "video_name", None),
        "video_size": getattr(msg, "video_size", None),
        "video_thumbnail_url": getattr(msg, "video_thumbnail_url", None),
        "created_at": schemas.as_utc(msg.created_at).isoformat(),
        "reply_to_id": msg.reply_to_id,
        "reply_to_nickname": msg.reply_to_nickname,
        "reply_to_text": msg.reply_to_text,
        "edited_at": schemas.as_utc(msg.edited_at).isoformat() if msg.edited_at else None,
        "forwarded_from_nickname": msg.forwarded_from_nickname,
        "is_deleted": bool(msg.is_deleted),
        "is_pinned": bool(getattr(msg, "is_pinned", False)) and not bool(msg.is_deleted),
        "status": getattr(msg, "status", "sent"),
        "read_by_count": getattr(msg, "read_by_count", 0),
        "views_count": getattr(msg, "views_count", 0),
        "reactions": _event_reactions(msg),
    }


def build_delete_event(item) -> dict:
    """Событие удаления: для «Избранного» строку нужно просто убрать."""
    if item.removed or item.message is None:
        return {
            "type": "message_deleted",
            "id": item.id,
            "chat_id": item.chat_id,
            "removed": True,
        }

    event = build_response_event("message_deleted", item.message)
    event["removed"] = False
    return event


def build_receipt_event(
    chat_id: int,
    user_id: int,
    delivered_to: int,
    read_by: int,
    receipts: list[dict[str, int]] | None = None,
) -> dict:
    """Событие о том, что участник получил/прочитал сообщения в чате.

    delivered_to и read_by — агрегированный максимум по остальным участникам
    (сообщение доставлено/прочитано, когда до него дошёл хотя бы один).
    receipts передаёт точные отметки каждого активного участника в чате.
    """
    payload = {
        "type": "status",
        "chat_id": chat_id,
        "user_id": user_id,
        "last_delivered_message_id": delivered_to,
        "last_read_message_id": read_by,
    }
    if receipts is not None:
        payload["receipts"] = receipts
    return payload


def chat_peer_ids(db: Session, user_id: int) -> set[int]:
    """Пользователи, с которыми у данного есть общий чат.

    Каналы сюда не входят: подписчики не должны получать присутствие и
    аватарку владельца только из-за подписки, а у больших каналов такая
    рассылка была бы ещё и очень дорогой.
    """
    chat_ids = (
        db.query(models.ChatMember.chat_id)
        .join(models.Chat, models.Chat.id == models.ChatMember.chat_id)
        .filter(
            models.ChatMember.user_id == user_id,
            models.Chat.type != "channel",
        )
    )
    return {
        row.user_id
        for row in (
            db.query(models.ChatMember.user_id)
            .filter(
                models.ChatMember.chat_id.in_(chat_ids),
                models.ChatMember.user_id != user_id,
            )
            .all()
        )
    }


def related_user_ids(db: Session, user_id: int) -> list[int]:
    """Кому показать изменения профиля и присутствия этого пользователя.

    Это люди, у которых он есть в контактах (они сохранили его), и собеседники
    по общим чатам. Обратное направление здесь не нужно: если пользователь сам
    сохранил кого-то, тот ещё не видит его у себя.
    """
    recipients = {user_id}

    for row in db.query(models.Contact.user_id).filter(models.Contact.contact_user_id == user_id).all():
        recipients.add(row.user_id)

    recipients.update(chat_peer_ids(db, user_id))
    return list(recipients)


def visible_user_ids(db: Session, user_id: int) -> list[int]:
    """Кого видит сам пользователь: свои контакты и собеседники по чатам.

    Для начального снимка присутствия направление контактов обратное
    related_user_ids: пользователю нужны статусы тех, кого он сохранил.
    """
    recipients = {user_id}

    for row in db.query(models.Contact.contact_user_id).filter(models.Contact.user_id == user_id).all():
        recipients.add(row.contact_user_id)

    recipients.update(chat_peer_ids(db, user_id))
    return list(recipients)


def avatar_recipients(db: Session, user_id: int) -> list[int]:
    """Кому показать смену аватарки: сам пользователь, его контакты и собеседники."""
    return related_user_ids(db, user_id)


def online_related_ids(db: Session, user_id: int) -> list[int]:
    """Кто из видимых пользователей сейчас на связи."""
    return [uid for uid in visible_user_ids(db, user_id) if manager.is_online(uid)]


def visible_last_seen(db: Session, user_id: int) -> dict[int, datetime]:
    """Когда в последний раз были в сети видимые пользователи.

    Нужно для начального снимка: WebSocket сообщает только об изменениях,
    а «был в …» для тех, кто уже офлайн, клиент узнаёт здесь.
    """
    visible = visible_user_ids(db, user_id)
    rows = (
        db.query(models.User.id, models.User.last_seen_at)
        .filter(
            models.User.id.in_(visible),
            models.User.last_seen_at.is_not(None),
        )
        .all()
    )
    return {row.id: row.last_seen_at for row in rows}


def build_presence_event(user_id: int, online: bool, last_seen_at: datetime | None = None) -> dict:
    return {
        "type": "presence",
        "user_id": user_id,
        "online": online,
        # Для офлайна это и есть время последней активности; для онлайна —
        # момент подключения. None бывает только при удалении аккаунта.
        "last_seen_at": last_seen_at.isoformat() if last_seen_at else None,
    }


async def publish_presence(
    db: Session,
    user_id: int,
    online: bool,
    last_seen_at: datetime | None = None,
):
    """Сообщает контактам и собеседникам о входе или выходе пользователя."""
    await publish(
        related_user_ids(db, user_id),
        build_presence_event(user_id, online, last_seen_at),
    )


def build_typing_event(chat_id: int, user_id: int, nickname: str | None = None) -> dict:
    return {
        "type": "typing",
        "chat_id": chat_id,
        "user_id": user_id,
        # Имя нужно групповым чатам: в шапке показываем, кто именно печатает.
        # В личном чате клиент и так знает собеседника, но поле не мешает.
        "nickname": nickname,
    }


def typing_recipients(db: Session, user_id: int, chat_id: int) -> list[int]:
    """Кому показать «печатает…»: остальным участникам чата (не «Избранному»).

    В канале посты пишет только владелец, а подписчикам индикатор набора не
    нужен: это не переписка.
    """
    if services.is_favorites(chat_id) or services.is_channel_chat(db, chat_id):
        return []
    return [member_id for member_id in services.chat_member_ids(db, chat_id) if member_id != user_id]


async def publish_typing(
    db: Session,
    user_id: int,
    chat_id: int,
    nickname: str | None = None,
):
    """Эфемерное «печатает…» — только остальным участникам чата.

    Состояние не хранится ни в базе, ни в памяти сервера: клиент присылает
    событие, пока набирает текст, а получатель гасит индикатор по таймауту.
    """
    recipients = typing_recipients(db, user_id, chat_id)
    if not recipients:
        return

    if nickname is None:
        row = db.query(models.User.nickname).filter(models.User.id == user_id).first()
        nickname = row.nickname if row else None

    await publish(recipients, build_typing_event(chat_id, user_id, nickname))


async def disconnect_user_everywhere(user_id: int):
    """Закрывает все сокеты пользователя и сообщает, что он вышел.

    Нужно при удалении аккаунта: обработчик сокета не увидит перехода 1 → 0,
    потому что соединения уже убраны из active.
    """
    if not await manager.disconnect_all(user_id):
        return

    # Сессия запроса к этому моменту уже закрыта, поэтому открываем свою.
    from database import SessionLocal

    def load_recipients() -> list[int]:
        db = SessionLocal()
        try:
            return related_user_ids(db, user_id)
        finally:
            db.close()

    try:
        # Запросы к базе — в пуле потоков, чтобы не останавливать event loop.
        recipients = await run_in_threadpool(load_recipients)
        await publish(recipients, build_presence_event(user_id, False))
    except Exception:
        # Пользователя уже удаляют; сбой рассылки не должен ломать очистку.
        pass


def build_avatar_event(user: models.User) -> dict:
    """Событие для уже открытых клиентов: обновить аватар без перезагрузки."""
    return {
        "type": "avatar_updated",
        "user_id": user.id,
        "username": user.username,
        "nickname": user.nickname,
        "avatar_url": user.avatar_url,
    }


def build_reactions_event(chat_id: int, message_id: int, reactions: list[dict]) -> dict:
    """Событие изменения реакций на сообщение."""
    return {
        "type": "message_reactions",
        "chat_id": chat_id,
        "message_id": message_id,
        "reactions": reactions,
    }


def build_pin_event(event_type: str, msg, chat_id: int) -> dict:
    """Событие закрепления/открепления сообщения.

    Для «Избранного» msg.chat_id = NULL, поэтому клиентский -1 передаём явно.
    В событии едет полное сообщение: клиент обновит и строку в ленте,
    и полосу закреплённого над ней.
    """
    event = build_response_event(event_type, msg)
    event["chat_id"] = chat_id
    return event


def build_chat_event(chat_id: int) -> dict:
    """Группа изменилась: название, аватар или состав участников.

    Клиент по этому событию перечитывает список чатов и панель участников.
    Для личных чатов событие не отправляется.
    """
    return {
        "type": "chat_updated",
        "chat_id": chat_id,
    }


async def publish(recipients: list[int], event: dict):
    await manager.send_to_users(recipients, event)


async def publish_message(db: Session, msg, chat_id: int, sender_nickname: str | None):
    """Отправляет подписчикам чата событие о новом сообщении."""
    await publish(recipients_for(db, msg, chat_id), build_event(msg, chat_id, sender_nickname))
