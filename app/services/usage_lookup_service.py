"""Read-only usage presentation: never register, reserve, dispense or reset rows."""

from app.repositories.settings_repository import SettingsRepository
from app.repositories.user_repository import UserRepository
from app.services.user_service import get_period_start_date


def lookup_usage(conn, card_ref):
    user = UserRepository().find_by_card_ref(conn, card_ref)
    if not user:
        return {"registered": False}
    settings = SettingsRepository().find(conn)
    stock = user.stock
    # Show the same allowance the next authorization will calculate, without
    # changing inventory or the user's last-reset date just for viewing it.
    if settings and user.last_reset_date and user.last_reset_date < get_period_start_date(settings.limit_period):
        stock = settings.auto_register_stock
    return {"registered": True, "allow": user.allow == 1, "stock": stock,
            "total": user.total, "entry": str(user.entry or "—")}
