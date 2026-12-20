-- Per-user pin state for the virtual Favorites chat.
ALTER TABLE users
    ADD COLUMN IF NOT EXISTS favorites_is_pinned BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS favorites_pinned_at TIMESTAMP DEFAULT NULL;
