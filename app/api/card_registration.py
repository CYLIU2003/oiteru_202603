"""Session-owned, CSRF-protected public registration from a selected child."""

import hashlib
import hmac
import re
import secrets

from flask import Blueprint, jsonify, request, session

from app.logger import get_logger
from app.services.card_registration_service import (
    RegistrationError, begin_registration, end_registration, get_registration, registration_units,
)
from db_adapter import get_connection

card_registration_bp = Blueprint("card_registration", __name__)
logger = get_logger(__name__)


def _purpose_options():
    return {"purpose": "usage"} if request.path.startswith("/api/v1/card-lookup") else {}


@card_registration_bp.after_request
def private_response(response):
    response.headers["Cache-Control"] = "no-store"
    return response


def _owner_hash():
    if "registration_owner" not in session:
        session["registration_owner"] = secrets.token_urlsafe(32)
    return hashlib.sha256(session["registration_owner"].encode()).hexdigest()


@card_registration_bp.before_request
def validate_csrf():
    if request.method == "POST":
        supplied = request.headers.get("X-CSRF-Token", "")
        expected = session.get("csrf_token", "")
        if not supplied or not expected or not hmac.compare_digest(supplied, expected):
            return jsonify(success=False, error={"code": "CSRF_FAILED"}), 400


@card_registration_bp.errorhandler(RegistrationError)
def registration_error(exc):
    return jsonify(success=False, error={"code": exc.code}), exc.status


@card_registration_bp.errorhandler(Exception)
def unexpected_error(exc):
    # Never include raw card IDs, secrets, DB statements or exception values.
    logger.error("Remote card registration failed type=%s", type(exc).__name__)
    return jsonify(success=False, error={"code": "REGISTRATION_UNAVAILABLE"}), 503


@card_registration_bp.route("/api/v1/card-registration/units", methods=["GET"])
@card_registration_bp.route("/api/v1/card-lookup/units", methods=["GET"])
def list_units():
    _owner_hash()
    with get_connection() as conn:
        units = registration_units(conn)
    return jsonify(success=True, data={"units": units})


@card_registration_bp.route("/api/v1/card-registration", methods=["POST"])
@card_registration_bp.route("/api/v1/card-lookup", methods=["POST"])
def start():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise RegistrationError("INVALID_INPUT", 400)
    unit_name = data.get("unit_name")
    request_id = data.get("request_id")
    if not isinstance(unit_name, str) or not 1 <= len(unit_name) <= 255:
        raise RegistrationError("INVALID_INPUT", 400)
    if not isinstance(request_id, str) or not re.fullmatch(r"[0-9a-f]{32}", request_id):
        raise RegistrationError("INVALID_INPUT", 400)
    with get_connection() as conn:
        result = begin_registration(conn, unit_name, request_id, _owner_hash(), **_purpose_options())
    return jsonify(success=True, data=result)


@card_registration_bp.route("/api/v1/card-registration/<request_id>", methods=["GET", "POST"])
@card_registration_bp.route("/api/v1/card-lookup/<request_id>", methods=["GET", "POST"])
def registration(request_id):
    if not re.fullmatch(r"[0-9a-f]{32}", request_id):
        raise RegistrationError("INVALID_INPUT", 400)
    with get_connection() as conn:
        if request.method == "GET":
            result = get_registration(conn, request_id, _owner_hash(), **_purpose_options())
        else:
            data = request.get_json(silent=True)
            if not isinstance(data, dict) or data.get("action") not in ("cancel", "release"):
                raise RegistrationError("INVALID_INPUT", 400)
            result = end_registration(conn, request_id, _owner_hash(), release=data["action"] == "release", **_purpose_options())
    return jsonify(success=True, data=result)
