"""Additive migration for session-owned remote card registration."""

from db_adapter import db


def migrate(conn):
    db.execute(conn, """
        CREATE TABLE IF NOT EXISTS card_registration_requests (
            unit_name VARCHAR(255) PRIMARY KEY,
            request_id CHAR(32) NOT NULL UNIQUE,
            owner_hash CHAR(64) NOT NULL,
            status VARCHAR(20) NOT NULL,
            result_code VARCHAR(40) NULL,
            last_scan_id CHAR(32) NULL,
            expires_at DATETIME NOT NULL,
            released_at DATETIME NULL,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            INDEX idx_registration_expiry (expires_at),
            FOREIGN KEY (unit_name) REFERENCES units(name) ON DELETE CASCADE
        ) ENGINE=InnoDB
    """)
