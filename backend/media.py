"""Хранение загруженных изображений на диске.

В базе лежит только относительный путь (`/uploads/images/<uuid>.<ext>`),
поэтому переезд на другой домен или CDN не требует правки сообщений.
Аватарки лежат отдельно (`/uploads/avatars/<uuid>.<ext>`), чтобы их можно
было удалять, не затрагивая вложения сообщений.
"""

import os
import uuid

# backend/media.py -> корень проекта
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UPLOADS_ROOT = os.path.join(PROJECT_ROOT, "uploads")
IMAGES_DIR = os.path.join(UPLOADS_ROOT, "images")
IMAGES_URL_PREFIX = "/uploads/images"
AVATARS_DIR = os.path.join(UPLOADS_ROOT, "avatars")
AVATARS_URL_PREFIX = "/uploads/avatars"
# Аватары групповых чатов лежат отдельно от аватаров пользователей: группу
# можно удалить или сменить картинку, не задевая личные профили.
GROUP_AVATARS_DIR = os.path.join(UPLOADS_ROOT, "group_avatars")
GROUP_AVATARS_URL_PREFIX = "/uploads/group_avatars"
# Обои чата — клиентская настройка: путь хранится в localStorage, поэтому
# файлы лежат отдельно и не связаны ни с одним сообщением или профилем.
WALLPAPERS_DIR = os.path.join(UPLOADS_ROOT, "wallpapers")
WALLPAPERS_URL_PREFIX = "/uploads/wallpapers"
# Голосовые сообщения: относительный путь хранится в messages.audio_url.
AUDIO_DIR = os.path.join(UPLOADS_ROOT, "audio")
AUDIO_URL_PREFIX = "/uploads/audio"
# Видеосообщения-кружки: путь хранится в messages.video_note_url.
VIDEO_NOTES_DIR = os.path.join(UPLOADS_ROOT, "video_notes")
VIDEO_NOTES_URL_PREFIX = "/uploads/video_notes"
MUSIC_DIR = os.path.join(UPLOADS_ROOT, "music")
MUSIC_URL_PREFIX = "/uploads/music"
VIDEOS_DIR = os.path.join(UPLOADS_ROOT, "videos")
VIDEOS_URL_PREFIX = "/uploads/videos"
VIDEO_THUMBNAILS_DIR = os.path.join(UPLOADS_ROOT, "video_thumbnails")
VIDEO_THUMBNAILS_URL_PREFIX = "/uploads/video_thumbnails"

MAX_IMAGE_SIZE = 5 * 1024 * 1024  # 5 МБ
MAX_AVATAR_SIZE = 5 * 1024 * 1024  # 5 МБ
MAX_GROUP_AVATAR_SIZE = 5 * 1024 * 1024  # 5 МБ
MAX_WALLPAPER_SIZE = 10 * 1024 * 1024  # 10 МБ: обои обычно крупнее аватарок
# 5 минут opus/aac занимают 2–5 МБ; запас нужен для менее удачных кодеков.
MAX_AUDIO_SIZE = 20 * 1024 * 1024  # 20 МБ
MAX_AUDIO_DURATION = 5 * 60  # 5 минут, как на клиентах
# Минута видео с телефона даже в среднем качестве редко превышает 20 МБ;
# 50 МБ оставляем запасом для iOS, где битрейт выше.
MAX_VIDEO_NOTE_SIZE = 50 * 1024 * 1024  # 50 МБ
MAX_VIDEO_NOTE_DURATION = 60  # минута, как в Telegram
MAX_MEDIA_FILE_SIZE = 500 * 1024 * 1024  # 500 МБ на один файл


class UploadTooLargeError(ValueError):
    """Файл превысил установленный лимит загрузки."""


class InvalidMediaError(ValueError):
    """Содержимое файла не соответствует поддерживаемому типу."""

