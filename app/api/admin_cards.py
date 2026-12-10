"""Authenticated card-registration deletion for the users list."""

import hmac

from flask import Blueprint, flash, jsonify, redirect, request, session, url_for

from app.logger import get_logger
from app.services.card_deletion_service import CardDeletionError, delete_card_registration
from db_adapter import get_connection

admin_cards_bp = Blueprint("admin_cards", __name__)
logger = get_logger(__name__)


def _authorize():
    if not session.get("admin_logged_in"):
        raise CardDeletionError("UNAUTHORIZED", "管理者ログインが必要です。", 401)
    if type(session.get("admin_user_id")) is not int:
        raise CardDeletionError("ADMIN_IDENTITY_REQUIRED", "再ログインしてください。", 403)
    supplied = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token", "")
    expected = session.get("csrf_token", "")
    if not supplied or not expected or not hmac.compare_digest(supplied, expected):
        raise CardDeletionError("CSRF_FAILED", "画面を再読み込みしてから操作してください。", 400)


def _delete(user_id):
    with get_connection() as conn:
        return delete_card_registration(conn, user_id, session["admin_user_id"])


@admin_cards_bp.route("/api/v1/admin/users/<int:user_id>/card-registration", methods=["DELETE"])
def delete_registration(user_id):
    try:
        _authorize()
        data = request.get_json(silent=True)
        if (not isinstance(data, dict) or data.get("confirmed") is not True
                or type(data.get("user_id")) is not int or data["user_id"] != user_id):
            raise CardDeletionError("CONFIRMATION_REQUIRED", "削除する利用者を確認してください。")
        result = _delete(user_id)
    except CardDeletionError as exc:
        return jsonify(success=False, error={"code": exc.code, "message": exc.message}), exc.status
    except Exception as exc:
        logger.error("Card deletion failed type=%s", type(exc).__name__)
        return jsonify(success=False, error={"code": "DELETE_FAILED", "message": "削除できませんでした。もう一度お試しください。"}), 503
    return jsonify(success=True, data=result)


def delete_from_detail(user_id):
    """Keep the existing detail form on the same audited, guarded service."""
    try:
        _authorize()
        _delete(user_id)
    except CardDeletionError as exc:
        flash(exc.message, "error")
    except Exception as exc:
        logger.error("Card deletion failed type=%s", type(exc).__name__)
        flash("削除できませんでした。もう一度お試しください。", "error")
    else:
        flash(f"利用者ID {user_id} のカード登録を削除しました。", "success")
    return redirect(url_for("admin_users"), code=303)
