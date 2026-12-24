from datetime import date, datetime, timezone
from typing import Annotated

from pydantic import AfterValidator, BaseModel


def as_utc(value: datetime | None) -> datetime | None:
    """Время в базе хранится в UTC без пояса (datetime.utcnow). Без явного
    пояса браузер принял бы его за местное и сдвинул часы на разницу с UTC."""
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


UtcDatetime = Annotated[datetime, AfterValidator(as_utc)]


class UserCreate(BaseModel):
    username: str
    password: str


class UserLogin(BaseModel):
    username: str
    password: str


class PasswordChange(BaseModel):
    current_password: str
    new_password: str


class UserResponse(BaseModel):
    id: int
    username: str
    nickname: str
    bio: str | None = None
    avatar_url: str | None = None
    theme: str = "dark"
    created_at: UtcDatetime

    class Config:
        from_attributes = True  # позволяет читать данные из SQLAlchemy-объектов


class ProfileResponse(BaseModel):
    # Свой профиль: к данным UserResponse добавлена дата рождения
    id: int
    username: str
    nickname: str
    bio: str | None = None
    birth_date: date | None = None
    avatar_url: str | None = None
    theme: str = "dark"
    is_banned: bool = False
    ban_reason: str | None = None
    banned_at: UtcDatetime | None = None
    created_at: UtcDatetime

    class Config:
        from_attributes = True


class ProfileUpdate(BaseModel):
    # Все поля необязательные: PATCH меняет только то, что пришло в запросе
    username: str | None = None
    nickname: str | None = None
    bio: str | None = None
    birth_date: date | None = None
    theme: str | None = None


class WallpaperResponse(BaseModel):
    # Обои — клиентская настройка, поэтому сервер возвращает только URL файла.
    url: str


class ContactCreate(BaseModel):
    username: str


class ChatCreate(BaseModel):
    username: str


class GroupChatCreate(BaseModel):
    name: str
    user_ids: list[int] = []


class ChannelCreate(BaseModel):
    """Создание канала: название обязательно, аватар можно задать позже."""

    name: str


class ChatMemberAdd(BaseModel):
    user_id: int


class ChatMemberResponse(BaseModel):
    id: int
    nickname: str
    avatar_url: str | None = None
    # Не обязателен по контракту, но удобен интерфейсу для подписи @username
    username: str | None = None


class ChatResponse(BaseModel):
    # -1 у виртуального чата «Избранное», настоящей строки в chats у него нет
    id: int
    title: str
    is_favorites: bool = False
    last_message: str | None = None
    last_message_at: UtcDatetime | None = None
    # Только для личных чатов: собеседник, его аватар и признак того,
    # что он уже в контактах. peer_id нужен для индикатора «в сети».
    peer_id: int | None = None
    peer_username: str | None = None
    avatar_url: str | None = None
    is_contact: bool = False
    # Входящие сообщения, которые пользователь ещё не прочитал (бейдж в списке)
    unread_count: int = 0
    # "private" | "group" | "channel": интерфейсу нужно отличать тип чата,
    # даже если в нём ещё нет ни одного сообщения.
    chat_type: str = "private"
    # Число участников группы или подписчиков канала
    members_count: int | None = None
    # Владелец группы или канала: интерфейс показывает управление только ему
    owner_id: int | None = None
    # Для канала: подписан ли на него текущий пользователь. В общем списке
    # чатов всегда True, в каталоге каналов может быть False.
    is_subscribed: bool = False
    # Закреплён ли чат у текущего пользователя. Закреплённые идут первыми.
    is_pinned: bool = False
    # Когда чат закрепили: этим временем сортируются закреплённые.
    pinned_at: UtcDatetime | None = None
    # «Без звука»: уведомления по чату не приходят, бейдж непрочитанных
    # продолжает обновляться.
    is_muted: bool = False


class ChatListResponse(BaseModel):
    chats: list[ChatResponse]


class ChatSearchResult(BaseModel):
    """Найденный чат: совпадение в названии или в тексте сообщений."""

    chat: ChatResponse
    # "message" — совпал текст переписки, "title" — название или @username.
    match_type: str = "message"
    # Последнее подходящее сообщение: по нему открывается переписка.
    message_id: int | None = None
    # Фрагмент текста вокруг совпадения; у совпадения по названию — None.
    snippet: str | None = None
    matched_at: UtcDatetime | None = None
    # Сколько сообщений в этом чате содержат запрос.
    matches_count: int = 0
    sender_nickname: str | None = None


class ChatSearchResponse(BaseModel):
    query: str
    results: list[ChatSearchResult] = []


class ChatPinResponse(BaseModel):
    """Результат закрепления чата: сама настройка хранится у участника."""

    chat_id: int
    is_pinned: bool
    pinned_at: UtcDatetime | None = None


class ChatMuteResponse(BaseModel):
    """Результат переключения режима «без звука» для текущего пользователя."""

    chat_id: int
    is_muted: bool


class ChannelListResponse(BaseModel):
    channels: list[ChatResponse]


class MessageCreate(BaseModel):
    chat_id: int
    text: str
    reply_to_id: int | None = None


class MessageCommentCreate(BaseModel):
    text: str