# content-type от клиента легко подделать, поэтому формат определяем по первым
# байтам файла, а имя генерируем сами: в filename могло прийти что угодно,
# вроде "../../app.py".
_SIGNATURES = (
    (b"\xff\xd8\xff", ".jpg"),
    (b"\x89PNG\r\n\x1a\n", ".png"),
    (b"GIF87a", ".gif"),
    (b"GIF89a", ".gif"),
    (b"BM", ".bmp"),
)

# Аудиоформаты, которые присылают браузерный MediaRecorder и мобильные
# клиенты: webm/ogg на Android и в вебе, m4a/aac на iOS.
_AUDIO_SIGNATURES = (
    (b"OggS", ".ogg"),
    (b"\x1a\x45\xdf\xa3", ".webm"),  # EBML: WebM/Matroska
    (b"ID3", ".mp3"),
    (b"\xff\xfb", ".mp3"),
    (b"\xff\xfa", ".mp3"),
    (b"\xff\xf3", ".mp3"),
    (b"\xff\xf2", ".mp3"),
    (b"\xff\xf1", ".aac"),
    (b"\xff\xf9", ".aac"),
    (b"fLaC", ".flac"),
)


def ensure_images_dir() -> None:
    os.makedirs(IMAGES_DIR, exist_ok=True)


def ensure_avatars_dir() -> None:
    os.makedirs(AVATARS_DIR, exist_ok=True)


def ensure_group_avatars_dir() -> None:
    os.makedirs(GROUP_AVATARS_DIR, exist_ok=True)


def ensure_wallpapers_dir() -> None:
    os.makedirs(WALLPAPERS_DIR, exist_ok=True)


def ensure_audio_dir() -> None:
    os.makedirs(AUDIO_DIR, exist_ok=True)


def ensure_video_notes_dir() -> None:
    os.makedirs(VIDEO_NOTES_DIR, exist_ok=True)


def ensure_music_dir() -> None:
    os.makedirs(MUSIC_DIR, exist_ok=True)


def ensure_videos_dir() -> None:
    os.makedirs(VIDEOS_DIR, exist_ok=True)


def ensure_video_thumbnails_dir() -> None:
    os.makedirs(VIDEO_THUMBNAILS_DIR, exist_ok=True)


def ensure_upload_dirs() -> None:
    """Создаёт все папки загрузок до монтирования /uploads в StaticFiles."""
    ensure_images_dir()
    ensure_avatars_dir()
    ensure_group_avatars_dir()
    ensure_wallpapers_dir()
    ensure_audio_dir()
    ensure_video_notes_dir()
    ensure_music_dir()
    ensure_videos_dir()
    ensure_video_thumbnails_dir()


def detect_image_extension(head: bytes) -> str | None:
    """Возвращает расширение, если начало файла похоже на известный формат."""
    for signature, extension in _SIGNATURES:
        if head.startswith(signature):
            return extension
    # WEBP: контейнер RIFF, тип WEBP лежит на смещении 8
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    return None


def detect_audio_extension(head: bytes) -> str | None:
    """Возвращает расширение аудиофайла по сигнатуре.

    MP4/M4A определяем по боксу ftyp: у файлов разных рекордеров он стоит
    на четвёртом байте. WAV — контейнер RIFF с типом WAVE на смещении 8.
    """
    for signature, extension in _AUDIO_SIGNATURES:
        if head.startswith(signature):
            return extension
    if head[4:8] == b"ftyp":
        return ".m4a"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return ".wav"
    return None


def save_image(data: bytes, extension: str) -> str:
    """Пишет файл под случайным именем и возвращает URL для media_url."""
    ensure_images_dir()
    filename = f"{uuid.uuid4().hex}{extension}"
    with open(os.path.join(IMAGES_DIR, filename), "wb") as file:
        file.write(data)
    return f"{IMAGES_URL_PREFIX}/{filename}"


