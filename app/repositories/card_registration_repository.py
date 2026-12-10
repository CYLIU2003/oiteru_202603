"""Persistent, per-device registration leases (MySQL/InnoDB)."""

from app.repositories.base import BaseRepository


class CardRegistrationRepository(BaseRepository):
    def lock_unit(self, conn, unit_name):
        return self.fetch_one(conn, "SELECT name FROM units WHERE name = ? FOR UPDATE", (unit_name,))

    def candidates(self, conn):
        return self.fetch_all(conn, """
            SELECT u.name, u.last_seen, s.config_json
            FROM units u JOIN unit_config_snapshots s ON s.unit_name = u.name
            WHERE u.last_seen >= DATE_SUB(NOW(), INTERVAL 90 SECOND)
            ORDER BY u.name
        """)

    def get(self, conn, unit_name):
        return self.fetch_one(conn, "SELECT * FROM card_registration_requests WHERE unit_name = ? FOR UPDATE", (unit_name,))

    def has_pending_dispense(self, conn, unit_name):
        return self.fetch_one(conn, """
            SELECT event_id FROM dispense_events WHERE unit_name = ?
              AND status IN ('requested', 'authorized', 'dispensing', 'dispensed') LIMIT 1 FOR SHARE
        """, (unit_name,)) is not None

    def find_request(self, conn, request_id, owner_hash):
        return self.fetch_one(conn, """
            SELECT * FROM card_registration_requests
            WHERE request_id = ? AND owner_hash = ?
        """, (request_id, owner_hash))

    def begin(self, conn, unit_name, request_id, owner_hash, now, expires_at, purpose="registration"):
        # Never upsert on request_id: a duplicate ID for a different child must
        # not overwrite that child's browser owner or registration lease.
        if self.get(conn, unit_name):
            self.update(conn, """
                UPDATE card_registration_requests SET request_id = ?, owner_hash = ?,
                    status = 'waiting', result_code = NULL, last_scan_id = NULL,
                    expires_at = ?, released_at = NULL, created_at = ?, updated_at = ?,
                    purpose = ?, result_json = NULL
                WHERE unit_name = ?
            """, (request_id, owner_hash, expires_at, now, now, purpose, unit_name))
            return
        self.execute(conn, """
            INSERT INTO card_registration_requests
                (unit_name, request_id, owner_hash, status, result_code,
                 last_scan_id, expires_at, released_at, created_at, updated_at, purpose)
            VALUES (?, ?, ?, 'waiting', NULL, NULL, ?, NULL, ?, ?, ?)
        """, (unit_name, request_id, owner_hash, expires_at, now, now, purpose))

    def finish(self, conn, unit_name, status, code, now, scan_id=None, release=False, result_json=None):
        self.update(conn, """
            UPDATE card_registration_requests SET status = ?, result_code = ?,
                last_scan_id = COALESCE(?, last_scan_id), updated_at = ?,
                released_at = CASE WHEN ? THEN ? ELSE released_at END,
                result_json = COALESCE(?, result_json)
            WHERE unit_name = ?
        """, (status, code, scan_id, now, release, now, result_json, unit_name))