class MessageCommentResponse(BaseModel):
    id: int
    message_id: int
    user_id: int
    nickname: str
    avatar_url: str | None = None
    text: str
    created_at: UtcDatetime


class MessageCommentsResponse(BaseModel):
    message_id: int
    comments: list[MessageCommentResponse]
    comments_count: int


class MessageItem(BaseModel):
    type: str
    url: str
    thumbnail_url: str | None = None
    name: str | None = None
    size: int | None = None


class MessageResponse(BaseModel):
    id: int
    # У «Избранного» клиентский id -1, даже если в базе chat_id = NULL
    chat_id: int | None = None
    sender_id: int
    sender_nickname: str | None = None
    text: str | None
    # Относительный путь вида /uploads/images/<uuid>.jpg; None у текстовых сообщений
    media_url: str | None = None
    # Все картинки сообщения. У старых записей здесь только media_url.
    media_urls: list[str] = []
    media_items: list[MessageItem] = []
    # Голосовое сообщение: относительный путь и длительность в секундах
    audio_url: str | None = None
    audio_duration: int | None = None
    # Видеосообщение-кружок: относительный путь и длительность в секундах
    video_note_url: str | None = None
    video_note_duration: int | None = None
    music_url: str | None = None
    music_name: str | None = None
    music_size: int | None = None
    video_url: str | None = None
    video_name: str | None = None
    video_size: int | None = None
    video_thumbnail_url: str | None = None
    created_at: UtcDatetime
    reply_to_id: int | None = None
    # Снимок цитаты на момент ответа
    reply_to_nickname: str | None = None
    reply_to_text: str | None = None
    edited_at: UtcDatetime | None = None
    # Кто отправил оригинал: подпись «Переслано от …»
    forwarded_from_nickname: str | None = None
    # Удалённое сообщение: клиент рисует заглушку вместо текста и картинки
    is_deleted: bool = False
    # Закреплено ли сообщение в чате (одновременно — не больше одного).
    is_pinned: bool = False
    # sent | delivered | read. Показывается только у своих сообщений
    status: str = "sent"
    # Сколько активных получателей прочли сообщение (для своего сообщения в чате).
    read_by_count: int = 0
    # Число уникальных просмотров поста канала. Для остальных сообщений 0.
    views_count: int = 0
    comments_count: int = 0
    reactions: list["ReactionSummary"] = []


class ReactionSummary(BaseModel):
    emoji: str
    count: int
    reacted: bool = False


class MessageReactionUpdate(BaseModel):
    emoji: str


class MessageReactionResult(BaseModel):
    message_id: int
    chat_id: int
    active_emoji: str | None = None
    reactions: list[ReactionSummary]


class MessageReactionAuthorResponse(BaseModel):
    id: int
    nickname: str
    username: str | None = None
    avatar_url: str | None = None
    emoji: str
    reacted_at: UtcDatetime


class MessageReactionsListResponse(BaseModel):
    message_id: int
    chat_id: int
    total_count: int
    summaries: list[ReactionSummary]
    authors: list[MessageReactionAuthorResponse]


class MessageReaderResponse(BaseModel):
    id: int
    nickname: str
    username: str | None = None
    avatar_url: str | None = None


class MessageReadersResponse(BaseModel):
    message_id: int
    chat_id: int
    total_eligible: int
    readers: list[MessageReaderResponse]


class MessageViewResponse(BaseModel):
    message_id: int
    views_count: int


class PinnedMessageResponse(BaseModel):
    """Закреплённое сообщение чата или None, если ничего не закреплено."""

    message: MessageResponse | None = None


class MessageBatchDelete(BaseModel):
    message_ids: list[int]


class MessageForward(BaseModel):
    message_ids: list[int]
    chat_ids: list[int]
    # Сохранять ли снимок ответной цитаты в пересланной копии
    keep_reply: bool = False


class MessageRemovedResponse(BaseModel):
    """Результат удаления: заглушка в чате или физическое удаление копии."""

    id: int
    # Клиентский id чата: -1 для «Избранного»
    chat_id: int
    # True — строку убрали из «Избранного»; False — в чате осталась заглушка
    removed: bool
    message: MessageResponse | None = None


class ReceiptUpdate(BaseModel):
    message_id: int


class PushDeviceCreate(BaseModel):
    token: str
    platform: str = "android"


class PushDeviceDelete(BaseModel):
    token: str


class WebPushKeys(BaseModel):
    p256dh: str
    auth: str


class WebPushSubscriptionCreate(BaseModel):
    endpoint: str
    keys: WebPushKeys


class WebPushSubscriptionDelete(BaseModel):
    endpoint: str


class PresenceResponse(BaseModel):
    # id связанных пользователей, у которых сейчас есть открытый WebSocket
    online: list[int]
    # Время последней активности связанных пользователей. Ключи — id,
    # значения — ISO-время; для тех, кто ещё ни разу не подключался, пары нет.
    last_seen: dict[int, datetime] = {}


class ReceiptResponse(BaseModel):
    chat_id: int
    user_id: int
    last_delivered_message_id: int | None = None
    last_read_message_id: int | None = None

    class Config:
        from_attributes = True
