"""Aggregated messenger statistics for the mobile client."""

import shutil

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy import desc, func, or_, text
from sqlalchemy.orm import Session

import media
import models
from auth import get_active_user
from database import get_db

router = APIRouter(prefix="/api/stats", tags=["statistics"])


@router.post("/device", status_code=204)
def register_device(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    device_id = str(payload.get("device_id", "")).strip()
    platform = str(payload.get("platform", "mobile")).strip()[:16] or "mobile"
    if len(device_id) < 8 or len(device_id) > 128:
        raise HTTPException(status_code=400, detail="Некорректный идентификатор устройства")

    db.execute(
        text(
            """
            INSERT INTO registered_devices (device_id, platform, last_user_id)
            VALUES (:device_id, :platform, :user_id)
            ON CONFLICT (device_id) DO UPDATE
            SET platform = EXCLUDED.platform,
                last_user_id = EXCLUDED.last_user_id,
                last_seen_at = CURRENT_TIMESTAMP
            """
        ),
        {"device_id": device_id, "platform": platform, "user_id": current_user.id},
    )
    db.commit()


@router.get("")
def get_statistics(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    top_rows = (
        db.query(
            models.User.id,
            models.User.username,
            models.User.nickname,
            models.User.avatar_url,
            func.count(models.Message.id).label("message_count"),
        )
        .join(models.Message, models.Message.sender_id == models.User.id)
        .filter(
            models.User.deleted_at.is_(None),
            models.Message.chat_id.isnot(None),
            or_(models.Message.is_deleted.is_(False), models.Message.is_deleted.is_(None)),
        )
        .group_by(
            models.User.id,
            models.User.username,
            models.User.nickname,
            models.User.avatar_url,
        )
        .order_by(desc("message_count"), models.User.id.asc())
        .limit(10)
        .all()
    )

    usage = shutil.disk_usage(media.UPLOADS_ROOT)
    users_count = (
        db.query(func.count(models.User.id))
        .filter(models.User.deleted_at.is_(None))
        .scalar()
        or 0
    )
    devices_count = db.execute(
        text("SELECT COUNT(*) FROM registered_devices")
    ).scalar() or 0

    return {
        "top_users": [
            {
                "user_id": row.id,
                "username": row.username,
                "nickname": row.nickname,
                "avatar_url": row.avatar_url,
                "message_count": row.message_count,
            }
            for row in top_rows
        ],
        "users_count": users_count,
        "devices_count": devices_count,
        "disk": {
            "total_bytes": usage.total,
            "used_bytes": usage.used,
            "free_bytes": usage.free,
            "used_percent": round((usage.used / usage.total) * 100, 2) if usage.total else 0,
        },
    }