def save_avatar(data: bytes, extension: str) -> str:
    """Пишет аватарку под случайным именем и возвращает URL для avatar_url."""
    ensure_avatars_dir()
    filename = f"{uuid.uuid4().hex}{extension}"
    with open(os.path.join(AVATARS_DIR, filename), "wb") as file:
        file.write(data)
    return f"{AVATARS_URL_PREFIX}/{filename}"


def save_group_avatar(data: bytes, extension: str) -> str:
    """Пишет аватар группы под случайным именем и возвращает URL."""
    ensure_group_avatars_dir()
    filename = f"{uuid.uuid4().hex}{extension}"
    with open(os.path.join(GROUP_AVATARS_DIR, filename), "wb") as file:
        file.write(data)
    return f"{GROUP_AVATARS_URL_PREFIX}/{filename}"


def save_wallpaper(data: bytes, extension: str) -> str:
    """Пишет обои чата под случайным именем и возвращает URL для localStorage."""
    ensure_wallpapers_dir()
    filename = f"{uuid.uuid4().hex}{extension}"
    with open(os.path.join(WALLPAPERS_DIR, filename), "wb") as file:
        file.write(data)
    return f"{WALLPAPERS_URL_PREFIX}/{filename}"


def save_audio(data: bytes, extension: str) -> str:
    """Пишет голосовое сообщение и возвращает URL для audio_url."""
    ensure_audio_dir()
    filename = f"{uuid.uuid4().hex}{extension}"
    with open(os.path.join(AUDIO_DIR, filename), "wb") as file:
        file.write(data)
    return f"{AUDIO_URL_PREFIX}/{filename}"


def detect_video_extension(head: bytes) -> str | None:
    """Возвращает расширение видеофайла по сигнатуре.

    Браузеры пишут видео в WebM (Chrome/Firefox) или MP4 (Safari),
    мобильные клиенты — в MP4. Контейнер MP4/MOV определяем по боксу ftyp.
    """
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return ".webm"
    if head.startswith(b"OggS"):
        return ".ogv"
    if head[4:8] == b"ftyp":
        return ".mp4"
    return None


def save_video_note(data: bytes, extension: str) -> str:
    """Пишет видеосообщение и возвращает URL для video_note_url."""
    ensure_video_notes_dir()
    filename = f"{uuid.uuid4().hex}{extension}"
    with open(os.path.join(VIDEO_NOTES_DIR, filename), "wb") as file:
        file.write(data)
    return f"{VIDEO_NOTES_URL_PREFIX}/{filename}"


def delete_image(media_url: str) -> None:
    """Удаляет файл, если сообщение сохранить не удалось."""
    if not media_url.startswith(IMAGES_URL_PREFIX + "/"):
        return
    # basename отсекает любые попытки выйти за пределы папки
    path = os.path.join(IMAGES_DIR, os.path.basename(media_url))
    try:
        os.remove(path)
    except OSError:
        pass


def delete_audio(audio_url: str) -> None:
    """Удаляет файл голосового сообщения, если запись не сохранилась."""
    if not audio_url.startswith(AUDIO_URL_PREFIX + "/"):
        return
    path = os.path.join(AUDIO_DIR, os.path.basename(audio_url))
    try:
        os.remove(path)
    except OSError:
        pass


def delete_video_note(video_note_url: str) -> None:
    """Удаляет файл видеосообщения, если запись не сохранилась."""
    if not video_note_url.startswith(VIDEO_NOTES_URL_PREFIX + "/"):
        return
    path = os.path.join(VIDEO_NOTES_DIR, os.path.basename(video_note_url))
    try:
        os.remove(path)
    except OSError:
        pass


def delete_avatar(avatar_url: str | None) -> None:
    """Удаляет старую аватарку. Внешние URL и чужие пути не трогаем."""
    if not avatar_url or not avatar_url.startswith(AVATARS_URL_PREFIX + "/"):
        return
    path = os.path.join(AVATARS_DIR, os.path.basename(avatar_url))
    try:
        os.remove(path)
    except OSError:
        pass


