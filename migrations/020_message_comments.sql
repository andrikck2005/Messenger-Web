-- Текстовые комментарии к публикациям каналов.
CREATE TABLE IF NOT EXISTS message_comments (
    id SERIAL PRIMARY KEY,
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    text TEXT NOT NULL CHECK (char_length(btrim(text)) BETWEEN 1 AND 4000),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_message_comments_message
    ON message_comments(message_id, id);
CREATE INDEX IF NOT EXISTS idx_message_comments_user
    ON message_comments(user_id);
