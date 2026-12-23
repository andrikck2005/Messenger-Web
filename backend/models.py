from datetime import datetime

from sqlalchemy import BigInteger, Boolean, Column, Date, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship

from database import Base


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    # Логин: уникальный, хранится с ведущим «@», регистр учитывается
    username = Column(String(31), unique=True, index=True, nullable=False)
    # Отображаемое имя: может повторяться, без «@»
    nickname = Column(String(30), nullable=False)
    # При безвозвратном удалении стираем (становится NULL) — вход невозможен.
    password_hash = Column(Text, nullable=True)
    bio = Column(String(150), nullable=True)
    birth_date = Column(Date, nullable=True)
    avatar_url = Column(Text, nullable=True)
    # Предпочтительная тема интерфейса: "dark" или "light". Хранится в аккаунте,
    # чтобы не настраивать её заново при каждом входе.
    theme = Column(String(10), nullable=False, default="dark")
    # Последняя активность: обновляется при подключении и отключении WebSocket.
    # Нужна для статуса «был в …», когда пользователь не в сети.
    last_seen_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    # Мягкое удаление: deleted_at != NULL означает аккаунт безвозвратно удалён.
    # Мы не удаляем строку физически, чтобы не ломать FK messages.sender_id -> users(id)
    # и не 파괴ть историю групповチャтов (сообщения остаются, автор — «Удалённый пользователь»).
    deleted_at = Column(DateTime(timezone=True), nullable=True, index=True)
    deleted_reason = Column(Text, nullable=True)
    is_banned = Column(Boolean, nullable=False, default=False)
    ban_reason = Column(Text, nullable=True)
    banned_at = Column(DateTime(timezone=True), nullable=True)
    # Закрепление виртуального чата «Избранное» — персональная настройка.
    favorites_is_pinned = Column(Boolean, nullable=False, default=False)
    favorites_pinned_at = Column(DateTime, nullable=True)


class AccountDeletionJob(Base):
    """Outbox/Saga: гарантирует, что асинхронная очистка (S3, Redis, поиск, push)
    не потеряется при падении воркера. Принцип at-least-once + идемпотентность."""

    __tablename__ = "account_deletion_jobs"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    status = Column(String(20), nullable=False, default="pending")  # pending | done | failed
    attempts = Column(Integer, default=0)
    max_attempts = Column(Integer, default=5)
    last_error = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow)
    updated_at = Column(DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow)

    user = relationship("User")


class Chat(Base):
    __tablename__ = "chats"
    id = Column(Integer, primary_key=True, index=True)
    type = Column(String(10), nullable=False)
    name = Column(String(50), nullable=True)
    # Аватар группы: относительный путь /uploads/group_avatars/<uuid>.<ext>.
    # У личных чатов всегда NULL — там показывается аватар собеседника.
    avatar_url = Column(Text, nullable=True)
    # Личный чат: "min_id:max_id" участников, защищает от дублей. NULL у групповых
    pair_key = Column(String(32), unique=True, nullable=True)
    # Владелец группы: только он удаляет других участников. У личных чатов NULL
    owner_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    last_message_id = Column(Integer, ForeignKey("messages.id", ondelete="SET NULL"), nullable=True)


