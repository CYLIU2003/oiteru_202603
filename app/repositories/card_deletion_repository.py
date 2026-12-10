"""Lock card registrations and check unfinished physical operations."""

from app.repositories.base import BaseRepository


class CardDeletionRepository(BaseRepository):
    def lock_user(self, conn, user_id):
        return self.fetch_one(conn, """
            SELECT id, card_id, card_id_hash FROM users WHERE id = ? FOR UPDATE
        """, (user_id,))

    def has_pending_dispense(self, conn, card_ref):
        return self.fetch_one(conn, """
            SELECT event_id FROM dispense_events WHERE card_id = ?
              AND status IN ('requested', 'authorized', 'dispensing', 'dispensed') LIMIT 1 FOR SHARE
        """, (card_ref,)) is not None

    def delete_user(self, conn, user_id):
        return self.delete(conn, "DELETE FROM users WHERE id = ?", (user_id,))
