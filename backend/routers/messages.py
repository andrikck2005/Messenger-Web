import json
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

import events
import media
import models
import push
import schemas
import services
from auth import get_active_user
from constants import FAVORITES_CHAT_ID
from database import get_db

router = APIRouter(prefix="/api/messages", tags=["messages"])


async def _read_image_upload(file: UploadFile) -> tuple[bytes, str]:
    """Читает картинку и проверяет формат по сигнатуре, а не по расширению."""
    if file.content_type and not file.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="Можно отправлять только изображения")

    data = await file.read(media.MAX_IMAGE_SIZE + 1)
    if len(data) > media.MAX_IMAGE_SIZE:
        raise HTTPException(status_code=413, detail="Файл больше 5 МБ")
    if not data:
        raise HTTPException(status_code=400, detail="Пустой файл")

    extension = media.detect_image_extension(data[:16])
    if extension is None:
        raise HTTPException(status_code=400, detail="Файл не является изображением")
    return data, extension


async def _read_audio_upload(file: UploadFile) -> tuple[bytes, str]:
    """Читает голосовое сообщение и проверяет формат по сигнатуре."""
    content_type = (file.content_type or "").lower()
    # Браузерный MediaRecorder может прислать video/webm, хотя внутри только
    # звук: контейнер WebM общий, поэтому такой тип тоже принимаем.
    if content_type and not (content_type.startswith("audio/") or content_type in ("video/webm", "application/ogg")):
        raise HTTPException(status_code=400, detail="Можно отправлять только аудио")

    data = await file.read(media.MAX_AUDIO_SIZE + 1)
    if len(data) > media.MAX_AUDIO_SIZE:
        raise HTTPException(status_code=413, detail="Файл больше 20 МБ")
    if not data:
        raise HTTPException(status_code=400, detail="Пустой файл")

    extension = media.detect_audio_extension(data[:16])
    if extension is None:
        raise HTTPException(status_code=400, detail="Файл не является аудио")
    return data, extension


async def _read_video_note_upload(file: UploadFile) -> tuple[bytes, str]:
    """Читает видеосообщение и проверяет формат по сигнатуре."""
    content_type = (file.content_type or "").lower()
    # MediaRecorder отдаёт video/webm или video/mp4, мобильные клиенты —
    # video/mp4. Некоторые браузеры присылают общий application/octet-stream.
    if content_type and not (
        content_type.startswith("video/") or content_type in ("application/octet-stream", "application/ogg")
    ):
        raise HTTPException(status_code=400, detail="Можно отправлять только видео")

    data = await file.read(media.MAX_VIDEO_NOTE_SIZE + 1)
    if len(data) > media.MAX_VIDEO_NOTE_SIZE:
        raise HTTPException(status_code=413, detail="Видеосообщение больше 50 МБ")
    if not data:
        raise HTTPException(status_code=400, detail="Пустой файл")

    extension = media.detect_video_extension(data[:16])
    if extension is None:
        raise HTTPException(status_code=400, detail="Файл не является видео")
    return data, extension


def _action_recipients(db: Session, user: models.User, chat_id: int) -> list[int]:
    if chat_id == FAVORITES_CHAT_ID:
        return [user.id]
    return services.chat_member_ids(db, chat_id)