class ChatMember(Base):
    __tablename__ = "chat_members"
    chat_id = Column(Integer, ForeignKey("chats.id", ondelete="CASCADE"), primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    # Максимальные id сообщений, которые клиент уже получил и прочитал.
    # Статус своего сообщения отправитель считает по этим отметкам остальных.
    last_delivered_message_id = Column(Integer, nullable=True)
    last_read_message_id = Column(Integer, nullable=True)
    # Закрепление чата и скрытие из списка — личные настройки участника,
    # поэтому живут в строке членства, а не в самой таблице chats.
    is_pinned = Column(Boolean, nullable=False, default=False)
    pinned_at = Column(DateTime, nullable=True)
    is_hidden = Column(Boolean, nullable=False, default=False)
    hidden_at = Column(DateTime, nullable=True)
    # «Без звука»: push по этому чату не отправляется, но непрочитанные
    # считаются и бейдж в списке остаётся.
    is_muted = Column(Boolean, nullable=False, default=False)


class Message(Base):
    __tablename__ = "messages"
    id = Column(Integer, primary_key=True, index=True)
    # NULL = сообщение в «Избранном» (виртуальная папка, строки в chats нет).
    # Такие строки — личные заметки и копии пересланных сообщений владельца.
    chat_id = Column(Integer, ForeignKey("chats.id", ondelete="CASCADE"), nullable=True)
    sender_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    text = Column(Text, nullable=True)
    # Первая картинка сообщения: по ней строят превью, push и старые клиенты.
    media_url = Column(Text, nullable=True)
    # JSON-массив всех картинок. NULL у старых сообщений и текста.
    media_urls = Column(Text, nullable=True)
    # Ordered mixed image/video album; contains URLs, not file contents.
    media_items = Column(Text, nullable=True)
    # Голосовое сообщение: относительный путь /uploads/audio/<uuid>.<ext>.
    # Длительность в секундах храним рядом: плееру она нужна до загрузки
    # метаданных, а в списке чатов по ней строится подпись.
    audio_url = Column(Text, nullable=True)
    audio_duration = Column(Integer, nullable=True)
    # Видеосообщение (кружок): путь /uploads/video_notes/<uuid>.<ext>
    # и длительность в секундах (не больше 60).
    video_note_url = Column(Text, nullable=True)
    video_note_duration = Column(Integer, nullable=True)
    # Обычные аудио- и видеофайлы из галереи/файлов.
    music_url = Column(Text, nullable=True)
    music_name = Column(String(255), nullable=True)
    music_size = Column(BigInteger, nullable=True)
    video_url = Column(Text, nullable=True)
    video_name = Column(String(255), nullable=True)
    video_size = Column(BigInteger, nullable=True)
    video_thumbnail_url = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    reply_to_id = Column(Integer, ForeignKey("messages.id", ondelete="SET NULL"), nullable=True)
    # Снимок цитаты: оригинал может быть удалён, а историю ответа показываем.
    reply_to_nickname = Column(String(30), nullable=True)
    reply_to_text = Column(Text, nullable=True)
    # NULL — сообщение не редактировали.
    edited_at = Column(DateTime, nullable=True)
    # Немедленный отправитель оригинала при пересылке (не первый автор).
    forwarded_from_nickname = Column(String(30), nullable=True)
    is_deleted = Column(Boolean, default=False)
    # Закреплённое сообщение чата: одновременно закреплено не больше одного.
    is_pinned = Column(Boolean, nullable=False, default=False)
    pinned_at = Column(DateTime, nullable=True)
    pinned_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class MessageView(Base):
    """Уникальный просмотр поста канала.

    Пара (message_id, user_id) — первичный ключ, поэтому повторное открытие
    канала или повторная загрузка истории не увеличивают счётчик. Автор поста
    тоже получает строку при публикации: по требованию он входит в число
    уникальных просмотревших.
    """

    __tablename__ = "message_views"

    message_id = Column(Integer, ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    viewed_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class MessageReaction(Base):
    __tablename__ = "message_reactions"

    message_id = Column(Integer, ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    emoji = Column(String(16), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class MessageComment(Base):
    """Текстовый комментарий пользователя к публикации канала."""

    __tablename__ = "message_comments"

    id = Column(Integer, primary_key=True, index=True)
    message_id = Column(Integer, ForeignKey("messages.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    text = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class Contact(Base):
    __tablename__ = "contacts"
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    contact_user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)


class DeviceToken(Base):
    """FCM-токен устройства. Один токен принадлежит одному пользователю."""

    __tablename__ = "device_tokens"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token = Column(Text, unique=True, nullable=False)
    platform = Column(String(16), nullable=False, default="android")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class WebPushSubscription(Base):
    """Подписка браузера на Web Push.

    Endpoint выдаёт push-сервис браузера, ключи p256dh/auth нужны для
    шифрования payload. Один endpoint принадлежит одному пользователю:
    при входе другого аккаунта в том же браузере подписка переходит к нему.
    """

    __tablename__ = "web_push_subscriptions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    endpoint = Column(Text, unique=True, nullable=False)
    p256dh = Column(Text, nullable=False)
    auth = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class UserBlock(Base):
    """Личная блокировка входящих личных сообщений."""

    __tablename__ = "user_blocks"
    blocker_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    blocked_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
