from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

import events
import media
import models
import schemas
import services
from auth import get_active_user
from database import get_db

router = APIRouter(prefix="/api/chats", tags=["chats"])


def _publish_receipt(
    background_tasks: BackgroundTasks,
    db: Session,
    chat_id: int,
    user_id: int,
    *,
    notify_actor: bool = False,
) -> None:
    """Сообщает собеседникам актуальные отметки доставки и прочтения в чате.

    Для каждого получателя отправляем максимум по остальным активным участникам
    (в группе сообщение становится доставленным/прочитанным, когда до него дошёл
    хотя бы один собеседник) и точный снимок receipts.
    """
    members = services.active_receipt_members(db, chat_id)
    for recipient in members:
        if not notify_actor and recipient.user_id == user_id:
            continue
        others = [m for m in members if m.user_id != recipient.user_id]
        if not others and not notify_actor:
            continue
        delivered = max((m.delivered for m in others), default=0)
        read = max((m.read for m in others), default=0)
        receipts = [
            {
                "user_id": m.user_id,
                "last_delivered_message_id": m.delivered,
                "last_read_message_id": m.read,
            }
            for m in others
        ]
        event = events.build_receipt_event(chat_id, user_id, delivered, read, receipts=receipts)
        background_tasks.add_task(events.publish, [recipient.user_id], event)


