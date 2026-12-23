-- ====================================================
-- 0. Роль и база (выполнять от пользователя postgres)
-- ====================================================
-- CREATE ROLE messenger_user LOGIN PASSWORD 'pass';
-- CREATE DATABASE messenger_db OWNER messenger_user;

-- ====================================================
-- 1. Пользователи
-- ====================================================
-- username — уникальный логин, хранится с ведущим «@» (до 30 символов без него).
-- nickname — неуникальное отображаемое имя до 30 символов.
-- UNIQUE в PostgreSQL регистрозависимый, поэтому Ivan и ivan — разные аккаунты.
CREATE TABLE users (
    id SERIAL PRIMARY KEY,
    username VARCHAR(31) UNIQUE NOT NULL,
    nickname VARCHAR(30) NOT NULL,
    -- NULL допустим: при удалении аккаунта хэш стирается, вход становится невозможен.
    password_hash TEXT DEFAULT NULL,
    bio VARCHAR(150) DEFAULT NULL,
    birth_date DATE DEFAULT NULL,
    avatar_url TEXT DEFAULT NULL,
    theme VARCHAR(10) NOT NULL DEFAULT 'dark',
    -- Обновляется при подключении/отключении WebSocket: «был в …».
    last_seen_at TIMESTAMP WITH TIME ZONE DEFAULT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    deleted_at TIMESTAMP WITH TIME ZONE DEFAULT NULL,
    deleted_reason TEXT DEFAULT NULL,
    is_banned BOOLEAN NOT NULL DEFAULT FALSE,
    ban_reason TEXT DEFAULT NULL,
    banned_at TIMESTAMP WITH TIME ZONE DEFAULT NULL,
    favorites_is_pinned BOOLEAN NOT NULL DEFAULT FALSE,
    favorites_pinned_at TIMESTAMP DEFAULT NULL,
    -- На уровне базы дополнительно держим префикс и непустые значения.
    -- Набор символов проверяет backend/validation.py.
    CONSTRAINT users_username_prefix CHECK (username LIKE '@%'),
    CONSTRAINT users_username_not_empty CHECK (char_length(username) >= 2),
    CONSTRAINT users_nickname_not_empty CHECK (char_length(nickname) >= 1)
);

-- Индекс только на активных пользователях: частые запросы фильтруют deleted_at IS NULL.
CREATE INDEX ix_users_active ON users(id) WHERE deleted_at IS NULL;
-- Индекс на удалённых: для аудита и регламентного удаления бэкапов.
CREATE INDEX ix_users_deleted_at ON users(deleted_at) WHERE deleted_at IS NOT NULL;

-- Личные блокировки: blocker_id запретил blocked_id отправлять ему личные сообщения.
CREATE TABLE user_blocks (
    blocker_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    blocked_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (blocker_id, blocked_id),
    CONSTRAINT user_blocks_no_self CHECK (blocker_id <> blocked_id)
);
CREATE INDEX ix_user_blocks_blocked_id ON user_blocks(blocked_id);

-- ====================================================
-- 8. Задачи на физическое удаление данных (outbox для фонового воркера)
-- ====================================================
-- Гарантирует, что асинхронная очистка (S3, Redis, поисковый индекс, push)
-- не потеряется при падении воркера. Принцип at-least-once + идемпотентность.
CREATE TABLE account_deletion_jobs (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',   -- pending | done | failed
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 5,
    last_error TEXT DEFAULT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
);

-- Только необработанные джобы — воркеры берут их через FOR UPDATE SKIP LOCKED.
CREATE INDEX ix_account_deletion_jobs_pending
    ON account_deletion_jobs(user_id, status) WHERE status = 'pending';

