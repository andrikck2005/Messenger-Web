"""Регистрация устройств для push-уведомлений."""

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import models
import push
import schemas
from auth import get_active_user
from database import get_db

router = APIRouter(prefix="/api/push", tags=["push"])

PLATFORMS = {"android", "ios"}
MAX_WEB_SUBSCRIPTIONS = 10


@router.post("/devices", status_code=204)
def register_device(
    payload: schemas.PushDeviceCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Привязывает FCM-токен к текущему пользователю.

    Токен уникален: при смене аккаунта на том же устройстве он переходит
    новому владельцу, чтобы уведомления не уходили прежнему.
    """
    token = payload.token.strip()
    if not token:
        raise HTTPException(status_code=400, detail="Пустой push-токен")
    platform = payload.platform if payload.platform in PLATFORMS else "android"

    existing = db.query(models.DeviceToken).filter(models.DeviceToken.token == token).first()
    if existing:
        existing.user_id = current_user.id
        existing.platform = platform
    else:
        db.add(
            models.DeviceToken(
                user_id=current_user.id,
                token=token,
                platform=platform,
            )
        )

    try:
        db.commit()
    except IntegrityError:
        # Параллельная регистрация того же токена — повторяем обновлением.
        db.rollback()
        existing = db.query(models.DeviceToken).filter(models.DeviceToken.token == token).first()
        if existing:
            existing.user_id = current_user.id
            existing.platform = platform
            db.commit()

    return Response(status_code=204)


@router.delete("/devices", status_code=204)
def unregister_device(
    payload: schemas.PushDeviceDelete,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Отвязывает токен: пользователь выключил уведомления или вышел."""
    db.query(models.DeviceToken).filter(
        models.DeviceToken.token == payload.token.strip(),
        models.DeviceToken.user_id == current_user.id,
    ).delete(synchronize_session=False)
    db.commit()
    return Response(status_code=204)


@router.get("/web/key")
def web_push_key():
    """Публичный VAPID-ключ для подписки браузера.

    Ключ не секретный: он нужен странице, чтобы создать подписку. Приватная
    половина остаётся на сервере.
    """
    public_key = push.web_public_key()
    if not public_key:
        raise HTTPException(status_code=503, detail="Web Push не настроен")
    return {"public_key": public_key}


@router.post("/web", status_code=204)
def register_web_push(
    payload: schemas.WebPushSubscriptionCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Привязывает подписку браузера к текущему пользователю."""
    endpoint = payload.endpoint.strip()
    p256dh_value = payload.keys.p256dh.strip()
    auth_value = payload.keys.auth.strip()

    if not endpoint.startswith("https://") or len(endpoint) > 4096:
        raise HTTPException(status_code=400, detail="Некорректный адрес push-подписки")
    if not p256dh_value or not auth_value or len(p256dh_value) > 512 or len(auth_value) > 512:
        raise HTTPException(status_code=400, detail="Некорректные ключи push-подписки")

    existing = db.query(models.WebPushSubscription).filter(models.WebPushSubscription.endpoint == endpoint).first()
    if existing:
        existing.user_id = current_user.id
        existing.p256dh = p256dh_value
        existing.auth = auth_value
    else:
        # Ограничиваем число подписок на аккаунт: старые браузеры и вкладки
        # не должны копиться бесконечно.
        subscriptions = (
            db.query(models.WebPushSubscription)
            .filter(models.WebPushSubscription.user_id == current_user.id)
            .order_by(models.WebPushSubscription.created_at.asc())
            .all()
        )
        if len(subscriptions) >= MAX_WEB_SUBSCRIPTIONS:
            for stale in subscriptions[: len(subscriptions) - MAX_WEB_SUBSCRIPTIONS + 1]:
                db.delete(stale)

        db.add(
            models.WebPushSubscription(
                user_id=current_user.id,
                endpoint=endpoint,
                p256dh=p256dh_value,
                auth=auth_value,
            )
        )

    try:
        db.commit()
    except IntegrityError:
        # Параллельная регистрация того же endpoint — повторяем обновлением.
        db.rollback()
        existing = db.query(models.WebPushSubscription).filter(models.WebPushSubscription.endpoint == endpoint).first()
        if existing:
            existing.user_id = current_user.id
            existing.p256dh = p256dh_value
            existing.auth = auth_value
            db.commit()

    return Response(status_code=204)


@router.delete("/web", status_code=204)
def unregister_web_push(
    payload: schemas.WebPushSubscriptionDelete,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Отвязывает подписку: пользователь выключил уведомления или вышел."""
    db.query(models.WebPushSubscription).filter(
        models.WebPushSubscription.endpoint == payload.endpoint.strip(),
        models.WebPushSubscription.user_id == current_user.id,
    ).delete(synchronize_session=False)
    db.commit()
    return Response(status_code=204)