@router.get("", response_model=schemas.ChatListResponse)
def get_chats(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    return services.list_chats(db, current_user)


@router.get("/search", response_model=schemas.ChatSearchResponse)
def search_chats(
    q: str = Query("", max_length=100),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Поиск по всей истории: текст сообщений, названия чатов и @username."""
    return services.search_chats(db, current_user, q)


@router.post("", response_model=schemas.ChatResponse)
def create_chat(
    payload: schemas.ChatCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    return services.create_or_get_chat(db, current_user, payload.username)


@router.post("/group", response_model=schemas.ChatResponse)
def create_group_chat(
    payload: schemas.GroupChatCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Создать групповой чат: название плюс список id участников."""
    chat = services.create_group_chat(db, current_user, payload.name, payload.user_ids)
    background_tasks.add_task(
        events.publish,
        services.chat_member_ids(db, chat.id),
        events.build_chat_event(chat.id),
    )
    return chat


# ==========================================
# Каналы
# ==========================================


@router.post("/channels", response_model=schemas.ChatResponse)
def create_channel(
    payload: schemas.ChannelCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Создать канал. Автор становится владельцем и первым подписчиком."""
    chat = services.create_channel(db, current_user, payload.name)
    background_tasks.add_task(
        events.publish,
        [current_user.id],
        events.build_chat_event(chat.id),
    )
    return chat


@router.get("/channels", response_model=schemas.ChannelListResponse)
def list_channels(
    query: str | None = None,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Каталог публичных каналов с поиском по названию."""
    return services.list_channels(db, current_user, query)


@router.get("/channels/{chat_id}", response_model=schemas.ChatResponse)
def get_channel(
    chat_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    return services.get_channel(db, current_user, chat_id)


@router.delete("/channels/{chat_id}", status_code=204)
def delete_channel(
    chat_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    recipients = services.delete_channel(db, current_user, chat_id)
    background_tasks.add_task(events.publish, recipients, events.build_chat_event(chat_id))
    return Response(status_code=204)


@router.get("/channels/{chat_id}/members", response_model=list[schemas.ChatMemberResponse])
def get_channel_members(
    chat_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    return services.list_channel_members(db, current_user, chat_id)


@router.post("/channels/{chat_id}/members", response_model=schemas.ChatMemberResponse)
def add_channel_member(
    chat_id: int,
    payload: schemas.ChatMemberAdd,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    member = services.add_channel_member(db, current_user, chat_id, payload.user_id)
    background_tasks.add_task(events.publish, [payload.user_id], events.build_chat_event(chat_id))
    return member


@router.delete("/channels/{chat_id}/members/{user_id}", status_code=204)
def remove_channel_member(
    chat_id: int,
    user_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    services.remove_channel_member(db, current_user, chat_id, user_id)
    background_tasks.add_task(events.publish, [user_id], events.build_chat_event(chat_id))
    return Response(status_code=204)


@router.post("/{chat_id}/subscribe", response_model=schemas.ChatResponse)
def subscribe_channel(
    chat_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Подписаться на канал. Повторная подписка ничего не меняет."""
    chat = services.subscribe_channel(db, current_user, chat_id)
    background_tasks.add_task(
        events.publish,
        [current_user.id],
        events.build_chat_event(chat_id),
    )
    return chat


@router.delete("/{chat_id}/subscribe", response_model=schemas.ChatResponse)
def unsubscribe_channel(
    chat_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Отписаться от канала. Владелец остаётся подписчиком."""
    chat = services.unsubscribe_channel(db, current_user, chat_id)
    background_tasks.add_task(
        events.publish,
        [current_user.id],
        events.build_chat_event(chat_id),
    )
    return chat


@router.get(
    "/{chat_id}/members",
    response_model=list[schemas.ChatMemberResponse],
)
def get_group_members(
    chat_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    return services.list_group_members(db, current_user, chat_id)


@router.post(
    "/{chat_id}/members",
    response_model=schemas.ChatMemberResponse,
)
def add_group_member(
    chat_id: int,
    payload: schemas.ChatMemberAdd,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    member = services.add_group_member(db, current_user, chat_id, payload.user_id)
    background_tasks.add_task(
        events.publish,
        services.chat_member_ids(db, chat_id),
        events.build_chat_event(chat_id),
    )
    return member


@router.delete("/{chat_id}/members/{user_id}", status_code=204)
def remove_group_member(
    chat_id: int,
    user_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    # Получателей считаем до удаления: выбывший участник тоже должен
    # получить событие и убрать группу из своего списка чатов.
    recipients = services.chat_member_ids(db, chat_id)
    services.remove_group_member(db, current_user, chat_id, user_id)
    background_tasks.add_task(
        events.publish,
        recipients,
        events.build_chat_event(chat_id),
    )
    _publish_receipt(background_tasks, db, chat_id, user_id, notify_actor=True)
    return Response(status_code=204)


@router.patch("/{chat_id}", response_model=schemas.ChatResponse)
async def update_group_chat(
    chat_id: int,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Изменить название и/или аватар группы или канала.

    Группу может менять любой участник, канал — только владелец.
    Поддерживаются оба формата:
      * `application/json` — `{"name": "Название"}`;
      * `multipart/form-data` — поля `name` и `file` (или `avatar`).
    """
    name: str | None = None
    file = None
    content_type = (request.headers.get("content-type") or "").lower()

    if "application/json" in content_type:
        try:
            payload = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="Некорректный JSON")
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Некорректный JSON")
        name = payload.get("name")
    elif content_type.startswith("multipart/form-data") or content_type.startswith("application/x-www-form-urlencoded"):
        form = await request.form()
        name = form.get("name")
        file = form.get("file") or form.get("avatar")
        # Строка вместо файла — это не загрузка, считаем поле пустым
        if file is not None and not hasattr(file, "read"):
            file = None
    else:
        raise HTTPException(
            status_code=415,
            detail="Ожидается JSON или multipart/form-data",
        )

    if name is not None and not isinstance(name, str):
        raise HTTPException(status_code=422, detail="Название должно быть строкой")

    avatar_data: bytes | None = None
    avatar_extension: str | None = None
    if file is not None:
        if file.content_type and not file.content_type.startswith("image/"):
            raise HTTPException(
                status_code=400,
                detail="Можно загружать только изображения",
            )
        avatar_data = await file.read(media.MAX_GROUP_AVATAR_SIZE + 1)
        if len(avatar_data) > media.MAX_GROUP_AVATAR_SIZE:
            raise HTTPException(status_code=413, detail="Файл больше 5 МБ")
        if not avatar_data:
            raise HTTPException(status_code=400, detail="Пустой файл")
        avatar_extension = media.detect_image_extension(avatar_data[:16])
        if avatar_extension is None:
            raise HTTPException(
                status_code=400,
                detail="Файл не является изображением",
            )

    # Диск и база синхронные: в пуле потоков они не останавливают event loop.
    def save():
        chat = services.update_chat(
            db,
            current_user,
            chat_id,
            name=name,
            avatar_data=avatar_data,
            avatar_extension=avatar_extension,
        )
        return chat, services.chat_member_ids(db, chat_id)

    chat, recipients = await run_in_threadpool(save)
    background_tasks.add_task(
        events.publish,
        recipients,
        events.build_chat_event(chat_id),
    )
    return chat


@router.get("/{chat_id}/pinned", response_model=schemas.PinnedMessageResponse)
def get_pinned_message(
    chat_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Закреплённое сообщение чата (одновременно закреплено не больше одного)."""
    return services.get_pinned_message(db, current_user, chat_id)


@router.post("/{chat_id}/pin", response_model=schemas.ChatPinResponse)
def pin_chat(
    chat_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Закрепить чат у текущего пользователя: он поднимется в начало списка."""
    result = services.set_chat_pinned(db, current_user, chat_id, True)
    background_tasks.add_task(
        events.publish,
        [current_user.id],
        events.build_chat_event(chat_id),
    )
    return result


@router.delete("/{chat_id}/pin", response_model=schemas.ChatPinResponse)
def unpin_chat(
    chat_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    result = services.set_chat_pinned(db, current_user, chat_id, False)
    background_tasks.add_task(
        events.publish,
        [current_user.id],
        events.build_chat_event(chat_id),
    )
    return result


@router.post("/{chat_id}/mute", response_model=schemas.ChatMuteResponse)
def mute_chat(
    chat_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Отключить push по чату у текущего пользователя.

    Непрочитанные сообщения продолжают считаться: бейдж в списке остаётся.
    """
    result = services.set_chat_muted(db, current_user, chat_id, True)
    background_tasks.add_task(
        events.publish,
        [current_user.id],
        events.build_chat_event(chat_id),
    )
    return result


@router.delete("/{chat_id}/mute", response_model=schemas.ChatMuteResponse)
def unmute_chat(
    chat_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    result = services.set_chat_muted(db, current_user, chat_id, False)
    background_tasks.add_task(
        events.publish,
        [current_user.id],
        events.build_chat_event(chat_id),
    )
    return result


@router.delete("/{chat_id}", status_code=204)
def delete_chat(
    chat_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Убрать чат из списка текущего пользователя.

    Сообщения и группа остаются: новое сообщение вернёт чат в список.
    """
    services.hide_chat(db, current_user, chat_id)
    background_tasks.add_task(
        events.publish,
        [current_user.id],
        events.build_chat_event(chat_id),
    )
    return Response(status_code=204)


@router.post("/{chat_id}/delivered", response_model=schemas.ReceiptResponse)
def mark_delivered(
    chat_id: int,
    payload: schemas.ReceiptUpdate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    member = services.update_message_receipt(db, current_user, chat_id, payload.message_id, mark_read=False)
    _publish_receipt(background_tasks, db, chat_id, current_user.id)
    return member


@router.post("/{chat_id}/read", response_model=schemas.ReceiptResponse)
def mark_read(
    chat_id: int,
    payload: schemas.ReceiptUpdate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    member = services.update_message_receipt(db, current_user, chat_id, payload.message_id, mark_read=True)
    _publish_receipt(background_tasks, db, chat_id, current_user.id)
    return member
