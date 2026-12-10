"""Extend the shared per-device scan lease for read-only usage checks."""

from db_adapter import db


def migrate(conn):
    columns = {row["COLUMN_NAME"] for row in db.fetchall(conn, """
        SELECT COLUMN_NAME FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'card_registration_requests'
    """)}
    if "purpose" not in columns:
        db.execute(conn, "ALTER TABLE card_registration_requests ADD COLUMN purpose VARCHAR(16) NOT NULL DEFAULT 'registration'")
    if "result_json" not in columns:
        db.execute(conn, "ALTER TABLE card_registration_requests ADD COLUMN result_json TEXT NULL")
