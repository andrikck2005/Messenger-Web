from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

import auth
import events
import media
import models
import schemas
import services
import validation
from database import get_db

router = APIRouter(prefix="/api", tags=["accounts"])


@router.post("/register", response_model=schemas.UserResponse)
def register(user: schemas.UserCreate, db: Session = Depends(get_db)):
    # На входе username без «@», в базе — с «@». Никнейм при регистрации
    # повторяет username, но потом его можно менять независимо.
    username = validation.normalize_username(user.username)
    nickname = username[1:]

    existing = db.query(models.User).filter(models.User.username == username).first()
    if existing:
        raise HTTPException(status_code=409, detail="Этот username уже занят")

    new_user = models.User(
        username=username,
        nickname=nickname,
        password_hash=auth.get_password_hash(user.password),
    )
    db.add(new_user)
    try:
        db.commit()
    except IntegrityError:
        # Гонка: параллельная регистрация успела занять тот же username
        db.rollback()
        raise HTTPException(status_code=409, detail="Этот username уже занят")

    db.refresh(new_user)
    return new_user


@router.post("/login")
def login(credentials: schemas.UserLogin, db: Session = Depends(get_db)):
    username = validation.normalize_username(credentials.username)
    user = db.query(models.User).filter(models.User.username == username, models.User.deleted_at.is_(None)).first()
    if not user or not auth.verify_password(credentials.password, user.password_hash):
        # Одинаковая ошибка для несуществующего, удалённого и неверного пароля —
        # не даём возможность перечислять аккаунты.
        raise HTTPException(status_code=401, detail="Неверный username или пароль")

    # После проверки пароля клиент использует постоянный user_id без JWT.
    return {
        "user_id": user.id,
        "username": user.username,
        "nickname": user.nickname,
        "avatar_url": user.avatar_url,
        "theme": user.theme or "dark",
        "is_banned": user.is_banned,
        "ban_reason": user.ban_reason,
        "banned_at": user.banned_at,
    }


@router.post("/accounts/avatar", response_model=schemas.ProfileResponse)
async def upload_avatar(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """Загрузка аватарки: файл на диск, в users.avatar_url — относительный путь."""
    if file.content_type and not file.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="Можно загружать только изображения")

    # Читаем на байт больше лимита: превышение замечаем, не вычитывая файл целиком.
    data = await file.read(media.MAX_AVATAR_SIZE + 1)
    if len(data) > media.MAX_AVATAR_SIZE:
        raise HTTPException(status_code=413, detail="Файл больше 5 МБ")
    if not data:
        raise HTTPException(status_code=400, detail="Пустой файл")

    extension = media.detect_image_extension(data[:16])
    if extension is None:
        raise HTTPException(status_code=400, detail="Файл не является изображением")

    # Диск и база синхронные: в пуле потоков они не останавливают event loop.
    def save() -> list[int]:
        avatar_url = media.save_avatar(data, extension)
        old_avatar_url = current_user.avatar_url
        current_user.avatar_url = avatar_url
        try:
            db.commit()
        except Exception:
            # Запись в БД не удалась — только что сохранённый файл не нужен
            db.rollback()
            media.delete_avatar(avatar_url)
            raise

        db.refresh(current_user)
        # Старую картинку удаляем только после успешного коммита: если что-то
        # пойдёт не так, у пользователя останется прежний аватар.
        media.delete_avatar(old_avatar_url)
        return events.avatar_recipients(db, current_user.id)

    # Открытые клиенты обновят картинку без перезагрузки страницы
    recipients = await run_in_threadpool(save)
    background_tasks.add_task(
        events.publish,
        recipients,
        events.build_avatar_event(current_user),
    )

    return current_user


@router.post("/accounts/wallpaper", response_model=schemas.WallpaperResponse)
async def upload_wallpaper(
    file: UploadFile = File(...),
    current_user: models.User = Depends(auth.get_current_user),
):
    """Загружает обои чата. Путь клиент хранит в localStorage, база не меняется."""
    if file.content_type and not file.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="Можно загружать только изображения")

    data = await file.read(media.MAX_WALLPAPER_SIZE + 1)
    if len(data) > media.MAX_WALLPAPER_SIZE:
        raise HTTPException(status_code=413, detail="Файл больше 10 МБ")
    if not data:
        raise HTTPException(status_code=400, detail="Пустой файл")

    extension = media.detect_image_extension(data[:16])
    if extension is None:
        raise HTTPException(status_code=400, detail="Формат изображения не поддерживается")

    return {"url": await run_in_threadpool(media.save_wallpaper, data, extension)}


