import bcrypt
from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session

import models
from database import get_db

# bcrypt учитывает только первые 72 байта пароля, а bcrypt 5 на более длинном
# пароле бросает ValueError. Обрезаем одинаково при хешировании и проверке,
# иначе пользователь с длинным паролем зарегистрируется, но не сможет войти.
BCRYPT_MAX_BYTES = 72


def _password_bytes(password: str) -> bytes:
    return password.encode("utf-8")[:BCRYPT_MAX_BYTES]


def verify_password(plain_password: str, hashed_password: str | None) -> bool:
    if not hashed_password:
        return False
    try:
        return bcrypt.checkpw(
            _password_bytes(plain_password),
            hashed_password.encode("utf-8"),
        )
    except ValueError:
        # Повреждённый хеш в базе
        return False


def get_password_hash(password: str) -> str:
    return bcrypt.hashpw(_password_bytes(password), bcrypt.gensalt()).decode("utf-8")


def get_current_user(
    account_id: int | None = Header(default=None, alias="X-User-ID"),
    db: Session = Depends(get_db),
) -> models.User:
    """Resolve the selected account by its public id; this is not authentication."""
    if account_id is None or account_id <= 0:
        raise HTTPException(status_code=401, detail="X-User-ID header is required")
    user = (
        db.query(models.User)
        .filter(models.User.id == account_id, models.User.deleted_at.is_(None))
        .first()
    )
    if not user:
        raise HTTPException(status_code=401, detail="Account not found")
    return user


def get_active_user(user: models.User = Depends(get_current_user)) -> models.User:
    if user.is_banned:
        raise HTTPException(
            status_code=403,
            detail={
                "code": "ACCOUNT_BANNED",
                "reason": user.ban_reason or "Причина не указана",
            },
        )
    return user
