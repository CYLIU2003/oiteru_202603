"""Delete one registration atomically, retaining dispense and audit history."""

from app.logger import get_logger
from app.repositories.admin_user_repository import AdminUserRepository
from app.repositories.card_deletion_repository import CardDeletionRepository
from app.repositories.history_repository import HistoryRepository

logger = get_logger(__name__)
repo = CardDeletionRepository()
admins = AdminUserRepository()
history = HistoryRepository()


class CardDeletionError(Exception):
    def __init__(self, code, message, status=400):
        self.code, self.message, self.status = code, message, status
        super().__init__(message)


def delete_card_registration(conn, user_id, admin_user_id):
    if type(admin_user_id) is not int or admin_user_id <= 0 or not admins.find_active_by_id(conn, admin_user_id):
        raise CardDeletionError("ADMIN_IDENTITY_REQUIRED", "再ログインしてから操作してください。", 403)
    if type(user_id) is not int or user_id <= 0:
        raise CardDeletionError("INVALID_USER_ID", "対象の利用者を確認してください。")
    user = repo.lock_user(conn, user_id)
    if not user:
        return {"user_id": user_id, "deleted": False, "already_deleted": True}
    card_ref = user["card_id_hash"] or user["card_id"]
    if repo.has_pending_dispense(conn, card_ref):
        raise CardDeletionError("DISPENSE_PENDING", "このカードに処理中・結果未確認の排出があります。完了を確認してから削除してください。", 409)
    repo.delete_user(conn, user_id)
    history.insert(conn, f"カード登録を削除 (ID:{user_id})", "system")
    admins.record_audit(conn, admin_user_id, "card_registration_deleted", "user", str(user_id))
    logger.info("Card registration deleted user_id=%s", user_id)
    return {"user_id": user_id, "deleted": True, "already_deleted": False}