@router.post("/account/change-password")
def change_password(
    payload: schemas.PasswordChange,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth.get_active_user),
):
    """Проверяет текущий пароль и сохраняет новый bcrypt-хеш."""
    if not auth.verify_password(payload.current_password, current_user.password_hash):
        raise HTTPException(status_code=401, detail="Неверный текущий пароль")
    if not payload.new_password:
        raise HTTPException(status_code=400, detail="Новый пароль не может быть пустым")
    if payload.current_password == payload.new_password:
        raise HTTPException(status_code=400, detail="Новый пароль должен отличаться от текущего")

    current_user.password_hash = auth.get_password_hash(payload.new_password)
    db.commit()
    return {"status": "password_changed"}


@router.post("/account/delete")
def delete_account(
    background_tasks: BackgroundTasks,
    current_user: models.User = Depends(auth.get_active_user),
    db: Session = Depends(get_db),
):
    """Безвозвратное удаление аккаунта.

    Достаточно действующей сессии: пользователь подтверждает действие
    в диалоговом окне интерфейса. Аккаунт переходит в состояние deleted
    (tombstone), сессии инвалидируются, запускается фоновая физическая
    очистка данных.
    """
    user = services.schedule_delete_account(db, current_user)

    # Ответ отдаём сразу, а сокеты закрываем следом: клиент уже не должен
    # получать новые события, даже если соединение успело установиться раньше.
    background_tasks.add_task(events.disconnect_user_everywhere, user.id)

    return {
        "status": "deletion_scheduled",
        "user_id": user.id,
        "deleted_at": user.deleted_at.isoformat() if user.deleted_at else None,
    }


@router.get("/users", response_model=list[schemas.UserResponse])
def get_users(
    q: str = "",
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth.get_active_user),
):
    # Удалённые пользователи не видны в выдаче.
    query = db.query(models.User).filter(
        models.User.id != current_user.id,
        models.User.deleted_at.is_(None),
    )
    term = q.strip().lstrip("@")
    if term:
        # При явном поиске заблокированный аккаунт можно найти по username
        # или nickname, но в общем каталоге он не должен отображаться.
        like = f"%{term}%"
        query = query.filter(
            or_(
                models.User.username.ilike(like),
                models.User.nickname.ilike(like),
            )
        )
    else:
        query = query.filter(models.User.is_banned.is_(False))
    return query.order_by(models.User.nickname).limit(20).all()


@router.get("/users/{user_id}", response_model=schemas.ProfileResponse)
def get_user(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth.get_active_user),
):
    # Информация о любом активном пользователе по id — для панели профиля собеседника.
    # Дата рождения, био и аватарка доступны любому собеседнику в чате.
    user = db.query(models.User).filter(models.User.id == user_id, models.User.deleted_at.is_(None)).first()
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь с таким id не найден")
    return user


@router.get("/me", response_model=schemas.ProfileResponse)
def get_me(current_user: models.User = Depends(auth.get_current_user)):
    # current_user уже загружен из базы зависимостью get_current_user
    return current_user


@router.patch("/me", response_model=schemas.ProfileResponse)
def update_me(
    payload: schemas.ProfileUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    # exclude_unset: PATCH не должен затирать поля, которых нет в запросе
    data = payload.model_dump(exclude_unset=True)

    if "username" in data:
        username = validation.normalize_username(data["username"])
        if username != current_user.username:
            taken = (
                db.query(models.User)
                .filter(
                    models.User.username == username,
                    models.User.id != current_user.id,
                )
                .first()
            )
            if taken:
                raise HTTPException(status_code=409, detail="Этот username уже занят")
            current_user.username = username

    if "nickname" in data:
        current_user.nickname = validation.validate_nickname(data["nickname"])

    if "bio" in data:
        bio = (data["bio"] or "").strip()
        if len(bio) > 150:
            raise HTTPException(status_code=400, detail="Информация о себе длиннее 150 символов")
        current_user.bio = bio or None

    if "birth_date" in data:
        birth_date = data["birth_date"]
        current_user.birth_date = birth_date

    if "theme" in data:
        theme = (data["theme"] or "").strip().lower()
        if theme not in ("dark", "light"):
            raise HTTPException(status_code=400, detail="Недопустимая тема")
        current_user.theme = theme

    try:
        db.commit()
    except IntegrityError:
        # На случай гонки: username заняли между проверкой и сохранением
        db.rollback()
        raise HTTPException(status_code=409, detail="Этот username уже занят")

    db.refresh(current_user)
    return current_user
