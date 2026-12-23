-- Ordered mixed photo/video albums; file contents remain in uploads folders.
ALTER TABLE messages ADD COLUMN IF NOT EXISTS media_items TEXT DEFAULT NULL;
