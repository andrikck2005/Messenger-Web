"""Бизнес-логика чатов, сообщений и контактов. Роутеры только разбирают HTTP и зовут сюда."""

# fmt: off



import json
from datetime import datetime, timezone
from typing import NamedTuple

from fastapi import HTTPException
from sqlalchemy import and_, case, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

import media
import models
import schemas
import validation
from constants import ALLOWED_REACTION_EMOJIS, FAVORITES_CHAT_ID, FAVORITES_TITLE

# ==========================================
# Константы удаления аккаунта
# ==========================================

DELETED_DISPLAY_NAME = "Удалённый пользователь"


# ==========================================
# Удаление аккаунта
# ==========================================


def schedule_delete_account(db: Session, user: models.User) -> models.User:
    """Помечает аккаунт удалённым (tombstone) и ставит задачу на физическую очистку.

    Подтверждение запрашивает интерфейс, поэтому здесь дополнительных проверок
    нет: достаточно действующей сессии. Идемпотентен — повторный вызов на уже
    удалённом аккаунте не создаёт новую джобу.
    """
    if user.deleted_at is not None:
        # Уже удалён — ничего не дублируем.
        return user

    # Транзакция: мягкое удаление + outbox-джоба
    user.deleted_at = datetime.now(timezone.utc)
    user.deleted_reason = "user_requested"
    # Учётные данные и персональные данные стираем сразу, не дожидаясь
    # фоновой очистки: после ответа их уже нельзя вернуть.
    user.password_hash = None
    user.bio = None
    user.birth_date = None
    user.avatar_url = None
    user.nickname = DELETED_DISPLAY_NAME  # анти-impersonation + отображение в чатах
    db.add(user)

    job = models.AccountDeletionJob(user_id=user.id, status="pending")
    db.add(job)
    db.commit()
    db.refresh(user)

    return user


# ==========================================
# Общие помощники
# ==========================================


def is_favorites(chat_id: int) -> bool:
    return chat_id == FAVORITES_CHAT_ID


def can_access_chat(db: Session, user: models.User, chat_id: int) -> bool:
    """Доступ к чату.

    Каналы публичные: читать посты может любой активный пользователь, даже
    без подписки. Писать в канал по-прежнему может только владелец — это
    проверяется отдельно при создании сообщения.
    """
    if user.deleted_at is not None:
        return False
    if is_favorites(chat_id):
        return True

    chat = db.query(models.Chat.type).filter(models.Chat.id == chat_id).first()
    if chat is not None and chat.type == "channel":
        return True

    member = (
        db.query(models.ChatMember)
        .filter(models.ChatMember.chat_id == chat_id, models.ChatMember.user_id == user.id)
        .first()
    )
    return member is not None


def is_channel_chat(db: Session, chat_id: int) -> bool:
    """True, если chat_id — канал. Для «Избранного» и несуществующих чатов False."""
    if is_favorites(chat_id):
        return False
    row = db.query(models.Chat.type).filter(models.Chat.id == chat_id).first()
    return bool(row and row.type == "channel")


def chat_member_ids(db: Session, chat_id: int) -> list[int]:
    return [row.user_id for row in db.query(models.ChatMember).filter(models.ChatMember.chat_id == chat_id).all()]


# ==========================================
# Контакты
# ==========================================


def list_contacts(db: Session, user: models.User) -> list[models.User]:
    # Удалённые пользователи не видны в контактах.
    return (
        db.query(models.User)
        .join(models.Contact, models.Contact.contact_user_id == models.User.id)
        .filter(
            models.Contact.user_id == user.id,
            models.User.deleted_at.is_(None),
        )
        .order_by(models.User.nickname)
        .all()
    )


def add_contact(db: Session, user: models.User, username: str) -> models.User:
    stored_username = validation.normalize_username(username)
    contact_user = (
        db.query(models.User).filter(models.User.username == stored_username, models.User.deleted_at.is_(None)).first()
    )
    if not contact_user:
        raise HTTPException(
            status_code=404,
            detail="Пользователь с таким именем пользователя не найден",
        )
    if contact_user.id == user.id:
        raise HTTPException(status_code=400, detail="Нельзя добавить себя в контакты")

    existing = (
        db.query(models.Contact)
        .filter(
            models.Contact.user_id == user.id,
            models.Contact.contact_user_id == contact_user.id,
        )
        .first()
    )
    if existing:
        raise HTTPException(status_code=409, detail="Этот пользователь уже в контактах")

    db.add(
        models.Contact(
            user_id=user.id,
            contact_user_id=contact_user.id,
        )
    )
    try:
        db.commit()
    except IntegrityError:
        # Гонка: контакт успели добавить параллельным запросом
        db.rollback()
        raise HTTPException(status_code=409, detail="Этот пользователь уже в контактах")

    return contact_user


# ==========================================
# Чаты
# ==========================================


def _unread_counts(db: Session, user_id: int) -> dict[int, int]:
    """Сколько входящих сообщений пользователь ещё не прочитал в каждом чате.

    Считаем не по времени, а по id: last_read_message_id — максимальный id,
    который клиент уже отметил прочитанным. Свои сообщения и удалённые не
    учитываются.
    """
    rows = (
        db.query(models.Message.chat_id, func.count(models.Message.id))
        .join(
            models.ChatMember,
            and_(
                models.ChatMember.chat_id == models.Message.chat_id,
                models.ChatMember.user_id == user_id,
            ),
        )
        .filter(
            models.Message.sender_id != user_id,
            models.Message.is_deleted.isnot(True),
            models.Message.id > func.coalesce(models.ChatMember.last_read_message_id, 0),
        )
        .group_by(models.Message.chat_id)
        .all()
    )
    return dict(rows)


def list_chats(db: Session, user: models.User) -> schemas.ChatListResponse:
    # «Избранное» — папка с копиями и заметками: настоящей строки в chats нет.
    last_favorite = (
        db.query(models.Message)
        .filter(
            models.Message.chat_id.is_(None),
            models.Message.sender_id == user.id,
            models.Message.is_deleted.isnot(True),
        )
        .order_by(models.Message.created_at.desc(), models.Message.id.desc())
        .first()
    )
    chats = [
        schemas.ChatResponse(
            id=FAVORITES_CHAT_ID,
            title=FAVORITES_TITLE,
            is_favorites=True,
            is_pinned=bool(user.favorites_is_pinned),
            pinned_at=user.favorites_pinned_at,
            last_message=(
                _message_preview(
                    last_favorite.text,
                    last_favorite.media_url,
                    last_favorite.is_deleted,
                    getattr(last_favorite, "audio_url", None),
                    getattr(last_favorite, "video_note_url", None),
                )
                if last_favorite
                else None
            ),
            last_message_at=last_favorite.created_at if last_favorite else None,
        )
    ]

    contact_ids = {
        row.contact_user_id
        for row in db.query(models.Contact.contact_user_id).filter(models.Contact.user_id == user.id).all()
    }
    unread_by_chat = _unread_counts(db, user.id)
    activity_by_chat = {
        FAVORITES_CHAT_ID: last_favorite.created_at if last_favorite else None,
    }

    last_msg = aliased(models.Message)
    rows = (
        db.query(
            models.Chat,
            last_msg.text,
            last_msg.media_url,
            last_msg.audio_url,
            last_msg.video_note_url,
            last_msg.created_at,
            last_msg.is_deleted,
            models.ChatMember.is_pinned,
            models.ChatMember.pinned_at,
            models.ChatMember.is_muted,
        )
        .join(models.ChatMember, models.ChatMember.chat_id == models.Chat.id)
        .outerjoin(
            last_msg,
            and_(
                models.Chat.last_message_id == last_msg.id,
                last_msg.is_deleted.isnot(True),
            ),
        )
        .filter(
            models.ChatMember.user_id == user.id,
            # Удалённый пользователем чат скрыт до нового сообщения.
            models.ChatMember.is_hidden.isnot(True),
        )
        .order_by(
            # Сначала закреплённые; между собой — по времени закрепления,
            # затем обычные чаты по последнему сообщению.
            case((models.ChatMember.is_pinned.is_(True), 1), else_=0).desc(),
            models.ChatMember.pinned_at.desc(),
            func.coalesce(last_msg.created_at, models.Chat.created_at).desc(),
        )
        .all()
    )
    # У групп и каналов число строк в chat_members — это участники/подписчики.
    counted_ids = [chat.id for chat, *_ in rows if chat.type in ("group", "channel")]
    member_counts = _chat_member_counts(db, counted_ids)
    private_ids = [chat.id for chat, *_ in rows if chat.type == "private"]
    peers = _private_peers(db, private_ids, user.id)

    for (
        chat,
        last_text,
        last_media,
        last_audio,
        last_video_note,
        last_at,
        last_deleted,
        is_pinned,
        pinned_at,
        is_muted,
    ) in rows:
        activity_by_chat[chat.id] = last_at or chat.created_at
        title = chat.name
        peer_id = None
        peer_username = None
        avatar_url = None
        is_contact = False
        if chat.type == "private":
            peer = peers.get(chat.id)
            if peer:
                # Удалённый собеседник отображается как «Удалённый пользователь»
                title = peer.nickname
                peer_id = peer.id
                peer_username = peer.username
                avatar_url = peer.avatar_url
                is_contact = peer.id in contact_ids
            else:
                title = chat.name or "Личный чат"
        elif chat.type == "channel":
            # Канал публичный, но в общем списке он есть только у подписчиков.
            title = chat.name or "Канал"
            avatar_url = chat.avatar_url
        else:
            # У группы нет собеседника: название и аватар хранятся в chats
            title = chat.name or "Группа"
            avatar_url = chat.avatar_url
        chats.append(
            schemas.ChatResponse(
                id=chat.id,
                title=title or "Без названия",
                is_favorites=False,
                last_message=_message_preview(
                    last_text,
                    last_media,
                    bool(last_deleted),
                    last_audio,
                    last_video_note,
                ),
                last_message_at=last_at,
                peer_id=peer_id,
                peer_username=peer_username,
                avatar_url=avatar_url,
                is_contact=is_contact,
                # В канале нет отметок о прочтении: там считаются просмотры
                # постов, поэтому бейдж непрочитанного не показываем.
                unread_count=0 if chat.type == "channel" else unread_by_chat.get(chat.id, 0),
                chat_type=chat.type,
                members_count=(member_counts.get(chat.id) if chat.type in ("group", "channel") else None),
                owner_id=chat.owner_id,
                is_subscribed=(chat.type == "channel"),
                is_pinned=bool(is_pinned),
                pinned_at=pinned_at,
                is_muted=bool(is_muted),
            )
        )

    # «Избранное» участвует в общей сортировке: закреплённые идут первыми,
    # остальные — по активности. Без сообщений папка окажется внизу.
    chats.sort(
        key=lambda chat: (
            bool(chat.is_pinned),
            chat.pinned_at.timestamp() if chat.pinned_at else float("-inf"),
            (
                activity_by_chat[chat.id].timestamp()
                if activity_by_chat.get(chat.id)
                else float("-inf")
            ),
        ),
        reverse=True,
    )
    return schemas.ChatListResponse(chats=chats)


def _chat_member_counts(db: Session, chat_ids: list[int]) -> dict[int, int]:
    """Число участников группы или подписчиков канала одним запросом."""
    if not chat_ids:
        return {}
    rows = (
        db.query(models.ChatMember.chat_id, func.count(models.ChatMember.user_id))
        .filter(models.ChatMember.chat_id.in_(chat_ids))
        .group_by(models.ChatMember.chat_id)
        .all()
    )
    return dict(rows)


def _private_peers(db: Session, chat_ids: list[int], user_id: int) -> dict[int, models.User]:
    """Собеседник в каждом личном чате одним запросом, а не запросом на чат."""
    if not chat_ids:
        return {}
    rows = (
        db.query(models.ChatMember.chat_id, models.User)
        .join(models.User, models.User.id == models.ChatMember.user_id)
        .filter(models.ChatMember.chat_id.in_(chat_ids), models.User.id != user_id)
        .all()
    )
    return dict(rows)