-- ====================================================
-- 2. Чаты
-- ====================================================
-- pair_key для личного чата хранит "min_id:max_id" его участников.
-- UNIQUE не даёт создать второй чат между той же парой людей.
-- У групповых чатов он NULL, а несколько NULL в UNIQUE не конфликтуют.
CREATE TABLE chats (
    id SERIAL PRIMARY KEY,
    type VARCHAR(10) NOT NULL CONSTRAINT chats_type_check
        CHECK (type IN ('private', 'group', 'channel')),
    name VARCHAR(50) DEFAULT NULL,
    -- Аватар группы или канала: относительный путь
    -- /uploads/group_avatars/<uuid>.<ext>. У личных чатов NULL —
    -- показывается аватар собеседника.
    avatar_url TEXT DEFAULT NULL,
    pair_key VARCHAR(32) UNIQUE DEFAULT NULL,
    -- Владелец группы или канала: у группы удаляет других участников,
    -- у канала — единственный, кто публикует посты. У личных чатов NULL.
    owner_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- ====================================================
-- 3. Участники чатов
-- ====================================================
CREATE TABLE chat_members (
    chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    -- Максимальные id сообщений, которые клиент уже получил и прочитал.
    -- По ним отправитель понимает, какие галочки показывать.
    last_delivered_message_id INTEGER DEFAULT NULL,
    last_read_message_id INTEGER DEFAULT NULL,
    -- Личные настройки участника: закрепление чата, скрытие из списка
    -- и режим «без звука» (уведомления не приходят, счётчик остаётся).
    is_pinned BOOLEAN NOT NULL DEFAULT FALSE,
    pinned_at TIMESTAMP DEFAULT NULL,
    is_hidden BOOLEAN NOT NULL DEFAULT FALSE,
    hidden_at TIMESTAMP DEFAULT NULL,
    is_muted BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (chat_id, user_id)
);

-- ====================================================
-- 4. Сообщения
-- ====================================================
-- chat_id NULL означает, что сообщение лежит в «Избранном»:
-- это виртуальная папка без строки в chats, а не отдельный чат.
-- Копии в «Избранном» принадлежат владельцу (sender_id), а forwarded_from_nickname
-- хранит автора оригинала, чтобы показать «Переслано от …».
CREATE TABLE messages (
    id SERIAL PRIMARY KEY,
    chat_id INTEGER REFERENCES chats(id) ON DELETE CASCADE,
    sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    text TEXT DEFAULT NULL,
    media_url TEXT DEFAULT NULL,
    -- JSON-массив всех картинок; media_url хранит первую для старых клиентов.
    media_urls TEXT DEFAULT NULL,
    media_items TEXT DEFAULT NULL,
    -- Голосовое сообщение: путь к файлу и длительность в секундах (до 300).
    audio_url TEXT DEFAULT NULL,
    audio_duration INTEGER DEFAULT NULL,
    -- Видеосообщение-кружок: путь к файлу и длительность в секундах (до 60).
    video_note_url TEXT DEFAULT NULL,
    video_note_duration INTEGER DEFAULT NULL,
    music_url TEXT DEFAULT NULL,
    music_name VARCHAR(255) DEFAULT NULL,
    music_size BIGINT DEFAULT NULL,
    video_url TEXT DEFAULT NULL,
    video_name VARCHAR(255) DEFAULT NULL,
    video_size BIGINT DEFAULT NULL,
    video_thumbnail_url TEXT DEFAULT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    reply_to_id INTEGER REFERENCES messages(id) ON DELETE SET NULL,
    -- Снимок цитаты на момент ответа: оригинал может быть удалён или изменён.
    reply_to_nickname VARCHAR(30) DEFAULT NULL,
    reply_to_text TEXT DEFAULT NULL,
    -- Время последней правки; NULL — сообщение не редактировали.
    edited_at TIMESTAMP DEFAULT NULL,
    -- Немедленный отправитель оригинала при пересылке.
    forwarded_from_nickname VARCHAR(30) DEFAULT NULL,
    is_deleted BOOLEAN DEFAULT FALSE,
    -- Закреплённое сообщение чата (не больше одного на чат).
    is_pinned BOOLEAN NOT NULL DEFAULT FALSE,
    pinned_at TIMESTAMP DEFAULT NULL,
    pinned_by_id INTEGER REFERENCES users(id) ON DELETE SET NULL
);

-- last_message_id ссылается на messages, поэтому добавляем после её создания
ALTER TABLE chats ADD COLUMN last_message_id INTEGER REFERENCES messages(id) ON DELETE SET NULL;

-- ====================================================
-- 4.1. Просмотры постов каналов
-- ====================================================
-- Пара (message_id, user_id) уникальна: повторное открытие канала не
-- увеличивает счётчик. Автор поста тоже получает строку при публикации.
CREATE TABLE message_views (
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    viewed_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (message_id, user_id)
);

CREATE TABLE message_reactions (
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    emoji VARCHAR(16) NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (message_id, user_id)
);

CREATE TABLE message_comments (
    id SERIAL PRIMARY KEY,
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    text TEXT NOT NULL CHECK (char_length(btrim(text)) BETWEEN 1 AND 4000),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- ====================================================
-- 5. Контакты
-- ====================================================
CREATE TABLE contacts (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    contact_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (user_id, contact_user_id)
);

-- ====================================================
-- 6. Push-уведомления
-- ====================================================
-- FCM-токен устройства. Токен уникален: при смене аккаунта на телефоне
-- он переходит новому владельцу.
CREATE TABLE device_tokens (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token TEXT NOT NULL UNIQUE,
    platform VARCHAR(16) NOT NULL DEFAULT 'android',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Подписка браузера на Web Push: endpoint и ключи шифрования выдаёт
-- push-сервис браузера. Endpoint уникален, как и FCM-токен.
CREATE TABLE web_push_subscriptions (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    endpoint TEXT NOT NULL UNIQUE,
    p256dh TEXT NOT NULL,
    auth TEXT NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- ====================================================
-- Индексы
-- ====================================================
CREATE INDEX idx_messages_chat_created ON messages(chat_id, created_at DESC);
-- История грузится страницами по id (before_id).
CREATE INDEX idx_messages_chat_id_desc ON messages(chat_id, id DESC);
CREATE INDEX idx_messages_sender ON messages(sender_id);
CREATE INDEX idx_chat_members_user ON chat_members(user_id);
-- Поиск закреплённого сообщения при открытии чата.
CREATE INDEX idx_messages_pinned
    ON messages(chat_id) WHERE is_pinned = TRUE;
-- Закреплённые и скрытые чаты в списке пользователя.
CREATE INDEX idx_chat_members_hidden
    ON chat_members(user_id) WHERE is_hidden = TRUE;
CREATE INDEX idx_message_views_user ON message_views(user_id);
CREATE INDEX idx_message_reactions_user ON message_reactions(user_id);
CREATE INDEX idx_message_comments_message ON message_comments(message_id, id);
CREATE INDEX idx_message_comments_user ON message_comments(user_id);
CREATE INDEX idx_contacts_user ON contacts(user_id);
CREATE INDEX idx_device_tokens_user ON device_tokens(user_id);
CREATE INDEX idx_web_push_subscriptions_user ON web_push_subscriptions(user_id);
-- Частичный индекс: обычный idx_messages_chat_created избранное не покрывает.
-- Сортировка идёт по времени, поэтому владелец входит в ключ индекса.
CREATE INDEX idx_messages_favorites
    ON messages(sender_id, created_at DESC) WHERE chat_id IS NULL;

-- ====================================================
-- Триггер последнего сообщения
-- ====================================================
-- При chat_id IS NULL (сообщение в «Избранном») UPDATE не совпадёт ни с одной
-- строкой, поэтому папка в chats.last_message_id не попадёт.
--
-- search_path закреплён за функцией: pg_dump при загрузке данных выставляет пустой
-- search_path, и без этого UPDATE не смог бы найти таблицу chats.
CREATE OR REPLACE FUNCTION update_chat_last_message()
RETURNS TRIGGER AS $$
BEGIN
    UPDATE chats SET last_message_id = NEW.id WHERE id = NEW.chat_id;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
SET search_path = public, pg_temp;

CREATE TRIGGER chat_last_message_trigger
AFTER INSERT ON messages
FOR EACH ROW EXECUTE FUNCTION update_chat_last_message();

-- ====================================================
-- 7. Учёт миграций
-- ====================================================
-- Таблицу также создаёт backend/migrate.py для уже существующих баз.
-- Здесь она нужна, чтобы db.sh reset мог вернуть данные вместе с историей.
CREATE TABLE schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);