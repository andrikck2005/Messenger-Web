-- One stable identifier per app installation, independent of signed-in account.
CREATE TABLE IF NOT EXISTS registered_devices (
    device_id VARCHAR(128) PRIMARY KEY,
    platform VARCHAR(16) NOT NULL DEFAULT 'mobile',
    last_user_id INTEGER NULL,
    first_seen_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_seen_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_registered_devices_last_seen
    ON registered_devices(last_seen_at);