def _message_preview(
    text: str | None,
    media_url: str | None,
    is_deleted: bool = False,
    audio_url: str | None = None,
    video_note_url: str | None = None,
) -> str | None:
    """Превью для списка чатов: у сообщения только с картинкой текста нет."""
    if is_deleted:
        return None
    if text:
        return text
    if video_note_url:
        return "📹 Видеосообщение"
    if audio_url:
        return "🎤 Голосовое сообщение"
    if media_url:
        return "📷 Изображение"
    return None


def _like_escape(value: str) -> str:
    """Экранирует символы шаблона LIKE: запрос ищется как обычный текст."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _search_snippet(text: str, query: str, radius: int = 60) -> str:
    """Короткий фрагмент вокруг первого совпадения — для строки результатов."""
    lowered = text.lower()
    index = lowered.find(query.lower())
    if index < 0:
        # Совпадение могло быть в другом поле (например, в названии чата).
        return text[: radius * 2].strip()

    start = max(0, index - radius)
    end = min(len(text), index + len(query) + radius)
    snippet = text[start:end].strip()
    if start > 0:
        snippet = "…" + snippet
    if end < len(text):
        snippet += "…"
    return snippet


def search_chats(
    db: Session,
    user: models.User,
    query: str,
    limit: int = 50,
) -> schemas.ChatSearchResponse:
    """Ищет запрос по всему тексту сообщений во всех чатах пользователя.

    Дополнительно совпадает название чата и @username собеседника, но
    основной результат — фрагменты переписки. Поиск идёт по видимым чатам:
    скрытые и чужие переписки в выдачу не попадают.
    """
    text = (query or "").strip()
    if not text:
        return schemas.ChatSearchResponse(query="", results=[])

    pattern = f"%{_like_escape(text)}%"
    common_filters = (
        models.Message.is_deleted.isnot(True),
        models.Message.text.isnot(None),
        models.Message.text.ilike(pattern, escape="\\"),
    )

    # По каждому чату: id последнего совпадения и сколько всего совпало.
    chat_rows = (
        db.query(
            models.Message.chat_id,
            func.max(models.Message.id).label("last_id"),
            func.count(models.Message.id).label("matches"),
        )
        .join(
            models.ChatMember,
            and_(
                models.ChatMember.chat_id == models.Message.chat_id,
                models.ChatMember.user_id == user.id,
            ),
        )
        .filter(
            models.Message.chat_id.isnot(None),
            models.ChatMember.is_hidden.isnot(True),
            *common_filters,
        )
        .group_by(models.Message.chat_id)
        .order_by(func.max(models.Message.id).desc())
        .limit(limit)
        .all()
    )

    # «Избранное» живёт вне chats: это личные заметки владельца.
    favorite_last_id, favorite_matches = (
        db.query(
            func.max(models.Message.id),
            func.count(models.Message.id),
        )
        .filter(
            models.Message.chat_id.is_(None),
            models.Message.sender_id == user.id,
            *common_filters,
        )
        .one()
    )

    last_ids = [row.last_id for row in chat_rows]
    if favorite_last_id is not None:
        last_ids.append(favorite_last_id)

    latest: dict[int, tuple[models.Message, str | None]] = {}
    if last_ids:
        latest_rows = (
            db.query(models.Message, models.User.nickname)
            .join(models.User, models.User.id == models.Message.sender_id)
            .filter(models.Message.id.in_(last_ids))
            .all()
        )
        latest = {msg.id: (msg, nickname) for msg, nickname in latest_rows}

    # list_chats уже собирает названия, аватары и собеседников: не дублируем
    # правила отображения в поиске.
    visible = {chat.id: chat for chat in list_chats(db, user).chats}
    hits: list[schemas.ChatSearchResult] = []

    for row in chat_rows:
        found = latest.get(row.last_id)
        chat = visible.get(row.chat_id)
        if found is None or chat is None:
            continue
        msg, nickname = found
        hits.append(
            schemas.ChatSearchResult(
                chat=chat,
                match_type="message",
                message_id=msg.id,
                snippet=_search_snippet(msg.text or "", text),
                matched_at=msg.created_at,
                matches_count=int(row.matches),
                sender_nickname=nickname,
            )
        )

    if favorite_last_id is not None and int(favorite_matches or 0) > 0:
        found = latest.get(favorite_last_id)
        chat = visible.get(FAVORITES_CHAT_ID)
        if found is not None and chat is not None:
            msg, nickname = found
            hits.append(
                schemas.ChatSearchResult(
                    chat=chat,
                    match_type="message",
                    message_id=msg.id,
                    snippet=_search_snippet(msg.text or "", text),
                    matched_at=msg.created_at,
                    matches_count=int(favorite_matches),
                    sender_nickname=nickname,
                )
            )

    # Совпадение по названию чата или @username — тоже полезный результат,
    # даже если в переписке этого слова нет.
    needle = text.casefold()
    matched_ids = {hit.chat.id for hit in hits}
    title_hits: list[schemas.ChatSearchResult] = []
    for chat in visible.values():
        if chat.id in matched_ids:
            continue
        haystack = " ".join(
            part
            for part in (
                chat.title,
                chat.peer_username,
                f"@{chat.peer_username}" if chat.peer_username else None,
            )
            if part
        )
        if needle not in haystack.casefold():
            continue
        title_hits.append(
            schemas.ChatSearchResult(
                chat=chat,
                match_type="title",
                snippet=None,
                matched_at=chat.last_message_at,
                matches_count=0,
            )
        )

    title_hits.sort(
        key=lambda item: item.matched_at.timestamp() if item.matched_at else 0.0,
        reverse=True,
    )
    return schemas.ChatSearchResponse(
        query=text,
        results=hits + title_hits[:limit],
    )


def _require_member_row(db: Session, user: models.User, chat_id: int) -> models.ChatMember:
    """Строка членства текущего пользователя. По ней хранятся закрепление и скрытие."""
    if is_favorites(chat_id):
        raise HTTPException(status_code=400, detail="«Избранное» нельзя удалить или отключить уведомления")
    member = (
        db.query(models.ChatMember)
        .filter(
            models.ChatMember.chat_id == chat_id,
            models.ChatMember.user_id == user.id,
        )
        .first()
    )
    if member is None:
        raise HTTPException(status_code=404, detail="Чат не найден")
    return member


def set_chat_pinned(
    db: Session,
    user: models.User,
    chat_id: int,
    pinned: bool,
) -> schemas.ChatPinResponse:
    """Закрепляет или открепляет чат только у текущего пользователя."""
    if is_favorites(chat_id):
        user.favorites_is_pinned = bool(pinned)
        user.favorites_pinned_at = datetime.utcnow() if pinned else None
        db.commit()
        db.refresh(user)
        return schemas.ChatPinResponse(
            chat_id=chat_id,
            is_pinned=bool(user.favorites_is_pinned),
            pinned_at=user.favorites_pinned_at,
        )

    member = _require_member_row(db, user, chat_id)
    member.is_pinned = bool(pinned)
    member.pinned_at = datetime.utcnow() if pinned else None
    if pinned:
        # Закреплённый чат не может оставаться удалённым из списка.
        member.is_hidden = False
        member.hidden_at = None
    db.commit()
    db.refresh(member)
    return schemas.ChatPinResponse(
        chat_id=chat_id,
        is_pinned=bool(member.is_pinned),
        pinned_at=member.pinned_at,
    )


def set_chat_muted(
    db: Session,
    user: models.User,
    chat_id: int,
    muted: bool,
) -> schemas.ChatMuteResponse:
    """Включает или выключает «без звука» для текущего пользователя.

    Настройка личная: у группы и канала push отключается только у того, кто
    её включил. Непрочитанные сообщения и бейдж при этом продолжают считаться.
    """
    member = _require_member_row(db, user, chat_id)
    member.is_muted = bool(muted)
    db.commit()
    db.refresh(member)
    return schemas.ChatMuteResponse(
        chat_id=chat_id,
        is_muted=bool(member.is_muted),
    )


def hide_chat(db: Session, user: models.User, chat_id: int) -> None:
    """Убирает чат из списка текущего пользователя.

    История и сама группа/переписка не удаляются: новое сообщение снова
    покажет чат. Для полного выхода из группы есть отдельный эндпоинт.
    """
    member = _require_member_row(db, user, chat_id)
    member.is_hidden = True
    member.hidden_at = datetime.utcnow()
    member.is_pinned = False
    member.pinned_at = None
    db.commit()


def unhide_chat_members(db: Session, chat_id: int) -> None:
    """Новое сообщение возвращает чат в список тем, кто его удалил."""
    if is_favorites(chat_id):
        return
    db.query(models.ChatMember).filter(models.ChatMember.chat_id == chat_id).update(
        {
            models.ChatMember.is_hidden: False,
            models.ChatMember.hidden_at: None,
        },
        synchronize_session=False,
    )


def create_or_get_chat(db: Session, user: models.User, username: str) -> schemas.ChatResponse:
    """Создаёт личный чат с пользователем или возвращает уже существующий."""
    # Нельзя создать чат с удалённым пользователем.
    stored_username = validation.normalize_username(username)
    other = (
        db.query(models.User).filter(models.User.username == stored_username, models.User.deleted_at.is_(None)).first()
    )
    if not other:
        raise HTTPException(status_code=404, detail="Пользователь с таким username не найден")
    if other.id == user.id:
        raise HTTPException(status_code=400, detail="Нельзя создать чат с самим собой")
    blocked_by_peer = db.query(models.UserBlock).filter(
        models.UserBlock.blocker_id == other.id,
        models.UserBlock.blocked_id == user.id,
    ).first()
    if blocked_by_peer:
        raise HTTPException(
            status_code=403,
            detail={
                "code": "USER_BLOCKED",
                "message": "Этот пользователь запретил вам писать ему",
            },
        )

    pair_key = f"{min(user.id, other.id)}:{max(user.id, other.id)}"
    chat = db.query(models.Chat).filter(models.Chat.pair_key == pair_key).first()

    if not chat:
        chat = _insert_private_chat(db, pair_key, user.id, other.id)

    is_contact = (
        db.query(models.Contact)
        .filter(
            models.Contact.user_id == user.id,
            models.Contact.contact_user_id == other.id,
        )
        .first()
        is not None
    )

    return schemas.ChatResponse(
        id=chat.id,
        title=other.nickname,
        is_favorites=False,
        last_message=None,
        last_message_at=None,
        peer_id=other.id,
        peer_username=other.username,
        avatar_url=other.avatar_url,
        is_contact=is_contact,
        chat_type="private",
    )


def _insert_private_chat(db: Session, pair_key: str, first_id: int, second_id: int) -> models.Chat:
    chat = models.Chat(type="private", pair_key=pair_key)
    db.add(chat)
    try:
        db.flush()
        db.add_all(
            [
                models.ChatMember(chat_id=chat.id, user_id=first_id),
                models.ChatMember(chat_id=chat.id, user_id=second_id),
            ]
        )
        db.commit()
    except IntegrityError:
        # Гонка: параллельный запрос успел создать тот же чат раньше
        db.rollback()
        existing = db.query(models.Chat).filter(models.Chat.pair_key == pair_key).first()
        if not existing:
            raise HTTPException(status_code=409, detail="Could not create chat")
        return existing
    db.refresh(chat)
    return chat


# ==========================================
# Групповые чаты
# ==========================================


def _get_chat(db: Session, chat_id: int) -> models.Chat:
    chat = db.query(models.Chat).filter(models.Chat.id == chat_id).first()
    if not chat:
        raise HTTPException(status_code=404, detail="Чат не найден")
    return chat


def _require_group_member(db: Session, user: models.User, chat_id: int) -> models.Chat:
    """Групповой чат, в котором текущий пользователь состоит участником.

    Любого участника достаточно для смены названия/аватара и добавления
    людей. Удалять других может только владелец (см. remove_group_member).
    """
    chat = _get_chat(db, chat_id)
    if chat.type != "group":
        raise HTTPException(status_code=400, detail="Это не групповой чат")
    if not can_access_chat(db, user, chat_id):
        raise HTTPException(status_code=403, detail="Нет доступа к этому чату")
    return chat


def _group_chat_response(db: Session, chat: models.Chat) -> schemas.ChatResponse:
    count = (db.query(func.count(models.ChatMember.user_id)).filter(models.ChatMember.chat_id == chat.id).scalar()) or 0
    return schemas.ChatResponse(
        id=chat.id,
        title=chat.name or "Группа",
        avatar_url=chat.avatar_url,
        chat_type="group",
        members_count=count,
        owner_id=chat.owner_id,
    )


def _serialize_member(user: models.User) -> schemas.ChatMemberResponse:
    return schemas.ChatMemberResponse(
        id=user.id,
        nickname=user.nickname,
        avatar_url=user.avatar_url,
        username=user.username,
    )


def create_group_chat(db: Session, user: models.User, name: str, user_ids: list[int]) -> schemas.ChatResponse:
    """Создаёт группу, добавляя в неё автора и выбранных пользователей."""
    title = validation.validate_chat_name(name)

    # Себя добавляем сами; дубликаты в запросе не создают лишних строк.
    member_ids = {int(member_id) for member_id in user_ids if int(member_id) != user.id}
    if not member_ids:
        raise HTTPException(
            status_code=400,
            detail="Выберите хотя бы одного участника",
        )

    users = (
        db.query(models.User)
        .filter(
            models.User.id.in_(member_ids),
            models.User.deleted_at.is_(None),
        )
        .all()
    )
    found_ids = {member.id for member in users}
    if found_ids != member_ids:
        raise HTTPException(
            status_code=404,
            detail="Один из выбранных пользователей не найден",
        )

    chat = models.Chat(type="group", name=title, owner_id=user.id)
    db.add(chat)
    try:
        db.flush()
        db.add_all(
            [models.ChatMember(chat_id=chat.id, user_id=member_id) for member_id in sorted(member_ids | {user.id})]
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(chat)
    return _group_chat_response(db, chat)


def list_group_members(db: Session, user: models.User, chat_id: int) -> list[schemas.ChatMemberResponse]:
    _require_group_member(db, user, chat_id)
    members = (
        db.query(models.User)
        .join(models.ChatMember, models.ChatMember.user_id == models.User.id)
        .filter(models.ChatMember.chat_id == chat_id)
        .order_by(models.User.nickname)
        .all()
    )
    return [_serialize_member(member) for member in members]


def add_group_member(db: Session, user: models.User, chat_id: int, user_id: int) -> schemas.ChatMemberResponse:
    _require_group_member(db, user, chat_id)

    target = (
        db.query(models.User)
        .filter(
            models.User.id == user_id,
            models.User.deleted_at.is_(None),
        )
        .first()
    )
    if not target:
        raise HTTPException(status_code=404, detail="Пользователь не найден")

    existing = (
        db.query(models.ChatMember)
        .filter(
            models.ChatMember.chat_id == chat_id,
            models.ChatMember.user_id == user_id,
        )
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=409,
            detail="Пользователь уже состоит в группе",
        )

    db.add(models.ChatMember(chat_id=chat_id, user_id=user_id))
    try:
        db.commit()
    except IntegrityError:
        # Гонка: параллельный запрос успел добавить того же участника
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Пользователь уже состоит в группе",
        )

    return _serialize_member(target)


def _ensure_group_owner(db: Session, chat: models.Chat) -> int | None:
    """Владелец группы; если его нет или он больше не активный участник,
    группа переходит к активному участнику с наименьшим id."""
    active_members = (
        db.query(models.ChatMember.user_id)
        .join(models.User, models.User.id == models.ChatMember.user_id)
        .filter(models.ChatMember.chat_id == chat.id, models.User.deleted_at.is_(None))
    )
    if chat.owner_id is not None and active_members.filter(models.ChatMember.user_id == chat.owner_id).first():
        return chat.owner_id
    successor = active_members.order_by(models.ChatMember.user_id).first()
    chat.owner_id = successor[0] if successor else None
    return chat.owner_id


def remove_group_member(db: Session, user: models.User, chat_id: int, user_id: int) -> None:
    """Выйти из группы может любой участник, удалить другого — только владелец."""
    chat = _require_group_member(db, user, chat_id)
    if user_id != user.id and _ensure_group_owner(db, chat) != user.id:
        raise HTTPException(
            status_code=403,
            detail="Удалять участников может только владелец группы",
        )

    member = (
        db.query(models.ChatMember)
        .filter(
            models.ChatMember.chat_id == chat_id,
            models.ChatMember.user_id == user_id,
        )
        .first()
    )
    if not member:
        raise HTTPException(status_code=404, detail="Участник не найден")

    db.delete(member)
    if chat.owner_id == user_id:
        # Владелец вышел — группа не должна остаться без управления.
        db.flush()
        chat.owner_id = None
        _ensure_group_owner(db, chat)
    db.commit()


def _apply_chat_update(
    db: Session,
    chat: models.Chat,
    name: str | None,
    avatar_data: bytes | None,
    avatar_extension: str | None,
    name_validator,
) -> None:
    """Общая часть смены названия и аватара для группы и канала."""
    if name is None and avatar_data is None:
        raise HTTPException(status_code=400, detail="Нечего обновлять")

    if name is not None:
        chat.name = name_validator(name)

    old_avatar_url = chat.avatar_url
    new_avatar_url = None
    if avatar_data is not None:
        new_avatar_url = media.save_group_avatar(avatar_data, avatar_extension or ".png")
        chat.avatar_url = new_avatar_url

    try:
        db.commit()
    except Exception:
        db.rollback()
        # Файл уже записан, а строка в БД — нет: удаляем сироту.
        if new_avatar_url:
            media.delete_group_avatar(new_avatar_url)
        raise

    db.refresh(chat)
    # Старый файл удаляем только после успешного коммита
    if old_avatar_url and old_avatar_url != chat.avatar_url:
        media.delete_group_avatar(old_avatar_url)


def update_group_chat(
    db: Session,
    user: models.User,
    chat_id: int,
    name: str | None = None,
    avatar_data: bytes | None = None,
    avatar_extension: str | None = None,
) -> schemas.ChatResponse:
    """Меняет название и/или аватар группы. Доступно любому участнику."""
    chat = _require_group_member(db, user, chat_id)
    _apply_chat_update(
        db,
        chat,
        name,
        avatar_data,
        avatar_extension,
        validation.validate_chat_name,
    )
    return _group_chat_response(db, chat)


def update_chat(
    db: Session,
    user: models.User,
    chat_id: int,
    name: str | None = None,
    avatar_data: bytes | None = None,
    avatar_extension: str | None = None,
) -> schemas.ChatResponse:
    """PATCH /api/chats/{id}: группу меняет участник, канал — только владелец."""
    chat = _get_chat(db, chat_id)
    if chat.type == "channel":
        _require_channel_owner(db, user, chat_id)
        _apply_chat_update(
            db,
            chat,
            name,
            avatar_data,
            avatar_extension,
            validation.validate_channel_name,
        )
        return _channel_response(db, chat, user)
    if chat.type == "group":
        return update_group_chat(db, user, chat_id, name, avatar_data, avatar_extension)
    raise HTTPException(status_code=400, detail="Это не групповой чат и не канал")


# ==========================================
# Каналы
# ==========================================


def _channel_response(db: Session, chat: models.Chat, user: models.User) -> schemas.ChatResponse:
    count = (db.query(func.count(models.ChatMember.user_id)).filter(models.ChatMember.chat_id == chat.id).scalar()) or 0
    subscribed = (
        db.query(models.ChatMember)
        .filter(
            models.ChatMember.chat_id == chat.id,
            models.ChatMember.user_id == user.id,
        )
        .first()
        is not None
    )
    return schemas.ChatResponse(
        id=chat.id,
        title=chat.name or "Канал",
        avatar_url=chat.avatar_url,
        chat_type="channel",
        members_count=count,
        owner_id=chat.owner_id,
        is_subscribed=subscribed,
    )


def _require_channel_owner(db: Session, user: models.User, chat_id: int) -> models.Chat:
    chat = _get_chat(db, chat_id)
    if chat.type != "channel":
        raise HTTPException(status_code=400, detail="Это не канал")
    if chat.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Управлять каналом может только владелец")
    return chat


def create_channel(db: Session, user: models.User, name: str) -> schemas.ChatResponse:
    """Создаёт канал. Автор сразу становится владельцем и первым подписчиком."""
    title = validation.validate_channel_name(name)
    chat = models.Chat(type="channel", name=title, owner_id=user.id)
    db.add(chat)
    try:
        db.flush()
        db.add(models.ChatMember(chat_id=chat.id, user_id=user.id))
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(chat)
    return _channel_response(db, chat, user)


def list_channels(
    db: Session,
    user: models.User,
    query: str | None = None,
) -> schemas.ChannelListResponse:
    """Каталог публичных каналов. Подписка не требуется, чтобы их увидеть."""
    channels_query = db.query(models.Chat).filter(models.Chat.type == "channel")
    channels = channels_query.order_by(
        models.Chat.created_at.desc(),
        models.Chat.id.desc(),
    ).all()
    if query and query.strip():
        # SQLite в тестах не умеет lower() для кириллицы, поэтому поиск
        # без учёта регистра делаем в Python — каналов в каталоге немного.
        needle = query.strip().casefold()
        channels = [chat for chat in channels if needle in (chat.name or "").casefold()]
    channels = channels[:200]

    channel_ids = [chat.id for chat in channels]
    counts = _chat_member_counts(db, channel_ids)
    subscribed_ids = {
        row.chat_id
        for row in db.query(models.ChatMember.chat_id).filter(
            models.ChatMember.user_id == user.id,
            models.ChatMember.chat_id.in_(channel_ids),
        )
    }

    return schemas.ChannelListResponse(
        channels=[
            schemas.ChatResponse(
                id=chat.id,
                title=chat.name or "Канал",
                avatar_url=chat.avatar_url,
                chat_type="channel",
                members_count=counts.get(chat.id, 0),
                owner_id=chat.owner_id,
                is_subscribed=chat.id in subscribed_ids,
            )
            for chat in channels
        ]
    )


def get_channel(db: Session, user: models.User, chat_id: int) -> schemas.ChatResponse:
    chat = _get_chat(db, chat_id)
    if chat.type != "channel":
        raise HTTPException(status_code=400, detail="Это не канал")
    return _channel_response(db, chat, user)


def subscribe_channel(db: Session, user: models.User, chat_id: int) -> schemas.ChatResponse:
    """Подписка идемпотентна: повторный запрос не создаёт вторую строку."""
    chat = _get_chat(db, chat_id)
    if chat.type != "channel":
        raise HTTPException(status_code=400, detail="Это не канал")

    existing = (
        db.query(models.ChatMember)
        .filter(
            models.ChatMember.chat_id == chat_id,
            models.ChatMember.user_id == user.id,
        )
        .first()
    )
    if existing is None:
        db.add(models.ChatMember(chat_id=chat_id, user_id=user.id))
        try:
            db.commit()
        except IntegrityError:
            # Параллельный запрос уже подписал пользователя.
            db.rollback()
    return _channel_response(db, chat, user)


def list_channel_members(db: Session, user: models.User, chat_id: int) -> list[schemas.ChatMemberResponse]:
    _require_channel_owner(db, user, chat_id)
    members = (
        db.query(models.User)
        .join(models.ChatMember, models.ChatMember.user_id == models.User.id)
        .filter(
            models.ChatMember.chat_id == chat_id,
            models.User.deleted_at.is_(None),
        )
        .order_by(models.User.nickname)
        .all()
    )
    return [_serialize_member(member) for member in members]


def add_channel_member(db: Session, user: models.User, chat_id: int, user_id: int) -> schemas.ChatMemberResponse:
    _require_channel_owner(db, user, chat_id)
    target = (
        db.query(models.User)
        .filter(models.User.id == user_id, models.User.deleted_at.is_(None))
        .first()
    )
    if not target:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    existing = (
        db.query(models.ChatMember)
        .filter(models.ChatMember.chat_id == chat_id, models.ChatMember.user_id == user_id)
        .first()
    )
    if existing:
        raise HTTPException(status_code=409, detail="Пользователь уже подписан на канал")
    db.add(models.ChatMember(chat_id=chat_id, user_id=user_id))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Пользователь уже подписан на канал")
    return _serialize_member(target)


def remove_channel_member(db: Session, user: models.User, chat_id: int, user_id: int) -> None:
    _require_channel_owner(db, user, chat_id)
    if user_id == user.id:
        raise HTTPException(status_code=400, detail="Владелец не может удалить себя из канала")
    member = (
        db.query(models.ChatMember)
        .filter(models.ChatMember.chat_id == chat_id, models.ChatMember.user_id == user_id)
        .first()
    )
    if member is None:
        raise HTTPException(status_code=404, detail="Подписчик не найден")
    db.delete(member)
    db.commit()


def delete_channel(db: Session, user: models.User, chat_id: int) -> list[int]:
    chat = _require_channel_owner(db, user, chat_id)
    recipients = chat_member_ids(db, chat_id)
    avatar_url = chat.avatar_url
    _purge_chat(db, chat)
    if avatar_url:
        media.delete_group_avatar(avatar_url)
    return recipients


def unsubscribe_channel(db: Session, user: models.User, chat_id: int) -> schemas.ChatResponse:
    """Отписка. Владелец остаётся подписчиком, иначе канал потеряет автора."""
    chat = _get_chat(db, chat_id)
    if chat.type != "channel":
        raise HTTPException(status_code=400, detail="Это не канал")
    if chat.owner_id == user.id:
        raise HTTPException(status_code=400, detail="Владелец не может отписаться от своего канала")

    member = (
        db.query(models.ChatMember)
        .filter(
            models.ChatMember.chat_id == chat_id,
            models.ChatMember.user_id == user.id,
        )
        .first()
    )
    if member is not None:
        db.delete(member)
        db.commit()
    return _channel_response(db, chat, user)


# ==========================================
# Сообщения
# ==========================================


class ReceiptMember(NamedTuple):
    user_id: int
    delivered: int
    read: int


def active_receipt_members(db: Session, chat_id: int) -> list[ReceiptMember]:
    """Активные участники чата с их границами доставки и прочтения."""
    rows = (
        db.query(
            models.ChatMember.user_id,
            models.ChatMember.last_delivered_message_id,
            models.ChatMember.last_read_message_id,
        )
        .join(models.User, models.User.id == models.ChatMember.user_id)
        .filter(
            models.ChatMember.chat_id == chat_id,
            models.User.deleted_at.is_(None),
        )
        .all()
    )
    return [
        ReceiptMember(
            user_id=row[0],
            delivered=row[1] or 0,
            read=row[2] or 0,
        )
        for row in rows
    ]


def _message_receipt_state(
    msg: models.Message,
    user_id: int,
    members: list[ReceiptMember],
) -> tuple[str, int]:
    """Статус своего сообщения и число прочитавших его активных участников.

    В группе сообщение считается доставленным/прочитанным, если это сделал
    хотя бы один активный участник.
    """
    if msg.sender_id != user_id or msg.is_deleted:
        return "sent", 0
    eligible = [m for m in members if m.user_id != user_id]
    read_count = sum(1 for m in eligible if m.read >= msg.id)
    if read_count > 0:
        return "read", read_count
    if any(m.delivered >= msg.id for m in eligible):
        return "delivered", 0
    return "sent", 0


def message_media_urls(msg: models.Message) -> list[str]:
    """Все картинки сообщения: JSON-массив или одиночный media_url у старых записей."""
    raw = getattr(msg, "media_urls", None)
    # В событиях по готовому ответу API сюда приходит уже разобранный список.
    if isinstance(raw, list):
        urls = [url for url in raw if isinstance(url, str) and url]
        if urls:
            return urls
    if raw:
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, list):
            urls = [url for url in parsed if isinstance(url, str) and url]
            if urls:
                return urls
    return [msg.media_url] if msg.media_url else []


def message_media_items(msg: models.Message) -> list[dict]:
    """Return the ordered mixed media album stored as JSON."""
    raw = getattr(msg, "media_items", None)
    if not raw:
        return []
    try:
        parsed = raw if isinstance(raw, list) else json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    return [
        item for item in parsed
        if isinstance(item, dict)
        and item.get("type") in ("image", "video")
        and isinstance(item.get("url"), str)
        and item["url"]
    ]


def encode_media_urls(urls: list[str] | None) -> str | None:
    """Складывает ссылки в JSON; пустой список хранится как NULL."""
    cleaned = [url for url in urls or [] if url]
    return json.dumps(cleaned) if cleaned else None


def serialize_message(
    msg: models.Message,
    nickname: str | None,
    status: str = "sent",
    view_chat_id: int | None = None,
    views_count: int = 0,
    read_by_count: int = 0,
    reactions: list[schemas.ReactionSummary] | None = None,
    comments_count: int = 0,
) -> schemas.MessageResponse:
    # В базе у «Избранного» chat_id = NULL, а клиент работает с -1.
    chat_id = view_chat_id if view_chat_id is not None else msg.chat_id
    if chat_id is None:
        chat_id = FAVORITES_CHAT_ID

    deleted = bool(msg.is_deleted)
    return schemas.MessageResponse(
        id=msg.id,
        chat_id=chat_id,
        sender_id=msg.sender_id,
        sender_nickname=nickname,
        # У заглушки не должно быть ни текста, ни картинки, ни цитаты.
        text=None if deleted else msg.text,
        media_url=None if deleted else msg.media_url,
        media_urls=[] if deleted else message_media_urls(msg),
        media_items=[] if deleted else message_media_items(msg),
        audio_url=None if deleted else getattr(msg, "audio_url", None),
        audio_duration=None if deleted else getattr(msg, "audio_duration", None),
        video_note_url=None if deleted else getattr(msg, "video_note_url", None),
        video_note_duration=None if deleted else getattr(msg, "video_note_duration", None),
        music_url=None if deleted else getattr(msg, "music_url", None),
        music_name=None if deleted else getattr(msg, "music_name", None),
        music_size=None if deleted else getattr(msg, "music_size", None),
        video_url=None if deleted else getattr(msg, "video_url", None),
        video_name=None if deleted else getattr(msg, "video_name", None),
        video_size=None if deleted else getattr(msg, "video_size", None),
        video_thumbnail_url=None if deleted else getattr(msg, "video_thumbnail_url", None),
        created_at=msg.created_at,
        reply_to_id=None if deleted else msg.reply_to_id,
        reply_to_nickname=None if deleted else msg.reply_to_nickname,
        reply_to_text=None if deleted else msg.reply_to_text,
        edited_at=msg.edited_at,
        forwarded_from_nickname=None if deleted else msg.forwarded_from_nickname,
        is_deleted=deleted,
        is_pinned=bool(msg.is_pinned) and not deleted,
        status=status,
        read_by_count=0 if deleted else read_by_count,
        views_count=views_count,
        comments_count=comments_count,
        reactions=[] if deleted else list(reactions or []),
    )


def _message_sender_nickname(db: Session, msg: models.Message) -> str | None:
    row = db.query(models.User.nickname).filter(models.User.id == msg.sender_id).first()
    return row[0] if row else None


def _channel_title(db: Session, chat_id: int | None) -> str | None:
    """Название канала для подписи поста; None для обычных чатов."""
    if chat_id is None or is_favorites(chat_id):
        return None
    row = db.query(models.Chat.name, models.Chat.type).filter(models.Chat.id == chat_id).first()
    if row is not None and row.type == "channel":
        return row.name or "Канал"
    return None


def _view_counts(db: Session, message_ids: list[int]) -> dict[int, int]:
    if not message_ids:
        return {}
    rows = (
        db.query(models.MessageView.message_id, func.count(models.MessageView.user_id))
        .filter(models.MessageView.message_id.in_(message_ids))
        .group_by(models.MessageView.message_id)
        .all()
    )
    return dict(rows)


def _comment_counts(db: Session, message_ids: list[int]) -> dict[int, int]:
    if not message_ids:
        return {}
    rows = (
        db.query(models.MessageComment.message_id, func.count(models.MessageComment.id))
        .filter(models.MessageComment.message_id.in_(message_ids))
        .group_by(models.MessageComment.message_id)
        .all()
    )
    return dict(rows)


def _channel_post_for_comments(db: Session, message_id: int) -> models.Message:
    post = (
        db.query(models.Message)
        .join(models.Chat, models.Chat.id == models.Message.chat_id)
        .filter(
            models.Message.id == message_id,
            models.Chat.type == "channel",
            models.Message.is_deleted.isnot(True),
        )
        .first()
    )
    if post is None:
        raise HTTPException(status_code=404, detail="Публикация канала не найдена")
    return post


def list_message_comments(
    db: Session,
    user: models.User,
    message_id: int,
) -> schemas.MessageCommentsResponse:
    _channel_post_for_comments(db, message_id)
    rows = (
        db.query(models.MessageComment, models.User.nickname, models.User.avatar_url)
        .join(models.User, models.User.id == models.MessageComment.user_id)
        .filter(models.MessageComment.message_id == message_id)
        .order_by(models.MessageComment.id.asc())
        .limit(500)
        .all()
    )
    count = db.query(func.count(models.MessageComment.id)).filter(
        models.MessageComment.message_id == message_id
    ).scalar() or 0
    return schemas.MessageCommentsResponse(
        message_id=message_id,
        comments=[
            schemas.MessageCommentResponse(
                id=comment.id,
                message_id=comment.message_id,
                user_id=comment.user_id,
                nickname=nickname or "Удалённый пользователь",
                avatar_url=avatar_url,
                text=comment.text,
                created_at=comment.created_at,
            )
            for comment, nickname, avatar_url in rows
        ],
        comments_count=count,
    )


def create_message_comment(
    db: Session,
    user: models.User,
    message_id: int,
    text: str,
) -> schemas.MessageCommentResponse:
    cleaned = (text or "").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Комментарий не может быть пустым")
    if len(cleaned) > 4000:
        raise HTTPException(status_code=400, detail="Комментарий не должен превышать 4000 символов")
    _channel_post_for_comments(db, message_id)
    comment = models.MessageComment(message_id=message_id, user_id=user.id, text=cleaned)
    db.add(comment)
    db.commit()
    db.refresh(comment)
    return schemas.MessageCommentResponse(
        id=comment.id,
        message_id=message_id,
        user_id=user.id,
        nickname=user.nickname,
        avatar_url=user.avatar_url,
        text=comment.text,
        created_at=comment.created_at,
    )


def record_message_views(
    db: Session,
    user: models.User,
    message_ids: list[int],
    commit: bool = True,
) -> None:
    """Запоминает уникальные просмотры постов канала текущим пользователем.

    Повторная загрузка истории или открытие канала с другого устройства не
    увеличивает счётчик: первичный ключ (message_id, user_id) не даёт дублей.
    `commit=False` нужен, когда просмотры добавляются в общую транзакцию
    вместе с другими изменениями.
    """
    ids = sorted({int(message_id) for message_id in message_ids})
    if not ids:
        return

    existing = {
        row.message_id
        for row in db.query(models.MessageView.message_id).filter(
            models.MessageView.user_id == user.id,
            models.MessageView.message_id.in_(ids),
        )
    }
    new_views = [
        models.MessageView(message_id=message_id, user_id=user.id) for message_id in ids if message_id not in existing
    ]
    if not new_views:
        return

    db.add_all(new_views)
    if not commit:
        db.flush()
        return
    try:
        db.commit()
    except IntegrityError:
        # Параллельный запрос уже записал часть просмотров.
        db.rollback()


_REACTION_ORDER = {emoji: idx for idx, emoji in enumerate(ALLOWED_REACTION_EMOJIS)}
_REACTION_ALIASES = {"\u2764": "❤️"}


def _normalize_reaction_emoji(raw: str) -> str:
    cleaned = (raw or "").strip()
    canonical = _REACTION_ALIASES.get(cleaned, cleaned)
    if canonical not in _REACTION_ORDER:
        raise HTTPException(status_code=400, detail="Недопустимая реакция")
    return canonical


def _message_reactions_map(
    db: Session,
    message_ids: list[int],
    viewer_id: int,
) -> dict[int, list[schemas.ReactionSummary]]:
    """Сводка реакций для пачки сообщений: счётчики и отметка текущего пользователя."""
    if not message_ids:
        return {}

    rows = (
        db.query(
            models.MessageReaction.message_id,
            models.MessageReaction.emoji,
            models.MessageReaction.user_id,
        )
        .join(models.User, models.User.id == models.MessageReaction.user_id)
        .filter(
            models.MessageReaction.message_id.in_(message_ids),
            models.User.deleted_at.is_(None),
        )
        .all()
    )

    counts_by_msg: dict[int, dict[str, int]] = {}
    viewer_by_msg: dict[int, str] = {}
    for msg_id, raw_emoji, user_id in rows:
        emoji = _REACTION_ALIASES.get(raw_emoji, raw_emoji)
        counts = counts_by_msg.setdefault(msg_id, {})
        counts[emoji] = counts.get(emoji, 0) + 1
        if user_id == viewer_id:
            viewer_by_msg[msg_id] = emoji

    summaries: dict[int, list[schemas.ReactionSummary]] = {}
    for msg_id, counts in counts_by_msg.items():
        viewer_emoji = viewer_by_msg.get(msg_id)
        ordered = sorted(
            counts.items(),
            key=lambda item: (-item[1], _REACTION_ORDER.get(item[0], len(_REACTION_ORDER))),
        )
        summaries[msg_id] = [
            schemas.ReactionSummary(
                emoji=emoji,
                count=count,
                reacted=(emoji == viewer_emoji),
            )
            for emoji, count in ordered
        ]
    return summaries


def _serialize_for_user(
    db: Session,
    user: models.User,
    msg: models.Message,
    view_chat_id: int | None = None,
) -> schemas.MessageResponse:
    """Сериализация действия пользователя: ник, чат и актуальные галочки."""
    chat_id = view_chat_id if view_chat_id is not None else msg.chat_id
    channel_title = _channel_title(db, chat_id)
    read_by_count = 0
    if channel_title is not None:
        # В канале вместо автора показывается название канала.
        nickname = channel_title
        status = "sent"
        views_count = _view_counts(db, [msg.id]).get(msg.id, 0)
    else:
        nickname = user.nickname if msg.sender_id == user.id else _message_sender_nickname(db, msg)
        status = "sent"
        if chat_id not in (None, FAVORITES_CHAT_ID):
            members = active_receipt_members(db, chat_id)
            status, read_by_count = _message_receipt_state(msg, user.id, members)
        views_count = 0
    reactions = [] if msg.is_deleted else _message_reactions_map(db, [msg.id], user.id).get(msg.id, [])
    return serialize_message(
        msg,
        nickname,
        status,
        view_chat_id=chat_id,
        views_count=views_count,
        read_by_count=read_by_count,
        reactions=reactions,
        comments_count=_comment_counts(db, [msg.id]).get(msg.id, 0) if channel_title is not None else 0,
    )


def list_messages(
    db: Session,
    user: models.User,
    chat_id: int,
    limit: int = 50,
    before_id: int | None = None,
) -> list[schemas.MessageResponse]:
    """Страница истории: последние `limit` сообщений, а с `before_id` — те, что старше него."""
    if not can_access_chat(db, user, chat_id):
        raise HTTPException(status_code=403, detail="No access to this chat")

    query = db.query(models.Message, models.User.nickname).join(models.User, models.User.id == models.Message.sender_id)
    if is_favorites(chat_id):
        # «Избранное» приватно: заметки и копии принадлежат только владельцу
        query = query.filter(
            models.Message.chat_id.is_(None),
            models.Message.sender_id == user.id,
            models.Message.is_deleted.isnot(True),
        )
    else:
        query = query.filter(
            models.Message.chat_id == chat_id,
            models.Message.is_deleted.isnot(True),
        )

    if before_id is not None:
        query = query.filter(models.Message.id < before_id)

    # id растёт вместе со временем отправки, поэтому курсор по id даёт
    # стабильные страницы даже при одинаковом created_at.
    rows = query.order_by(models.Message.id.desc()).limit(limit).all()
    rows.reverse()  # в чате сообщения идут снизу вверх

    channel_title = _channel_title(db, chat_id)
    if channel_title is not None:
        # Загрузка истории канала и есть просмотр: записываем уникальные
        # просмотры для всех показанных постов, включая автора.
        visible_ids = [msg.id for msg, _nickname in rows if not msg.is_deleted]
        record_message_views(db, user, visible_ids)
        counts = _view_counts(db, visible_ids)
        comments_counts = _comment_counts(db, visible_ids)
        reactions_map = _message_reactions_map(db, visible_ids, user.id)
        return [
            serialize_message(
                msg,
                channel_title,
                "sent",
                view_chat_id=chat_id,
                views_count=counts.get(msg.id, 0),
                comments_count=comments_counts.get(msg.id, 0),
                reactions=reactions_map.get(msg.id, []),
            )
            for msg, _nickname in rows
        ]

    members: list[ReceiptMember] = []
    reactions_map: dict[int, list[schemas.ReactionSummary]] = {}
    if not is_favorites(chat_id):
        members = active_receipt_members(db, chat_id)
        active_ids = [msg.id for msg, _nickname in rows if not msg.is_deleted]
        reactions_map = _message_reactions_map(db, active_ids, user.id)

    results: list[schemas.MessageResponse] = []
    for msg, nickname in rows:
        status, read_by_count = _message_receipt_state(msg, user.id, members) if members else ("sent", 0)
        results.append(
            serialize_message(
                msg,
                nickname,
                status,
                view_chat_id=chat_id,
                read_by_count=read_by_count,
                reactions=reactions_map.get(msg.id, []),
            )
        )
    return results


def get_pinned_message(
    db: Session,
    user: models.User,
    chat_id: int,
) -> schemas.PinnedMessageResponse:
    """Закреплённое сообщение чата: одновременно закреплено не больше одного."""
    if not can_access_chat(db, user, chat_id):
        raise HTTPException(status_code=403, detail="Нет доступа к этому чату")

    query = db.query(models.Message).filter(
        models.Message.is_pinned.is_(True),
        models.Message.is_deleted.isnot(True),
    )
    if is_favorites(chat_id):
        query = query.filter(
            models.Message.chat_id.is_(None),
            models.Message.sender_id == user.id,
        )
    else:
        query = query.filter(models.Message.chat_id == chat_id)

    msg = query.order_by(models.Message.pinned_at.desc(), models.Message.id.desc()).first()
    if msg is None:
        return schemas.PinnedMessageResponse()
    return schemas.PinnedMessageResponse(
        message=_serialize_for_user(db, user, msg, view_chat_id=chat_id),
    )


def _require_pin_access(
    db: Session,
    user: models.User,
    msg: models.Message,
) -> int:
    """Проверяет право закреплять сообщение и возвращает клиентский id чата."""
    if msg.is_deleted:
        raise HTTPException(status_code=400, detail="Удалённое сообщение нельзя закрепить")

    chat_id = FAVORITES_CHAT_ID if msg.chat_id is None else msg.chat_id
    if is_favorites(chat_id):
        if msg.sender_id != user.id:
            raise HTTPException(status_code=403, detail="Нет доступа к сообщению")
        return chat_id

    if not can_access_chat(db, user, chat_id):
        raise HTTPException(status_code=403, detail="Нет доступа к этому чату")

    chat = _get_chat(db, chat_id)
    if chat.type == "channel":
        if chat.owner_id != user.id:
            raise HTTPException(
                status_code=403,
                detail="Закреплять посты в канале может только владелец",
            )
    return chat_id


def set_message_pinned(
    db: Session,
    user: models.User,
    message_id: int,
    pinned: bool,
) -> schemas.MessageResponse:
    """Закрепляет сообщение или снимает закрепление.

    В чате одновременно закреплено не больше одного сообщения: новое
    закрепление автоматически снимает предыдущее.
    """
    msg = _get_message(db, message_id)
    chat_id = _require_pin_access(db, user, msg)

    if pinned:
        current = db.query(models.Message).filter(
            models.Message.is_pinned.is_(True),
            models.Message.id != msg.id,
        )
        if is_favorites(chat_id):
            current = current.filter(
                models.Message.chat_id.is_(None),
                models.Message.sender_id == user.id,
            )
        else:
            current = current.filter(models.Message.chat_id == msg.chat_id)
        current.update(
            {
                models.Message.is_pinned: False,
                models.Message.pinned_at: None,
                models.Message.pinned_by_id: None,
            },
            synchronize_session=False,
        )
        msg.is_pinned = True
        msg.pinned_at = datetime.utcnow()
        msg.pinned_by_id = user.id
    else:
        msg.is_pinned = False
        msg.pinned_at = None
        msg.pinned_by_id = None

    db.commit()
    db.refresh(msg)
    return _serialize_for_user(db, user, msg, view_chat_id=chat_id)


def _reply_snapshot(
    db: Session,
    user: models.User,
    chat_id: int,
    reply_to_id: int | None,
) -> tuple[str | None, str | None]:
    """Проверяет оригинал и сохраняет снимок цитаты.

    Ответ разрешён и на удалённое сообщение: в цитате тогда будет заглушка.
    """
    if reply_to_id is None:
        return None, None

    row = (
        db.query(models.Message, models.User.nickname)
        .join(models.User, models.User.id == models.Message.sender_id)
        .filter(models.Message.id == reply_to_id)
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Сообщение для ответа не найдено")

    target, nickname = row
    if is_favorites(chat_id):
        # В «Избранном» можно отвечать только на свои заметки и копии
        if target.chat_id is not None or target.sender_id != user.id:
            raise HTTPException(
                status_code=404,
                detail="Сообщение для ответа не найдено",
            )
    elif target.chat_id != chat_id:
        raise HTTPException(
            status_code=400,
            detail="Нельзя ответить на сообщение из другого чата",
        )

    if target.is_deleted:
        raise HTTPException(status_code=404, detail="Сообщение не найдено")
    elif target.text:
        preview = target.text
    elif getattr(target, "video_note_url", None):
        preview = "📹 Видеосообщение"
    elif getattr(target, "audio_url", None):
        preview = "🎤 Голосовое сообщение"
    elif getattr(target, "music_url", None):
        preview = f"🎵 {getattr(target, 'music_name', None) or 'Музыка'}"
    elif getattr(target, "video_url", None):
        preview = f"📹 {getattr(target, 'video_name', None) or 'Видео'}"
    elif target.media_url:
        preview = "📷 Изображение"
    else:
        preview = ""
    return nickname, preview


def _insert_message(
    db: Session,
    user: models.User,
    chat_id: int,
    text: str | None,
    reply_to_id: int | None,
    media_url: str | None = None,
    media_urls: list[str] | None = None,
    audio_url: str | None = None,
    audio_duration: int | None = None,
    video_note_url: str | None = None,
    video_note_duration: int | None = None,
    music_url: str | None = None,
    music_name: str | None = None,
    music_size: int | None = None,
    video_url: str | None = None,
    video_name: str | None = None,
    video_size: int | None = None,
    video_thumbnail_url: str | None = None,
    reply_to_nickname: str | None = None,
    reply_to_text: str | None = None,
    forwarded_from_nickname: str | None = None,
    media_items: list[dict] | None = None,
) -> models.Message:
    ensure_private_message_allowed(db, user, chat_id)
    urls = [url for url in media_urls or [] if url]
    if not urls and media_url:
        urls = [media_url]
    # В избранном chat_id не хранится — строка в chats просто не нужна
    msg = models.Message(
        chat_id=None if is_favorites(chat_id) else chat_id,
        sender_id=user.id,
        text=text,
        media_url=urls[0] if urls else None,
        media_urls=encode_media_urls(urls),
        media_items=json.dumps(media_items, ensure_ascii=False) if media_items else None,
        audio_url=audio_url,
        audio_duration=audio_duration,
        video_note_url=video_note_url,
        video_note_duration=video_note_duration,
        music_url=music_url,
        music_name=music_name,
        music_size=music_size,
        video_url=video_url,
        video_name=video_name,
        video_size=video_size,
        video_thumbnail_url=video_thumbnail_url,
        reply_to_id=reply_to_id,
        reply_to_nickname=reply_to_nickname,
        reply_to_text=reply_to_text,
        forwarded_from_nickname=forwarded_from_nickname,
    )
    db.add(msg)
    # В PostgreSQL last_message_id обновляет триггер, но приложение не должно
    # зависеть только от него: та же логика нужна и на SQLite, и в старых базах,
    # где триггер мог не создаться. Для «Избранного» строки в chats нет.
    db.flush()
    if not is_favorites(chat_id):
        db.query(models.Chat).filter(models.Chat.id == chat_id).update(
            {models.Chat.last_message_id: msg.id},
            synchronize_session=False,
        )
        # Новое сообщение возвращает чат в список тем, кто его удалил.
        unhide_chat_members(db, chat_id)
    db.commit()
    db.refresh(msg)
    return msg


def _require_post_access(db: Session, user: models.User, chat_id: int) -> str | None:
    """Проверяет право писать в чат и возвращает название канала, если это канал.

    В обычный чат пишут участники, в канал — только владелец. Публичные
    каналы при этом остаются доступными для чтения всем.
    """
    if is_favorites(chat_id):
        return None

    chat = _get_chat(db, chat_id)
    if chat.type == "channel":
        if chat.owner_id != user.id:
            raise HTTPException(
                status_code=403,
                detail="Публиковать посты в канале может только владелец",
            )
        return chat.name or "Канал"

    if not can_access_chat(db, user, chat_id):
        raise HTTPException(status_code=403, detail="No access to this chat")
    return None


def ensure_private_message_allowed(db: Session, user: models.User, chat_id: int) -> None:
    """Запрещает входящие личные сообщения от пользователя, которого заблокировали."""
    chat = db.query(models.Chat).filter(models.Chat.id == chat_id, models.Chat.type == "private").first()
    if chat is None:
        return
    peer = db.query(models.ChatMember.user_id).filter(
        models.ChatMember.chat_id == chat_id, models.ChatMember.user_id != user.id
    ).first()
    if peer and db.query(models.UserBlock).filter(
        models.UserBlock.blocker_id == peer[0], models.UserBlock.blocked_id == user.id
    ).first():
        raise HTTPException(
            status_code=403,
            detail={
                "code": "USER_BLOCKED",
                "message": "Получатель запретил вам писать ему",
            },
        )



def create_message(
    db: Session,
    user: models.User,
    chat_id: int,
    text: str,
    reply_to_id: int | None = None,
) -> schemas.MessageResponse:
    if not text or not text.strip():
        raise HTTPException(status_code=400, detail="Message text is empty")

    ensure_private_message_allowed(db, user, chat_id)
    channel_title = _require_post_access(db, user, chat_id)
    if channel_title is not None and reply_to_id is not None:
        raise HTTPException(status_code=400, detail="В канале нельзя отвечать на посты")

    reply_nickname, reply_text = _reply_snapshot(db, user, chat_id, reply_to_id)
    msg = _insert_message(
        db,
        user,
        chat_id,
        text,
        reply_to_id,
        reply_to_nickname=reply_nickname,
        reply_to_text=reply_text,
    )
    if channel_title is not None:
        # Автор входит в число уникальных просмотревших.
        record_message_views(db, user, [msg.id])
    return serialize_message(
        msg,
        channel_title or user.nickname,
        view_chat_id=chat_id,
        views_count=1 if channel_title is not None else 0,
    )


def create_image_message(
    db: Session,
    user: models.User,
    chat_id: int,
    media_urls: list[str],
    caption: str | None = None,
    reply_to_id: int | None = None,
) -> schemas.MessageResponse:
    """Сообщение с картинками: файлы уже лежат на диске, в БД пишем только пути."""
    urls = [url for url in media_urls if url]
    if not urls:
        raise HTTPException(status_code=400, detail="Не выбрано ни одной фотографии")
    ensure_private_message_allowed(db, user, chat_id)
    channel_title = _require_post_access(db, user, chat_id)
    if channel_title is not None and reply_to_id is not None:
        raise HTTPException(status_code=400, detail="В канале нельзя отвечать на посты")

    # Подпись необязательна: у сообщения только с картинкой text остаётся NULL
    text = caption.strip() if caption and caption.strip() else None
    reply_nickname, reply_text = _reply_snapshot(db, user, chat_id, reply_to_id)
    msg = _insert_message(
        db,
        user,
        chat_id,
        text,
        reply_to_id,
        media_urls=urls,
        reply_to_nickname=reply_nickname,
        reply_to_text=reply_text,
    )
    if channel_title is not None:
        record_message_views(db, user, [msg.id])
    return serialize_message(
        msg,
        channel_title or user.nickname,
        view_chat_id=chat_id,
        views_count=1 if channel_title is not None else 0,
    )


def create_media_album_message(
    db: Session,
    user: models.User,
    chat_id: int,
    media_items: list[dict],
    caption: str | None = None,
    reply_to_id: int | None = None,
) -> schemas.MessageResponse:
    """Create one message for an ordered mixed photo/video album."""
    if not 1 <= len(media_items) <= 10:
        raise HTTPException(status_code=400, detail="Можно отправить от 1 до 10 файлов")
    ensure_private_message_allowed(db, user, chat_id)
    channel_title = _require_post_access(db, user, chat_id)
    if channel_title is not None and reply_to_id is not None:
        raise HTTPException(status_code=400, detail="В канале нельзя отвечать на посты")
    image_urls = [item["url"] for item in media_items if item.get("type") == "image"]
    text = caption.strip() if caption and caption.strip() else None
    reply_nickname, reply_text = _reply_snapshot(db, user, chat_id, reply_to_id)
    msg = _insert_message(
        db, user, chat_id, text, reply_to_id,
        media_urls=image_urls,
        media_items=media_items,
        reply_to_nickname=reply_nickname,
        reply_to_text=reply_text,
    )
    if channel_title is not None:
        record_message_views(db, user, [msg.id])
    return serialize_message(
        msg, channel_title or user.nickname,
        view_chat_id=chat_id,
        views_count=1 if channel_title is not None else 0,
    )


def create_audio_message(
    db: Session,
    user: models.User,
    chat_id: int,
    audio_url: str,
    audio_duration: int,
    reply_to_id: int | None = None,
) -> schemas.MessageResponse:
    """Голосовое сообщение: файл уже на диске, в БД — путь и длительность."""
    if not audio_url:
        raise HTTPException(status_code=400, detail="Не выбран аудиофайл")
    if audio_duration <= 0:
        raise HTTPException(status_code=400, detail="Не удалось определить длительность записи")
    if audio_duration > media.MAX_AUDIO_DURATION:
        raise HTTPException(status_code=400, detail="Голосовое сообщение длиннее 5 минут")

    ensure_private_message_allowed(db, user, chat_id)
    channel_title = _require_post_access(db, user, chat_id)
    if channel_title is not None and reply_to_id is not None:
        raise HTTPException(status_code=400, detail="В канале нельзя отвечать на посты")

    reply_nickname, reply_text = _reply_snapshot(db, user, chat_id, reply_to_id)
    msg = _insert_message(
        db,
        user,
        chat_id,
        None,
        reply_to_id,
        audio_url=audio_url,
        audio_duration=audio_duration,
        reply_to_nickname=reply_nickname,
        reply_to_text=reply_text,
    )
    if channel_title is not None:
        record_message_views(db, user, [msg.id])
    return serialize_message(
        msg,
        channel_title or user.nickname,
        view_chat_id=chat_id,
        views_count=1 if channel_title is not None else 0,
    )


def create_video_note_message(
    db: Session,
    user: models.User,
    chat_id: int,
    video_note_url: str,
    video_note_duration: int,
    reply_to_id: int | None = None,
) -> schemas.MessageResponse:
    """Видеосообщение-кружок: файл уже на диске, в БД — путь и длительность."""
    if not video_note_url:
        raise HTTPException(status_code=400, detail="Не выбран видеофайл")
    if video_note_duration <= 0:
        raise HTTPException(status_code=400, detail="Не удалось определить длительность записи")
    if video_note_duration > media.MAX_VIDEO_NOTE_DURATION:
        raise HTTPException(status_code=400, detail="Видеосообщение длиннее 1 минуты")

    ensure_private_message_allowed(db, user, chat_id)
    channel_title = _require_post_access(db, user, chat_id)
    if channel_title is not None and reply_to_id is not None:
        raise HTTPException(status_code=400, detail="В канале нельзя отвечать на посты")

    reply_nickname, reply_text = _reply_snapshot(db, user, chat_id, reply_to_id)
    msg = _insert_message(
        db,
        user,
        chat_id,
        None,
        reply_to_id,
        video_note_url=video_note_url,
        video_note_duration=video_note_duration,
        reply_to_nickname=reply_nickname,
        reply_to_text=reply_text,
    )
    if channel_title is not None:
        record_message_views(db, user, [msg.id])
    return serialize_message(
        msg,
        channel_title or user.nickname,
        view_chat_id=chat_id,
        views_count=1 if channel_title is not None else 0,
    )


def create_music_message(
    db: Session,
    user: models.User,
    chat_id: int,
    music_url: str,
    music_name: str,
    music_size: int,
    caption: str | None = None,
    reply_to_id: int | None = None,
) -> schemas.MessageResponse:
    """Обычный музыкальный файл: сам файл уже сохранён на диске."""
    if not music_url or not music_name:
        raise HTTPException(status_code=400, detail="Не выбран музыкальный файл")
    ensure_private_message_allowed(db, user, chat_id)
    channel_title = _require_post_access(db, user, chat_id)
    if channel_title is not None and reply_to_id is not None:
        raise HTTPException(status_code=400, detail="В канале нельзя отвечать на посты")

    text = caption.strip() if caption and caption.strip() else music_name
    reply_nickname, reply_text = _reply_snapshot(db, user, chat_id, reply_to_id)
    msg = _insert_message(
        db, user, chat_id, text, reply_to_id,
        music_url=music_url, music_name=music_name, music_size=music_size,
        reply_to_nickname=reply_nickname, reply_to_text=reply_text,
    )
    if channel_title is not None:
        record_message_views(db, user, [msg.id])
    return serialize_message(
        msg, channel_title or user.nickname,
        view_chat_id=chat_id,
        views_count=1 if channel_title is not None else 0,
    )


def create_video_message(
    db: Session,
    user: models.User,
    chat_id: int,
    video_url: str,
    video_name: str,
    video_size: int,
    video_thumbnail_url: str,
    caption: str | None = None,
    reply_to_id: int | None = None,
) -> schemas.MessageResponse:
    """Обычное видео с кадром-превью, подготовленным клиентом."""
    if not video_url or not video_name or not video_thumbnail_url:
        raise HTTPException(status_code=400, detail="Не удалось подготовить видео")
    ensure_private_message_allowed(db, user, chat_id)
    channel_title = _require_post_access(db, user, chat_id)
    if channel_title is not None and reply_to_id is not None:
        raise HTTPException(status_code=400, detail="В канале нельзя отвечать на посты")

    text = caption.strip() if caption and caption.strip() else video_name
    reply_nickname, reply_text = _reply_snapshot(db, user, chat_id, reply_to_id)
    msg = _insert_message(
        db, user, chat_id, text, reply_to_id,
        video_url=video_url, video_name=video_name, video_size=video_size,
        video_thumbnail_url=video_thumbnail_url,
        reply_to_nickname=reply_nickname, reply_to_text=reply_text,
    )
    if channel_title is not None:
        record_message_views(db, user, [msg.id])
    return serialize_message(
        msg, channel_title or user.nickname,
        view_chat_id=chat_id,
        views_count=1 if channel_title is not None else 0,
    )


def _get_message(db: Session, message_id: int) -> models.Message:
    msg = db.query(models.Message).filter(models.Message.id == message_id).first()
    if not msg:
        raise HTTPException(status_code=404, detail="Message not found")
    return msg


def view_message(db: Session, user: models.User, message_id: int) -> schemas.MessageViewResponse:
    """Отмечает просмотр поста канала и возвращает актуальный счётчик.

    Нужен для постов, пришедших по WebSocket: история записывает просмотры
    сама, а только что показанный пост отмечается этим запросом.
    """
    msg = _get_message(db, message_id)
    if msg.chat_id is None or msg.is_deleted:
        raise HTTPException(status_code=400, detail="Это не пост канала")
    if not is_channel_chat(db, msg.chat_id):
        raise HTTPException(status_code=400, detail="Это не пост канала")
    if not can_access_chat(db, user, msg.chat_id):
        raise HTTPException(status_code=403, detail="Нет доступа к каналу")

    record_message_views(db, user, [msg.id])
    count = _view_counts(db, [msg.id]).get(msg.id, 0)
    return schemas.MessageViewResponse(message_id=msg.id, views_count=count)


def _require_own_message(db: Session, user: models.User, msg: models.Message) -> None:
    if msg.sender_id != user.id:
        raise HTTPException(
            status_code=403,
            detail="Можно изменять и удалять только свои сообщения",
        )
    if msg.chat_id is not None and not can_access_chat(db, user, msg.chat_id):
        raise HTTPException(status_code=403, detail="Нет доступа к этому чату")


def edit_message(
    db: Session,
    user: models.User,
    message_id: int,
    text: str | None,
    new_media_url: str | None = None,
) -> schemas.MessageResponse:
    """Правит текст/подпись и при необходимости заменяет картинку."""
    msg = _get_message(db, message_id)
    _require_own_message(db, user, msg)
    if msg.is_deleted:
        raise HTTPException(status_code=400, detail="Удалённое сообщение нельзя изменить")
    if msg.forwarded_from_nickname is not None:
        raise HTTPException(
            status_code=400,
            detail="Пересланное сообщение нельзя изменить",
        )

    normalized_text = text.strip() if text and text.strip() else None
    resulting_media = new_media_url or msg.media_url
    if not normalized_text and not resulting_media:
        raise HTTPException(status_code=400, detail="Сообщение не может быть пустым")

    msg.text = normalized_text
    if new_media_url:
        # Замена картинки снова делает сообщение одиночным. Старый файл не
        # удаляем: на него могут ссылаться пересланные копии.
        msg.media_url = new_media_url
        msg.media_urls = encode_media_urls([new_media_url])
    msg.edited_at = datetime.utcnow()
    db.commit()
    db.refresh(msg)

    return _serialize_for_user(db, user, msg)



def _message_attachment_urls(msg: models.Message) -> set[str]:
    urls = set(message_media_urls(msg))
    if msg.media_url:
        urls.add(msg.media_url)
    urls.update(
        item["url"]
        for item in message_media_items(msg)
        if isinstance(item.get("url"), str) and item["url"]
    )
    for field in (
        "audio_url", "video_note_url", "music_url",
        "video_url", "video_thumbnail_url",
    ):
        value = getattr(msg, field, None)
        if isinstance(value, str) and value:
            urls.add(value)
    return urls


def _delete_message_media_url(url: str) -> None:
    """Вызывает только штатный удалитель для принадлежащих приложению файлов."""
    if url.startswith(media.IMAGES_URL_PREFIX + "/"):
        media.delete_image(url)
    elif url.startswith(media.AUDIO_URL_PREFIX + "/"):
        media.delete_audio(url)
    elif url.startswith(media.VIDEO_NOTES_URL_PREFIX + "/"):
        media.delete_video_note(url)
    elif url.startswith(media.MUSIC_URL_PREFIX + "/"):
        media.delete_music(url)
    elif url.startswith(media.VIDEOS_URL_PREFIX + "/"):
        media.delete_video(url)
    elif url.startswith(media.VIDEO_THUMBNAILS_URL_PREFIX + "/"):
        media.delete_video_thumbnail(url)


def _delete_unreferenced_message_media(db: Session, candidate_urls: set[str]) -> None:
    if not candidate_urls:
        return
    referenced: set[str] = set()
    for remaining in db.query(models.Message).all():
        referenced.update(_message_attachment_urls(remaining))
    for url in candidate_urls - referenced:
        _delete_message_media_url(url)


def _purge_chat(db: Session, chat: models.Chat) -> None:
    """Физически удаляет историю, связи и файлы чата, не затрагивая аккаунты."""
    messages = db.query(models.Message).filter(models.Message.chat_id == chat.id).all()
    message_ids = [msg.id for msg in messages]
    media_urls: set[str] = set()
    for msg in messages:
        media_urls.update(_message_attachment_urls(msg))

    if message_ids:
        db.query(models.Message).filter(
            models.Message.reply_to_id.in_(message_ids)
        ).update(
            {
                models.Message.reply_to_id: None,
                models.Message.reply_to_nickname: None,
                models.Message.reply_to_text: None,
            },
            synchronize_session=False,
        )
        db.query(models.Chat).filter(
            models.Chat.last_message_id.in_(message_ids)
        ).update({models.Chat.last_message_id: None}, synchronize_session=False)
        db.query(models.MessageReaction).filter(
            models.MessageReaction.message_id.in_(message_ids)
        ).delete(synchronize_session=False)
        db.query(models.MessageView).filter(
            models.MessageView.message_id.in_(message_ids)
        ).delete(synchronize_session=False)
        db.query(models.MessageComment).filter(
            models.MessageComment.message_id.in_(message_ids)
        ).delete(synchronize_session=False)
        db.query(models.Message).filter(
            models.Message.id.in_(message_ids)
        ).delete(synchronize_session=False)

    db.query(models.ChatMember).filter(
        models.ChatMember.chat_id == chat.id
    ).delete(synchronize_session=False)
    db.query(models.Chat).filter(models.Chat.id == chat.id).update(
        {models.Chat.last_message_id: None}, synchronize_session=False
    )
    db.delete(chat)
    db.commit()
    _delete_unreferenced_message_media(db, media_urls)


def delete_chat(db: Session, user: models.User, chat_id: int) -> list[int]:
    """Личный чат удаляется у обоих участников; группы по-прежнему скрываются локально."""
    chat = _get_chat(db, chat_id)
    _require_member_row(db, user, chat_id)
    if chat.type != "private":
        hide_chat(db, user, chat_id)
        return [user.id]
    recipients = chat_member_ids(db, chat_id)
    _purge_chat(db, chat)
    return recipients


def delete_messages(db: Session, user: models.User, message_ids: list[int]) -> list[schemas.MessageRemovedResponse]:
    """Безвозвратно удаляет сообщения и их вложения."""
    ids: list[int] = []
    for raw_id in message_ids:
        message_id = int(raw_id)
        if message_id not in ids:
            ids.append(message_id)
    if not ids:
        raise HTTPException(status_code=400, detail="Не выбрано ни одного сообщения")

    rows = db.query(models.Message).filter(models.Message.id.in_(ids)).all()
    by_id = {msg.id: msg for msg in rows}
    if len(by_id) != len(ids):
        raise HTTPException(status_code=404, detail="Сообщение не найдено")

    ordered = [by_id[message_id] for message_id in ids]
    for msg in ordered:
        _require_own_message(db, user, msg)
        if msg.is_deleted:
            raise HTTPException(status_code=404, detail="Сообщение не найдено")

    media_urls: set[str] = set()
    affected_chats: set[int] = set()
    results: list[schemas.MessageRemovedResponse] = []
    for msg in ordered:
        media_urls.update(_message_attachment_urls(msg))
        if msg.chat_id is not None:
            affected_chats.add(msg.chat_id)
        results.append(
            schemas.MessageRemovedResponse(
                id=msg.id,
                chat_id=msg.chat_id if msg.chat_id is not None else FAVORITES_CHAT_ID,
                removed=True,
                message=None,
            )
        )

    db.query(models.Message).filter(
        models.Message.reply_to_id.in_(ids)
    ).update(
        {
            models.Message.reply_to_id: None,
            models.Message.reply_to_nickname: None,
            models.Message.reply_to_text: None,
        },
        synchronize_session=False,
    )
    db.query(models.Chat).filter(
        models.Chat.last_message_id.in_(ids)
    ).update({models.Chat.last_message_id: None}, synchronize_session=False)
    db.query(models.MessageReaction).filter(
        models.MessageReaction.message_id.in_(ids)
    ).delete(synchronize_session=False)
    db.query(models.MessageView).filter(
        models.MessageView.message_id.in_(ids)
    ).delete(synchronize_session=False)
    db.query(models.MessageComment).filter(
        models.MessageComment.message_id.in_(ids)
    ).delete(synchronize_session=False)
    db.query(models.Message).filter(
        models.Message.id.in_(ids)
    ).delete(synchronize_session=False)

    for affected_chat_id in affected_chats:
        latest_id = (
            db.query(models.Message.id)
            .filter(models.Message.chat_id == affected_chat_id)
            .order_by(models.Message.id.desc())
            .first()
        )
        db.query(models.Chat).filter(
            models.Chat.id == affected_chat_id
        ).update(
            {models.Chat.last_message_id: latest_id[0] if latest_id else None},
            synchronize_session=False,
        )

    db.commit()
    _delete_unreferenced_message_media(db, media_urls)
    return results


def _unique_positive_ids(values: list[int], label: str) -> list[int]:
    result: list[int] = []
    for raw in values:
        value = int(raw)
        if value not in result:
            result.append(value)
    if not result:
        raise HTTPException(status_code=400, detail=f"Не выбрано: {label}")
    return result


def forward_messages(
    db: Session,
    user: models.User,
    message_ids: list[int],
    chat_ids: list[int],
    keep_reply: bool = False,
) -> list[schemas.MessageResponse]:
    """Пересылает каждое сообщение в каждый выбранный чат (N × M копий)."""
    ids = _unique_positive_ids(message_ids, "сообщения")
    targets = _unique_positive_ids(chat_ids, "чаты")

    # Пересылка тоже создаёт новое сообщение и подчиняется личной блокировке.
    for target in targets:
        ensure_private_message_allowed(db, user, target)

    # Для канала это ещё и проверка, что пересылает владелец: подписчик
    # не должен получить право публиковать чужие посты.
    target_titles = {target: _require_post_access(db, user, target) for target in targets}

    rows = (
        db.query(models.Message, models.User.nickname)
        .join(models.User, models.User.id == models.Message.sender_id)
        .filter(models.Message.id.in_(ids))
        .all()
    )
    by_id = {msg.id: (msg, nickname) for msg, nickname in rows}
    if len(by_id) != len(ids):
        raise HTTPException(status_code=404, detail="Сообщение не найдено")

    ordered = [by_id[message_id] for message_id in ids]
    for source, _nickname in ordered:
        if source.is_deleted:
            raise HTTPException(
                status_code=400,
                detail="Удалённое сообщение нельзя переслать",
            )
        if source.chat_id is None:
            if source.sender_id != user.id:
                raise HTTPException(status_code=403, detail="Нет доступа к сообщению")
        elif not can_access_chat(db, user, source.chat_id):
            raise HTTPException(status_code=403, detail="Нет доступа к сообщению")

    created: list[tuple[models.Message, int]] = []
    for target in targets:
        for source, nickname in ordered:
            # forwarded_from_nickname — немедленный отправитель оригинала,
            # даже если тот сам был переслан раньше. Для поста канала
            # подписываем источник названием канала, а не именем владельца.
            source_label = _channel_title(db, source.chat_id) or nickname
            source_urls = message_media_urls(source)
            msg = models.Message(
                chat_id=None if is_favorites(target) else target,
                sender_id=user.id,
                text=source.text,
                media_url=source_urls[0] if source_urls else None,
                media_urls=encode_media_urls(source_urls),
                audio_url=getattr(source, "audio_url", None),
                audio_duration=getattr(source, "audio_duration", None),
                video_note_url=getattr(source, "video_note_url", None),
                video_note_duration=getattr(source, "video_note_duration", None),
                music_url=getattr(source, "music_url", None),
                music_name=getattr(source, "music_name", None),
                music_size=getattr(source, "music_size", None),
                video_url=getattr(source, "video_url", None),
                video_name=getattr(source, "video_name", None),
                video_size=getattr(source, "video_size", None),
                video_thumbnail_url=getattr(source, "video_thumbnail_url", None),
                reply_to_id=None,
                reply_to_nickname=source.reply_to_nickname if keep_reply else None,
                reply_to_text=source.reply_to_text if keep_reply else None,
                forwarded_from_nickname=source_label,
            )
            db.add(msg)
            created.append((msg, target))

    try:
        db.flush()
        for target in targets:
            unhide_chat_members(db, target)
        channel_messages = [(msg, target) for msg, target in created if target_titles[target] is not None]
        if channel_messages:
            # Автор тоже входит в число просмотревших свои посты.
            record_message_views(
                db,
                user,
                [msg.id for msg, _target in channel_messages],
                commit=False,
            )
        counts = _view_counts(db, [msg.id for msg, _target in channel_messages])
        responses = [
            serialize_message(
                msg,
                target_titles[target] or user.nickname,
                "sent",
                view_chat_id=target,
                views_count=counts.get(msg.id, 0),
            )
            for msg, target in created
        ]
        db.commit()
    except Exception:
        db.rollback()
        raise
    return responses


def update_message_receipt(
    db: Session,
    user: models.User,
    chat_id: int,
    message_id: int,
    mark_read: bool,
) -> models.ChatMember:
    """Продвигает отметку доставки/прочтения участника чата.

    Отметки только растут: запоздавший запрос за старое сообщение не откатит
    прогресс, достигнутый, например, при открытии чата.
    """
    if is_channel_chat(db, chat_id):
        # В канале нет переписки и галочек: активность читателей считается
        # уникальными просмотрами постов, а не доставкой и прочтением.
        raise HTTPException(status_code=400, detail="В канале нет отметок о прочтении")

    member = (
        db.query(models.ChatMember)
        .filter(
            models.ChatMember.chat_id == chat_id,
            models.ChatMember.user_id == user.id,
        )
        .first()
    )
    if not member:
        raise HTTPException(status_code=403, detail="No access to this chat")

    message = (
        db.query(models.Message.id)
        .filter(
            models.Message.id == message_id,
            models.Message.chat_id == chat_id,
            models.Message.is_deleted == False,
        )
        .first()
    )
    if not message:
        raise HTTPException(status_code=404, detail="Message not found")

    # Обновление в одном UPDATE защищает от гонки двух вкладок: меньшая отметка
    # никогда не перезапишет большую (CASE работает одинаково в Postgres и SQLite).
    delivered = case(
        (func.coalesce(models.ChatMember.last_delivered_message_id, 0) < message_id, message_id),
        else_=func.coalesce(models.ChatMember.last_delivered_message_id, 0),
    )
    values = {models.ChatMember.last_delivered_message_id: delivered}
    if mark_read:
        values[models.ChatMember.last_read_message_id] = case(
            (func.coalesce(models.ChatMember.last_read_message_id, 0) < message_id, message_id),
            else_=func.coalesce(models.ChatMember.last_read_message_id, 0),
        )

    db.query(models.ChatMember).filter(
        models.ChatMember.chat_id == chat_id,
        models.ChatMember.user_id == user.id,
    ).update(values, synchronize_session=False)
    db.commit()

    return (
        db.query(models.ChatMember)
        .filter(
            models.ChatMember.chat_id == chat_id,
            models.ChatMember.user_id == user.id,
        )
        .one()
    )


def get_message_readers(
    db: Session,
    user: models.User,
    message_id: int,
) -> schemas.MessageReadersResponse:
    """Возвращает активных участников чата, прочитавших своё сообщение."""
    msg = _get_message(db, message_id)
    if msg.chat_id is None:
        if msg.sender_id != user.id:
            raise HTTPException(status_code=403, detail="Нет доступа к сообщению")
        raise HTTPException(status_code=400, detail="В «Избранном» нет отметок о прочтении")

    if not can_access_chat(db, user, msg.chat_id):
        raise HTTPException(status_code=403, detail="No access to this chat")
    if is_channel_chat(db, msg.chat_id):
        raise HTTPException(status_code=400, detail="В канале нет отметок о прочтении")
    if msg.sender_id != user.id:
        raise HTTPException(
            status_code=403,
            detail="Список прочитавших доступен только отправителю сообщения",
        )
    if msg.is_deleted:
        raise HTTPException(
            status_code=400,
            detail="Для удалённого сообщения список прочитавших недоступен",
        )

    rows = (
        db.query(models.User, models.ChatMember)
        .join(models.ChatMember, models.ChatMember.user_id == models.User.id)
        .filter(
            models.ChatMember.chat_id == msg.chat_id,
            models.ChatMember.user_id != msg.sender_id,
            models.User.deleted_at.is_(None),
        )
        .order_by(models.User.nickname, models.User.id)
        .all()
    )
    readers = [
        schemas.MessageReaderResponse(
            id=member_user.id,
            nickname=member_user.nickname,
            username=member_user.username,
            avatar_url=member_user.avatar_url,
        )
        for member_user, member in rows
        if (member.last_read_message_id or 0) >= msg.id
    ]
    return schemas.MessageReadersResponse(
        message_id=msg.id,
        chat_id=msg.chat_id,
        total_eligible=len(rows),
        readers=readers,
    )


def reaction_notification_target(db: Session, message_id: int) -> tuple[int, str | None]:
    """Автор сообщения и понятное превью для push о новой реакции."""
    msg = _get_message(db, message_id)
    preview = (msg.text or "").strip()
    if msg.video_note_url:
        preview = "📹 Видеосообщение"
    elif msg.audio_url:
        preview = "🎤 Голосовое сообщение"
    elif message_media_urls(msg):
        preview = f"📷 {preview}".strip() if preview else "📷 Изображение"
    return msg.sender_id, preview or None


def toggle_message_reaction(
    db: Session,
    user: models.User,
    message_id: int,
    raw_emoji: str,
) -> schemas.MessageReactionResult:
    """Ставит, заменяет или снимает реакцию текущего пользователя (одна на сообщение)."""
    emoji = _normalize_reaction_emoji(raw_emoji)
    msg = _get_message(db, message_id)
    if msg.chat_id is None:
        if msg.sender_id != user.id:
            raise HTTPException(status_code=403, detail="Нет доступа к сообщению")
        raise HTTPException(status_code=400, detail="В «Избранном» реакции недоступны")

    chat = _get_chat(db, msg.chat_id)
    member = (
        db.query(models.ChatMember)
        .filter(
            models.ChatMember.chat_id == msg.chat_id,
            models.ChatMember.user_id == user.id,
        )
        .first()
    )
    if member is None:
        if chat.type == "channel":
            raise HTTPException(status_code=403, detail="Подпишитесь на канал, чтобы ставить реакции")
        raise HTTPException(status_code=403, detail="No access to this chat")

    if msg.is_deleted:
        raise HTTPException(status_code=400, detail="На удалённое сообщение нельзя поставить реакцию")

    existing = (
        db.query(models.MessageReaction)
        .filter(
            models.MessageReaction.message_id == msg.id,
            models.MessageReaction.user_id == user.id,
        )
        .first()
    )
    if existing is not None:
        if _REACTION_ALIASES.get(existing.emoji, existing.emoji) == emoji:
            db.delete(existing)
            active_emoji: str | None = None
        else:
            existing.emoji = emoji
            existing.created_at = datetime.utcnow()
            active_emoji = emoji
        db.commit()
    else:
        db.add(models.MessageReaction(message_id=msg.id, user_id=user.id, emoji=emoji))
        try:
            db.commit()
            active_emoji = emoji
        except IntegrityError:
            db.rollback()
            row = (
                db.query(models.MessageReaction)
                .filter(
                    models.MessageReaction.message_id == msg.id,
                    models.MessageReaction.user_id == user.id,
                )
                .first()
            )
            if row is not None and _REACTION_ALIASES.get(row.emoji, row.emoji) == emoji:
                db.delete(row)
                active_emoji = None
            elif row is not None:
                row.emoji = emoji
                row.created_at = datetime.utcnow()
                active_emoji = emoji
            else:
                db.add(models.MessageReaction(message_id=msg.id, user_id=user.id, emoji=emoji))
                active_emoji = emoji
            db.commit()

    reactions = _message_reactions_map(db, [msg.id], user.id).get(msg.id, [])
    return schemas.MessageReactionResult(
        message_id=msg.id,
        chat_id=msg.chat_id,
        active_emoji=active_emoji,
        reactions=reactions,
    )


def get_message_reactions(
    db: Session,
    user: models.User,
    message_id: int,
) -> schemas.MessageReactionsListResponse:
    """Возвращает авторов реакций на сообщение (для личных и групповых чатов)."""
    msg = _get_message(db, message_id)
    if msg.chat_id is None:
        if msg.sender_id != user.id:
            raise HTTPException(status_code=403, detail="Нет доступа к сообщению")
        raise HTTPException(status_code=400, detail="В «Избранном» реакции недоступны")

    if not can_access_chat(db, user, msg.chat_id):
        raise HTTPException(status_code=403, detail="No access to this chat")
    if is_channel_chat(db, msg.chat_id):
        raise HTTPException(status_code=403, detail="Список отреагировавших недоступен в каналах")
    if msg.is_deleted:
        raise HTTPException(status_code=400, detail="Для удалённого сообщения реакции недоступны")

    rows = (
        db.query(models.User, models.MessageReaction)
        .join(models.MessageReaction, models.MessageReaction.user_id == models.User.id)
        .filter(
            models.MessageReaction.message_id == msg.id,
            models.User.deleted_at.is_(None),
        )
        .order_by(models.MessageReaction.created_at.desc(), models.User.id.asc())
        .all()
    )
    authors = [
        schemas.MessageReactionAuthorResponse(
            id=react_user.id,
            nickname=react_user.nickname,
            username=react_user.username,
            avatar_url=react_user.avatar_url,
            emoji=_REACTION_ALIASES.get(reaction.emoji, reaction.emoji),
            reacted_at=reaction.created_at,
        )
        for react_user, reaction in rows
    ]
    summaries = _message_reactions_map(db, [msg.id], user.id).get(msg.id, [])
    return schemas.MessageReactionsListResponse(
        message_id=msg.id,
        chat_id=msg.chat_id,
        total_count=len(authors),
        summaries=summaries,
        authors=authors,
    )
# fmt: on
