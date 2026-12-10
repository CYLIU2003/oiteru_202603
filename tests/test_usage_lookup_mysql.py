"""MySQL: lookup leases share exclusion with registration and preserve all inventory."""

import json
from datetime import datetime, timedelta

import pytest

from tests.test_remote_card_registration_mysql import conn, REQUEST, OWNER, CARD, SCAN
from tests.conftest import run_sql
from app.services import card_registration_service as service


@pytest.mark.parametrize("known,allow,stock", [(True, 1, 2), (True, 0, 0), (False, 1, 2)])
def test_usage_never_changes_users_history_inventory_or_events(conn, known, allow, stock):
    if known:
        run_sql(conn, "INSERT INTO users(card_id,card_id_hash,stock,allow,total,last_reset_date) VALUES (%s,%s,%s,%s,7,CURDATE())", (CARD, CARD, stock, allow))
    tables = ["users", "units", "dispense_events", "history"]
    before = {table: run_sql(conn, "SELECT * FROM " + table) for table in tables}
    service.begin_registration(conn, "rpi2", REQUEST, OWNER, purpose="usage")
    response = service.handle_registration_scan(conn, "rpi2", CARD, SCAN)
    assert response["registration_only"] and response["scan_only"] and not response["authorized"]
    assert response["event_id"] is None and response["scan_purpose"] == "usage"
    result = service.get_registration(conn, REQUEST, OWNER, purpose="usage")
    assert result["usage"]["registered"] == known
    if known:
        assert result["usage"]["stock"] == stock and result["usage"]["allow"] == bool(allow)
    assert {table: run_sql(conn, "SELECT * FROM " + table) for table in tables} == before
    assert CARD not in json.dumps(run_sql(conn, "SELECT * FROM card_registration_requests"), default=str)
    assert service.handle_registration_scan(conn, "rpi2", CARD, SCAN) == response


def test_lookup_and_registration_cannot_overlap_or_reuse_ids_for_different_purpose(conn):
    service.begin_registration(conn, "rpi2", REQUEST, OWNER, purpose="usage")
    with pytest.raises(service.RegistrationError, match="UNIT_BUSY"):
        service.begin_registration(conn, "rpi2", "e" * 32, OWNER)
    with pytest.raises(service.RegistrationError, match="REQUEST_CONFLICT"):
        service.begin_registration(conn, "rpi2", REQUEST, OWNER)
    for purpose, owner in [("registration", OWNER), ("usage", "e" * 64)]:
        with pytest.raises(service.RegistrationError, match="REQUEST_NOT_FOUND"):
            service.get_registration(conn, REQUEST, owner, purpose=purpose)
        with pytest.raises(service.RegistrationError, match="REQUEST_NOT_FOUND"):
            service.end_registration(conn, REQUEST, owner, purpose=purpose)


@pytest.mark.parametrize("action", ["cancel", "expire"])
def test_expiry_and_cancel_consume_next_touch_without_dispensing(conn, action):
    service.begin_registration(conn, "rpi2", REQUEST, OWNER, purpose="usage")
    if action == "cancel":
        service.end_registration(conn, REQUEST, OWNER, purpose="usage")
    else:
        run_sql(conn, "UPDATE card_registration_requests SET expires_at=%s", (datetime.now() - timedelta(seconds=1),))
    result = service.handle_registration_scan(conn, "rpi2", CARD, SCAN)
    assert result["scan_only"] and not result["authorized"] and result["event_id"] is None
    assert not run_sql(conn, "SELECT * FROM dispense_events")
    assert not run_sql(conn, "SELECT * FROM users")


def test_completed_lookup_holds_reader_until_release_and_expires_private_result(conn):
    service.begin_registration(conn, "rpi2", REQUEST, OWNER, purpose="usage")
    service.handle_registration_scan(conn, "rpi2", CARD, SCAN)
    assert service.handle_registration_scan(conn, "rpi2", CARD, "e" * 32)["scan_only"]
    service.end_registration(conn, REQUEST, OWNER, release=True, purpose="usage")
    assert service.handle_registration_scan(conn, "rpi2", CARD, SCAN)["scan_only"]
    assert service.handle_registration_scan(conn, "rpi2", CARD, "e" * 32) is None
    run_sql(conn, "UPDATE card_registration_requests SET expires_at=%s", (datetime.now() - timedelta(seconds=1),))
    assert "usage" not in service.get_registration(conn, REQUEST, OWNER, purpose="usage")