def delete_group_avatar(avatar_url: str | None) -> None:
    """Удаляет старый аватар группы. Внешние URL и чужие пути не трогаем."""
    if not avatar_url or not avatar_url.startswith(GROUP_AVATARS_URL_PREFIX + "/"):
        return
    path = os.path.join(GROUP_AVATARS_DIR, os.path.basename(avatar_url))
    try:
        os.remove(path)
    except OSError:
        pass


def sanitize_upload_filename(filename: str | None, fallback: str) -> str:
    """Оставляет только имя файла, без путей и управляющих символов."""
    value = str(filename or fallback).replace("\\", "/").split("/")[-1]
    value = "".join(char for char in value if char >= " " and char != "\x7f").strip()
    return value[:255] or fallback


def save_media_stream(source, kind: str) -> tuple[str, int]:
    """Проверяет сигнатуру и сохраняет большой файл потоково, не загружая его в RAM."""
    if kind == "music":
        directory, url_prefix = MUSIC_DIR, MUSIC_URL_PREFIX
        detect_extension = detect_audio_extension
    elif kind == "video":
        directory, url_prefix = VIDEOS_DIR, VIDEOS_URL_PREFIX
        detect_extension = detect_video_extension
    else:
        raise ValueError("Неизвестный тип медиафайла")

    os.makedirs(directory, exist_ok=True)
    source.seek(0)
    temporary_path = os.path.join(directory, f".{uuid.uuid4().hex}.upload")
    try:
        with open(temporary_path, "wb") as target:
            head = source.read(16)
            if not head:
                raise InvalidMediaError("Пустой файл")
            extension = detect_extension(head)
            if extension is None:
                detail = (
                    "Файл не является поддерживаемым аудио"
                    if kind == "music"
                    else "Файл не является поддерживаемым видео"
                )
                raise InvalidMediaError(detail)
            size = 0
            chunk = head
            while chunk:
                size += len(chunk)
                if size > MAX_MEDIA_FILE_SIZE:
                    raise UploadTooLargeError("Файл больше 500 МБ")
                target.write(chunk)
                chunk = source.read(1024 * 1024)

        filename = f"{uuid.uuid4().hex}{extension}"
        os.replace(temporary_path, os.path.join(directory, filename))
        return f"{url_prefix}/{filename}", size
    except Exception:
        try:
            os.remove(temporary_path)
        except OSError:
            pass
        raise


def save_video_thumbnail(data: bytes, extension: str) -> str:
    """Сохраняет кадр-превью обычного видео."""
    ensure_video_thumbnails_dir()
    filename = f"{uuid.uuid4().hex}{extension}"
    with open(os.path.join(VIDEO_THUMBNAILS_DIR, filename), "wb") as file:
        file.write(data)
    return f"{VIDEO_THUMBNAILS_URL_PREFIX}/{filename}"


def delete_music(music_url: str | None) -> None:
    if not music_url or not music_url.startswith(MUSIC_URL_PREFIX + "/"):
        return
    try:
        os.remove(os.path.join(MUSIC_DIR, os.path.basename(music_url)))
    except OSError:
        pass


def delete_video(video_url: str | None) -> None:
    if not video_url or not video_url.startswith(VIDEOS_URL_PREFIX + "/"):
        return
    try:
        os.remove(os.path.join(VIDEOS_DIR, os.path.basename(video_url)))
    except OSError:
        pass


def delete_video_thumbnail(thumbnail_url: str | None) -> None:
    if not thumbnail_url or not thumbnail_url.startswith(
        VIDEO_THUMBNAILS_URL_PREFIX + "/"
    ):
        return
    try:
        os.remove(os.path.join(VIDEO_THUMBNAILS_DIR, os.path.basename(thumbnail_url)))
    except OSError:
        pass
