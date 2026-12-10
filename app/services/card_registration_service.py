"""Register from an authenticated child scan without reserving a dispense."""

import json
from datetime import datetime, timedelta

from app.logger import get_logger
from app.repositories.card_registration_repository import CardRegistrationRepository
from app.repositories.history_repository import HistoryRepository
from app.repositories.settings_repository import SettingsRepository
from app.repositories.user_repository import UserRepository
from app.services import settings_service
from app.services.usage_lookup_service import lookup_usage

logger = get_logger(__name__)
repo = CardRegistrationRepository()
users = UserRepository()
history = HistoryRepository()


class RegistrationError(Exception):
    def __init__(self, code, status=409):
        self.code, self.status = code, status
        super().__init__(code)


def registration_units(conn):
    """Only updated, online, parent-managed clients with offline dispense disabled."""
    result = []
    for row in repo.candidates(conn):
        try:
            config = json.loads(row["config_json"])
        except (TypeError, ValueError):
            continue
        if config.get("REMOTE_CARD_REGISTRATION") == 1 and config.get("OFFLINE_MODE_ENABLED") is False:
            result.append({"name": row["name"]})
    return result


def public_status(row, now=None):
    now = now or datetime.now()
    status = row["status"]
    if status == "waiting" and row["expires_at"] <= now:
        status = "expired"
    result = {
        "request_id": row["request_id"], "unit_name": row["unit_name"],
        "status": status, "result_code": row["result_code"],
        "seconds_remaining": max(0, int((row["expires_at"] - now).total_seconds())),
        "released": row["released_at"] is not None,
        "purpose": row.get("purpose", "registration"),
    }
    if result["purpose"] == "usage" and row.get("result_json") and row["expires_at"] > now:
        result["usage"] = json.loads(row["result_json"])
    return result


def begin_registration(conn, unit_name, request_id, owner_hash, purpose="registration"):
    if purpose not in ("registration", "usage"):
        raise RegistrationError("INVALID_INPUT", 400)
    if not repo.lock_unit(conn, unit_name):
        raise RegistrationError("UNIT_UNAVAILABLE", 404)
    now = datetime.now()
    previous = repo.get(conn, unit_name)
    if previous and previous["request_id"] == request_id:
        if previous["owner_hash"] != owner_hash or previous.get("purpose", "registration") != purpose:
            raise RegistrationError("REQUEST_CONFLICT")
        return public_status(previous, now)
    if not any(unit["name"] == unit_name for unit in registration_units(conn)):
        raise RegistrationError("UNIT_UNAVAILABLE")
    if repo.has_pending_dispense(conn, unit_name):
        raise RegistrationError("DISPENSE_PENDING")
    if previous and previous["released_at"] is None and previous["expires_at"] > now:
        raise RegistrationError("UNIT_BUSY")
    repo.begin(conn, unit_name, request_id, owner_hash, now, now + timedelta(seconds=60), purpose)
    logger.info("Card registration waiting request_id=%s device_id=%s", request_id, unit_name)
    return public_status(repo.get(conn, unit_name), now)


def get_registration(conn, request_id, owner_hash, purpose="registration"):
    row = repo.find_request(conn, request_id, owner_hash)
    if not row or row.get("purpose", "registration") != purpose:
        raise RegistrationError("REQUEST_NOT_FOUND", 404)
    return public_status(row)


def end_registration(conn, request_id, owner_hash, release=False, purpose="registration"):
    row = repo.find_request(conn, request_id, owner_hash)
    if not row or row.get("purpose", "registration") != purpose:
        raise RegistrationError("REQUEST_NOT_FOUND", 404)
    repo.lock_unit(conn, row["unit_name"])
    # Re-read after the lock; a scan may have completed while cancellation waited.
    row = repo.get(conn, row["unit_name"])
    if row["request_id"] != request_id or row["owner_hash"] != owner_hash or row.get("purpose", "registration") != purpose:
        raise RegistrationError("REQUEST_NOT_FOUND", 404)
    if release and row["status"] == "waiting" and row["expires_at"] > datetime.now():
        raise RegistrationError("STILL_WAITING")
    status = row["status"] if row["status"] != "waiting" else "cancelled"
    code = row["result_code"] or "REGISTRATION_CANCELLED"
    repo.finish(conn, row["unit_name"], status, code, datetime.now(), release=release)
    return public_status(repo.get(conn, row["unit_name"]))


def handle_registration_scan(conn, unit_name, card_ref, scan_id):
    """Return a registration-only response, or None for the normal dispense path.

    The unit row serializes starts, scans and cancellation across Gunicorn workers.
    A cancelled/expired lease consumes one subsequent touch without dispensing.
    A successful lease keeps swallowing touches until explicit release/expiry.
    """
    repo.lock_unit(conn, unit_name)
    row = repo.get(conn, unit_name)
    if not row:
        return None
    if row["released_at"] is not None and (not scan_id or scan_id != row["last_scan_id"]):
        return None
    now = datetime.now()
    if row["released_at"] is None:
        if row["status"] == "waiting" and row["expires_at"] > now:
            if not scan_id:
                # Older devices must never dispense or consume the lease.
                return _scan_response(row, "CLIENT_UPDATE_REQUIRED")
            if row.get("purpose") == "usage":
                result = lookup_usage(conn, card_ref)
                code = "USAGE_FOUND" if result["registered"] else "CARD_NOT_REGISTERED"
                repo.finish(conn, unit_name, "completed", code, now, scan_id,
                            result_json=json.dumps(result, ensure_ascii=False))
                return _scan_response(repo.get(conn, unit_name), code)
            existing = users.find_by_card_ref(conn, card_ref)
            code = "ALREADY_REGISTERED" if existing else "REGISTERED"
            if not existing:
                # Existing users retain their limits, disabled state and history.
                # Read the DB setting in this transaction, not a worker's stale cache.
                settings = SettingsRepository().find(conn)
                initial_stock = settings.auto_register_stock if settings else settings_service.server_settings["auto_register_stock"]
                users.insert(conn, card_ref, now.strftime("%Y-%m-%d %H:%M"),
                             int(initial_stock),
                             card_id_hash=card_ref, last_reset_date=now.strftime("%Y-%m-%d"))
                history.insert(conn, f"子機から学生証登録 request_id={row['request_id']} device_id={unit_name}", "system")
            repo.finish(conn, unit_name, "completed", code, now, scan_id)
            logger.info("Card registration completed request_id=%s device_id=%s code=%s",
                        row["request_id"], unit_name, code)
        elif row["status"] == "cancelled" or row["expires_at"] <= now:
            code = row["result_code"] or "REGISTRATION_EXPIRED"
            status = row["status"] if row["status"] != "waiting" else "expired"
            repo.finish(conn, unit_name, status, code, now, scan_id, release=True)
        row = repo.get(conn, unit_name)
    return _scan_response(row, row["result_code"])


def _scan_response(row, code):
    return {
        "success": code in ("REGISTERED", "ALREADY_REGISTERED", "USAGE_FOUND", "CARD_NOT_REGISTERED"),
        "authorized": False, "registration_only": True, "event_id": None,
        "registration_request_id": row["request_id"], "result_code": code,
        "scan_only": True, "scan_purpose": row.get("purpose", "registration"),
    }