@router.get("/{chat_id}", response_model=list[schemas.MessageResponse])
def get_messages(
    chat_id: int,
    # Верхняя граница не даёт одним запросом выгрузить весь чат.
    limit: int = Query(50, ge=1, le=100),
    before_id: int | None = Query(None, ge=1),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """История чата постранично: без before_id — последние сообщения, с ним — более старые."""
    return services.list_messages(db, current_user, chat_id, limit, before_id)


@router.post("", response_model=schemas.MessageResponse)
def send_message(
    payload: schemas.MessageCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    result = services.create_message(db, current_user, payload.chat_id, payload.text, payload.reply_to_id)

    # Рассылка идёт после ответа, иначе WebSocket-событие обгоняет HTTP-ответ:
    # клиент получил бы событие раньше, чем узнал id своего сообщения, и показал
    # бы его дважды. Получателей и само событие считаем здесь, в фоновую задачу
    # сессия базы не передаётся — к её выполнению она уже может быть закрыта.
    recipients = events.recipients_for(db, result, payload.chat_id)
    # Для канала sender_nickname — это название канала, а не имя владельца.
    event = events.build_event(result, payload.chat_id, result.sender_nickname or current_user.nickname)
    background_tasks.add_task(events.publish, recipients, event)

    # Push получают все, кроме автора. Отправка идёт после ответа и не
    # задерживает HTTP-запрос, даже если Firebase отвечает медленно.
    push_recipients = [user_id for user_id in recipients if user_id != current_user.id]
    background_tasks.add_task(
        push.notify_new_message,
        push_recipients,
        payload.chat_id,
        result.sender_nickname or current_user.nickname,
        result.text,
        result.media_url,
        result.id,
    )

    return result


@router.get("/{message_id}/comments", response_model=schemas.MessageCommentsResponse)
def get_message_comments(
    message_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    return services.list_message_comments(db, current_user, message_id)


@router.post("/{message_id}/comments", response_model=schemas.MessageCommentResponse)
def add_message_comment(
    message_id: int,
    payload: schemas.MessageCommentCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    return services.create_message_comment(db, current_user, message_id, payload.text)


@router.post("/{message_id}/view", response_model=schemas.MessageViewResponse)
def view_message(
    message_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Отметить просмотр поста канала. Повторный вызов счётчик не увеличивает."""
    return services.view_message(db, current_user, message_id)


@router.get("/{message_id}/readers", response_model=schemas.MessageReadersResponse)
def get_message_readers(
    message_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Список пользователей, прочитавших сообщение (только для отправителя)."""
    return services.get_message_readers(db, current_user, message_id)


@router.post("/{message_id}/reaction", response_model=schemas.MessageReactionResult)
def toggle_message_reaction(
    message_id: int,
    payload: schemas.MessageReactionUpdate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Ставит, заменяет или снимает реакцию текущего пользователя на сообщение."""
    result = services.toggle_message_reaction(db, current_user, message_id, payload.emoji)
    recipients = services.chat_member_ids(db, result.chat_id)
    actor_event = events.build_reactions_event(
        result.chat_id,
        result.message_id,
        [item.model_dump() for item in result.reactions],
    )
    other_recipients = [user_id for user_id in recipients if user_id != current_user.id]
    background_tasks.add_task(events.publish, [current_user.id], actor_event)
    if other_recipients:
        public_event = events.build_reactions_event(
            result.chat_id,
            result.message_id,
            [{"emoji": item.emoji, "count": item.count} for item in result.reactions],
        )
        background_tasks.add_task(events.publish, other_recipients, public_event)

    # Push — только автору сообщения и только когда реакция появилась или
    # сменилась. Снятие реакции не повод присылать уведомление.
    if result.active_emoji:
        author_id, preview = services.reaction_notification_target(db, result.message_id)
        if author_id != current_user.id:
            background_tasks.add_task(
                push.notify_message_reaction,
                [author_id],
                result.chat_id,
                result.message_id,
                current_user.nickname,
                result.active_emoji,
                preview,
            )
    return result


@router.get("/{message_id}/reactions", response_model=schemas.MessageReactionsListResponse)
def get_message_reactions(
    message_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Список пользователей, поставивших реакции (кроме каналов и «Избранного»)."""
    return services.get_message_reactions(db, current_user, message_id)


@router.post("/{message_id}/pin", response_model=schemas.MessageResponse)
def pin_message(
    message_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Закрепить сообщение в чате. Новое закрепление снимает предыдущее."""
    result = services.set_message_pinned(db, current_user, message_id, True)
    background_tasks.add_task(
        events.publish,
        _action_recipients(db, current_user, result.chat_id),
        events.build_pin_event("message_pinned", result, result.chat_id),
    )
    return result


@router.delete("/{message_id}/pin", response_model=schemas.MessageResponse)
def unpin_message(
    message_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    result = services.set_message_pinned(db, current_user, message_id, False)
    background_tasks.add_task(
        events.publish,
        _action_recipients(db, current_user, result.chat_id),
        events.build_pin_event("message_unpinned", result, result.chat_id),
    )
    return result


@router.post("/upload", response_model=schemas.MessageResponse)
async def upload_image(
    background_tasks: BackgroundTasks,
    chat_id: int = Form(...),
    file: UploadFile | None = File(None),
    files: list[UploadFile] | None = File(None),
    caption: str | None = Form(None),
    reply_to_id: int | None = Form(None),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Загрузка одной или нескольких фотографий одним сообщением.

    Старый клиент присылает поле `file`, новый — повторяющиеся `files`.
    Оба варианта создают ровно одно сообщение.
    """
    uploads = [item for item in files or [] if item is not None]
    if file is not None:
        uploads.insert(0, file)
    if not uploads:
        raise HTTPException(status_code=400, detail="Выберите хотя бы одну фотографию")
    if len(uploads) > 10:
        raise HTTPException(status_code=400, detail="Можно прикрепить не больше 10 фотографий")

    prepared = [await _read_image_upload(item) for item in uploads]

    # Диск и база синхронные: в пуле потоков они не останавливают event loop.
    def save():
        saved: list[str] = []
        try:
            for data, extension in prepared:
                saved.append(media.save_image(data, extension))
            result = services.create_image_message(db, current_user, chat_id, saved, caption, reply_to_id)
        except Exception:
            # Сообщение не сохранилось — файлы-сироты на диске не нужны
            for media_url in saved:
                media.delete_image(media_url)
            raise
        return result, events.recipients_for(db, result, chat_id)

    result, recipients = await run_in_threadpool(save)
    # Для канала sender_nickname — это название канала, а не имя владельца.
    event = events.build_event(result, chat_id, result.sender_nickname or current_user.nickname)
    background_tasks.add_task(events.publish, recipients, event)

    push_recipients = [user_id for user_id in recipients if user_id != current_user.id]
    background_tasks.add_task(
        push.notify_new_message,
        push_recipients,
        chat_id,
        result.sender_nickname or current_user.nickname,
        result.text,
        result.media_url,
        result.id,
    )

    return result


@router.post("/media-album", response_model=schemas.MessageResponse)
async def upload_media_album(
    background_tasks: BackgroundTasks,
    chat_id: int = Form(...),
    files: list[UploadFile] = File(...),
    media_types: str = Form(...),
    thumbnails: list[UploadFile] | None = File(None),
    caption: str | None = Form(None),
    reply_to_id: int | None = Form(None),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Upload up to ten images/videos and save their ordered URLs in one message."""
    try:
        types = json.loads(media_types)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Некорректный список медиафайлов")
    if not isinstance(types, list) or len(types) != len(files) or not 1 <= len(files) <= 10:
        raise HTTPException(status_code=400, detail="Можно отправить от 1 до 10 файлов")
    if any(kind not in ("image", "video") for kind in types):
        raise HTTPException(status_code=400, detail="Поддерживаются только изображения и видео")
    thumbnail_iter = iter(thumbnails or [])
    prepared = []
    for upload, kind in zip(files, types):
        if kind == "image":
            prepared.append((kind, await _read_image_upload(upload), upload.filename, None))
            continue
        if upload.size is not None and upload.size > media.MAX_MEDIA_FILE_SIZE:
            raise HTTPException(status_code=413, detail="Видео больше 500 МБ")
        content_type = (upload.content_type or "").lower()
        if content_type and not (content_type.startswith("video/") or content_type == "application/octet-stream"):
            raise HTTPException(status_code=400, detail="Можно отправлять только видеофайлы")
        thumbnail = next(thumbnail_iter, None)
        if thumbnail is None:
            raise HTTPException(status_code=400, detail="Для каждого видео требуется превью")
        prepared.append((kind, None, upload.filename, await _read_image_upload(thumbnail)))

    saved: list[tuple[str, str]] = []
    def save():
        items = []
        try:
            for index, (kind, image_data, filename, thumbnail_data) in enumerate(prepared):
                if kind == "image":
                    data, extension = image_data
                    url = media.save_image(data, extension)
                    saved.append(("image", url))
                    items.append({"type": "image", "url": url})
                else:
                    upload = files[index]
                    upload.file.seek(0)
                    url, size = media.save_media_stream(upload.file, "video")
                    saved.append(("video", url))
                    thumb_url = media.save_video_thumbnail(*thumbnail_data)
                    saved.append(("thumbnail", thumb_url))
                    items.append({
                        "type": "video", "url": url, "thumbnail_url": thumb_url,
                        "name": media.sanitize_upload_filename(filename, "video"), "size": size,
                    })
            result = services.create_media_album_message(db, current_user, chat_id, items, caption, reply_to_id)
        except Exception:
            for kind, url in reversed(saved):
                if kind == "image": media.delete_image(url)
                elif kind == "video": media.delete_video(url)
                else: media.delete_video_thumbnail(url)
            raise
        return result, events.recipients_for(db, result, chat_id)

    result, recipients = await run_in_threadpool(save)
    event = events.build_event(result, chat_id, result.sender_nickname or current_user.nickname)
    background_tasks.add_task(events.publish, recipients, event)
    background_tasks.add_task(
        push.notify_new_message,
        [user_id for user_id in recipients if user_id != current_user.id],
        chat_id, result.sender_nickname or current_user.nickname,
        result.text or "Медиафайлы", result.media_url, result.id,
    )
    return result


@router.post("/voice", response_model=schemas.MessageResponse)
async def upload_voice(
    background_tasks: BackgroundTasks,
    chat_id: int = Form(...),
    duration: int = Form(...),
    file: UploadFile | None = File(None),
    reply_to_id: int | None = Form(None),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Голосовое сообщение: файл записи и её длительность в секундах.

    Длительность присылает клиент — по ней рисуется плеер без загрузки
    метаданных. Сервер проверяет верхнюю границу, чтобы нельзя было
    прислать бесконечную запись в обход интерфейса.
    """
    if file is None:
        raise HTTPException(status_code=400, detail="Выберите голосовое сообщение")
    if duration <= 0:
        raise HTTPException(status_code=400, detail="Слишком короткая запись")
    if duration > media.MAX_AUDIO_DURATION:
        raise HTTPException(status_code=400, detail="Голосовое сообщение длиннее 5 минут")

    data, extension = await _read_audio_upload(file)

    # Диск и база синхронные: в пуле потоков они не останавливают event loop.
    def save():
        audio_url = media.save_audio(data, extension)
        try:
            result = services.create_audio_message(
                db,
                current_user,
                chat_id,
                audio_url,
                duration,
                reply_to_id,
            )
        except Exception:
            # Сообщение не сохранилось — файл-сирота на диске не нужен
            media.delete_audio(audio_url)
            raise
        return result, events.recipients_for(db, result, chat_id)

    result, recipients = await run_in_threadpool(save)
    # Для канала sender_nickname — это название канала, а не имя владельца.
    event = events.build_event(result, chat_id, result.sender_nickname or current_user.nickname)
    background_tasks.add_task(events.publish, recipients, event)

    push_recipients = [user_id for user_id in recipients if user_id != current_user.id]
    background_tasks.add_task(
        push.notify_new_message,
        push_recipients,
        chat_id,
        result.sender_nickname or current_user.nickname,
        "🎤 Голосовое сообщение",
        None,
        result.id,
    )

    return result


@router.post("/video-note", response_model=schemas.MessageResponse)
async def upload_video_note(
    background_tasks: BackgroundTasks,
    chat_id: int = Form(...),
    duration: int = Form(...),
    file: UploadFile | None = File(None),
    reply_to_id: int | None = Form(None),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Видеосообщение-кружок: файл записи и её длительность в секундах.

    Как и голосовое, длительность присылает клиент: она нужна плееру до
    загрузки метаданных и ограничивает запись одной минутой.
    """
    if file is None:
        raise HTTPException(status_code=400, detail="Выберите видеосообщение")
    if duration <= 0:
        raise HTTPException(status_code=400, detail="Слишком короткая запись")
    if duration > media.MAX_VIDEO_NOTE_DURATION:
        raise HTTPException(status_code=400, detail="Видеосообщение длиннее 1 минуты")

    data, extension = await _read_video_note_upload(file)

    # Диск и база синхронные: в пуле потоков они не останавливают event loop.
    def save():
        video_note_url = media.save_video_note(data, extension)
        try:
            result = services.create_video_note_message(
                db,
                current_user,
                chat_id,
                video_note_url,
                duration,
                reply_to_id,
            )
        except Exception:
            # Сообщение не сохранилось — файл-сирота на диске не нужен
            media.delete_video_note(video_note_url)
            raise
        return result, events.recipients_for(db, result, chat_id)

    result, recipients = await run_in_threadpool(save)
    # Для канала sender_nickname — это название канала, а не имя владельца.
    event = events.build_event(result, chat_id, result.sender_nickname or current_user.nickname)
    background_tasks.add_task(events.publish, recipients, event)

    push_recipients = [user_id for user_id in recipients if user_id != current_user.id]
    background_tasks.add_task(
        push.notify_new_message,
        push_recipients,
        chat_id,
        result.sender_nickname or current_user.nickname,
        "📹 Видеосообщение",
        None,
        result.id,
    )

    return result


@router.post("/music", response_model=schemas.MessageResponse)
async def upload_music(
    background_tasks: BackgroundTasks,
    chat_id: int = Form(...),
    file: UploadFile | None = File(None),
    caption: str | None = Form(None),
    reply_to_id: int | None = Form(None),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Загружает один музыкальный файл размером до 500 МБ."""
    if file is None:
        raise HTTPException(status_code=400, detail="Выберите музыкальный файл")
    if file.size is not None and file.size > media.MAX_MEDIA_FILE_SIZE:
        raise HTTPException(status_code=413, detail="Файл больше 500 МБ")
    content_type = (file.content_type or "").lower()
    if content_type and not (
        content_type.startswith("audio/") or content_type in ("application/octet-stream", "application/ogg")
    ):
        raise HTTPException(status_code=400, detail="Можно отправлять только аудиофайлы")

    music_name = media.sanitize_upload_filename(file.filename, "audio")
    await file.seek(0)
    try:
        music_url, music_size = await run_in_threadpool(media.save_media_stream, file.file, "music")
    except media.UploadTooLargeError as error:
        raise HTTPException(status_code=413, detail=str(error))
    except media.InvalidMediaError as error:
        raise HTTPException(status_code=400, detail=str(error))

    def save():
        try:
            result = services.create_music_message(
                db,
                current_user,
                chat_id,
                music_url,
                music_name,
                music_size,
                caption,
                reply_to_id,
            )
        except Exception:
            media.delete_music(music_url)
            raise
        return result, events.recipients_for(db, result, chat_id)

    result, recipients = await run_in_threadpool(save)
    event = events.build_event(result, chat_id, result.sender_nickname or current_user.nickname)
    background_tasks.add_task(events.publish, recipients, event)
    background_tasks.add_task(
        push.notify_new_message,
        [user_id for user_id in recipients if user_id != current_user.id],
        chat_id,
        result.sender_nickname or current_user.nickname,
        result.text or "Музыка",
        None,
        result.id,
    )
    return result


@router.post("/video", response_model=schemas.MessageResponse)
async def upload_video(
    background_tasks: BackgroundTasks,
    chat_id: int = Form(...),
    file: UploadFile | None = File(None),
    thumbnail: UploadFile | None = File(None),
    caption: str | None = Form(None),
    reply_to_id: int | None = Form(None),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Загружает обычное видео и его кадр-превью; размер видео до 500 МБ."""
    if file is None:
        raise HTTPException(status_code=400, detail="Выберите видеофайл")
    if thumbnail is None:
        raise HTTPException(status_code=400, detail="Не удалось создать превью видео")
    if file.size is not None and file.size > media.MAX_MEDIA_FILE_SIZE:
        raise HTTPException(status_code=413, detail="Файл больше 500 МБ")
    content_type = (file.content_type or "").lower()
    if content_type and not (content_type.startswith("video/") or content_type == "application/octet-stream"):
        raise HTTPException(status_code=400, detail="Можно отправлять только видеофайлы")

    video_name = media.sanitize_upload_filename(file.filename, "video")
    thumbnail_data = await _read_image_upload(thumbnail)
    await file.seek(0)
    try:
        video_url, video_size = await run_in_threadpool(media.save_media_stream, file.file, "video")
    except media.UploadTooLargeError as error:
        raise HTTPException(status_code=413, detail=str(error))
    except media.InvalidMediaError as error:
        raise HTTPException(status_code=400, detail=str(error))

    try:
        video_thumbnail_url = await run_in_threadpool(media.save_video_thumbnail, *thumbnail_data)
    except Exception:
        media.delete_video(video_url)
        raise

    def save():
        try:
            result = services.create_video_message(
                db,
                current_user,
                chat_id,
                video_url,
                video_name,
                video_size,
                video_thumbnail_url,
                caption,
                reply_to_id,
            )
        except Exception:
            media.delete_video(video_url)
            media.delete_video_thumbnail(video_thumbnail_url)
            raise
        return result, events.recipients_for(db, result, chat_id)

    result, recipients = await run_in_threadpool(save)
    event = events.build_event(result, chat_id, result.sender_nickname or current_user.nickname)
    background_tasks.add_task(events.publish, recipients, event)
    background_tasks.add_task(
        push.notify_new_message,
        [user_id for user_id in recipients if user_id != current_user.id],
        chat_id,
        result.sender_nickname or current_user.nickname,
        result.text or "Видео",
        None,
        result.id,
    )
    return result


@router.post("/forward", response_model=list[schemas.MessageResponse])
def forward_messages(
    payload: schemas.MessageForward,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Пересылает выбранные сообщения в один или несколько чатов."""
    results = services.forward_messages(
        db,
        current_user,
        payload.message_ids,
        payload.chat_ids,
        payload.keep_reply,
    )

    # Каждая копия — обычное новое сообщение в целевом чате. Событие шлём
    # и отправителю: он мог пересылать из другого открытого чата.
    for msg in results:
        recipients = _action_recipients(db, current_user, msg.chat_id)
        event = events.build_response_event("message", msg)
        background_tasks.add_task(events.publish, recipients, event)
        background_tasks.add_task(
            push.notify_new_message,
            [user_id for user_id in recipients if user_id != current_user.id],
            msg.chat_id,
            msg.sender_nickname or current_user.nickname,
            msg.text,
            msg.media_url,
            msg.id,
        )

    return results


@router.post("/batch-delete", response_model=list[schemas.MessageRemovedResponse])
def delete_message_batch(
    payload: schemas.MessageBatchDelete,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    results = services.delete_messages(db, current_user, payload.message_ids)
    for item in results:
        background_tasks.add_task(
            events.publish,
            _action_recipients(db, current_user, item.chat_id),
            events.build_delete_event(item),
        )
    return results


@router.patch("/{message_id}", response_model=schemas.MessageResponse)
async def edit_message(
    message_id: int,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    """Правка текста и/или замена картинки в своём сообщении."""
    content_type = (request.headers.get("content-type") or "").lower()

    text: str | None = None
    file = None
    if "application/json" in content_type:
        try:
            payload = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="Некорректный JSON")
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Некорректный JSON")
        text = payload.get("text")
        if text is not None and not isinstance(text, str):
            raise HTTPException(status_code=422, detail="Текст должен быть строкой")
    elif content_type.startswith("multipart/form-data") or content_type.startswith("application/x-www-form-urlencoded"):
        form = await request.form()
        text = form.get("text")
        file = form.get("file")
        if text is not None and not isinstance(text, str):
            raise HTTPException(status_code=422, detail="Текст должен быть строкой")
        # Строка вместо файла — это не загрузка, считаем поле пустым
        if file is not None and not hasattr(file, "read"):
            file = None
    else:
        raise HTTPException(
            status_code=415,
            detail="Ожидается JSON или multipart/form-data",
        )

    upload = await _read_image_upload(file) if file is not None else None

    # Диск и база синхронные: в пуле потоков они не останавливают event loop.
    def save():
        new_media_url = media.save_image(*upload) if upload else None
        try:
            result = services.edit_message(
                db,
                current_user,
                message_id,
                text,
                new_media_url=new_media_url,
            )
        except Exception:
            if new_media_url:
                media.delete_image(new_media_url)
            raise
        return result, _action_recipients(db, current_user, result.chat_id)

    result, recipients = await run_in_threadpool(save)
    background_tasks.add_task(
        events.publish,
        recipients,
        events.build_response_event("message_edited", result),
    )
    return result


@router.delete("/{message_id}", response_model=schemas.MessageRemovedResponse)
def delete_message(
    message_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    results = services.delete_messages(db, current_user, [message_id])
    item = results[0]
    background_tasks.add_task(
        events.publish,
        _action_recipients(db, current_user, item.chat_id),
        events.build_delete_event(item),
    )
    return item
