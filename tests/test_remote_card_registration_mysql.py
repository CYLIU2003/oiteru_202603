"""InnoDB integration: registration leases never consume dispense inventory."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest

from app.card_registration_migration import migrate
from app.card_lookup_migration import migrate as migrate_lookup
from app.services import card_registration_service as service
from tests.conftest import run_sql

REQUEST = "a" * 32
OWNER = "b" * 64
CARD = "c" * 64
SCAN = "d" * 32


@pytest.fixture
def conn(mysql_conn):
    run_sql(mysql_conn, "CREATE TABLE units (name VARCHAR(255) PRIMARY KEY, stock INT DEFAULT 10, last_seen DATETIME) ENGINE=InnoDB")
    run_sql(mysql_conn, "CREATE TABLE unit_config_snapshots (unit_name VARCHAR(255) PRIMARY KEY, config_json TEXT) ENGINE=InnoDB")
    run_sql(mysql_conn, "CREATE TABLE users (id INT AUTO_INCREMENT PRIMARY KEY, card_id VARCHAR(255) UNIQUE, card_id_hash VARCHAR(255), entry VARCHAR(50), stock INT, allow TINYINT DEFAULT 1, last_reset_date DATE, total INT DEFAULT 0, card_uid VARCHAR(64) NULL) ENGINE=InnoDB")
    run_sql(mysql_conn, "CREATE TABLE history (id INT AUTO_INCREMENT PRIMARY KEY, txt TEXT, type VARCHAR(20), created_at DATETIME) ENGINE=InnoDB")
    run_sql(mysql_conn, "CREATE TABLE settings (id INT PRIMARY KEY, auto_register_stock INT) ENGINE=InnoDB")
    run_sql(mysql_conn, "INSERT INTO settings VALUES (1, 2)")
    run_sql(mysql_conn, "CREATE TABLE dispense_events (event_id VARCHAR(64) PRIMARY KEY, unit_name VARCHAR(255), status VARCHAR(20)) ENGINE=InnoDB")
    run_sql(mysql_conn, "INSERT INTO units VALUES ('rpi2', 10, NOW()), ('other', 10, NOW())")
    for unit in ("rpi2", "other"):
        run_sql(mysql_conn, "INSERT INTO unit_config_snapshots VALUES (%s, %s)", (unit, json.dumps({"REMOTE_CARD_REGISTRATION": 1, "OFFLINE_MODE_ENABLED": False})))
    migrate(mysql_conn)
    migrate_lookup(mysql_conn)
    mysql_conn.commit()
    return mysql_conn


def test_registration_is_atomic_pseudonymous_and_idempotent(conn):
    service.begin_registration(conn, "rpi2", REQUEST, OWNER)
    result = service.handle_registration_scan(conn, "rpi2", CARD, SCAN)
    assert result["registration_only"] and not result["authorized"] and result["event_id"] is None
    assert result["result_code"] == "REGISTERED"
    assert service.handle_registration_scan(conn, "rpi2", CARD, SCAN) == result
    assert len(run_sql(conn, "SELECT * FROM users")) == 1
    assert run_sql(conn, "SELECT stock FROM units WHERE name='rpi2'")[0]["stock"] == 10
    assert not run_sql(conn, "SELECT * FROM dispense_events")
    assert len(run_sql(conn, "SELECT * FROM history")) == 1
    assert CARD not in json.dumps(run_sql(conn, "SELECT * FROM card_registration_requests"), default=str)
    assert CARD not in str(run_sql(conn, "SELECT * FROM history"))


def test_existing_disabled_card_keeps_allowance(conn):
    run_sql(conn, "INSERT INTO users(card_id, card_id_hash, stock, allow, total) VALUES (%s,%s,0,0,7)", (CARD, CARD))
    service.begin_registration(conn, "rpi2", REQUEST, OWNER)
    assert service.handle_registration_scan(conn, "rpi2", CARD, SCAN)["result_code"] == "ALREADY_REGISTERED"
    assert run_sql(conn, "SELECT stock, allow, total FROM users") == [{"stock": 0, "allow": 0, "total": 7}]


def test_ownership_exclusivity_and_device_scope(conn):
    first = service.begin_registration(conn, "rpi2", REQUEST, OWNER)
    assert service.begin_registration(conn, "rpi2", REQUEST, OWNER) == first
    with pytest.raises(service.RegistrationError, match="UNIT_BUSY"):
        service.begin_registration(conn, "rpi2", "f" * 32, "e" * 64)
    with pytest.raises(service.RegistrationError, match="REQUEST_NOT_FOUND"):
        service.get_registration(conn, REQUEST, "e" * 64)
    with pytest.raises(service.RegistrationError, match="REQUEST_NOT_FOUND"):
        service.end_registration(conn, REQUEST, "e" * 64)
    assert service.handle_registration_scan(conn, "other", CARD, SCAN) is None


@pytest.mark.parametrize("action", ["cancel", "expire"])
def test_cancel_and_expiry_swallow_next_touch_and_retries(conn, action):
    service.begin_registration(conn, "rpi2", REQUEST, OWNER)
    if action == "cancel":
        service.end_registration(conn, REQUEST, OWNER)
    else:
        run_sql(conn, "UPDATE card_registration_requests SET expires_at=%s", (datetime.now() - timedelta(seconds=1),))
    response = service.handle_registration_scan(conn, "rpi2", CARD, SCAN)
    assert response["registration_only"] and not response["success"]
    assert not run_sql(conn, "SELECT * FROM users")
    assert service.handle_registration_scan(conn, "rpi2", CARD, SCAN) == response
    assert service.handle_registration_scan(conn, "rpi2", CARD, "1" * 32) is None


def test_completed_guard_and_explicit_release(conn):
    service.begin_registration(conn, "rpi2", REQUEST, OWNER)
    service.handle_registration_scan(conn, "rpi2", CARD, SCAN)
    assert service.handle_registration_scan(conn, "rpi2", "1" * 64, "2" * 32)["registration_only"]
    assert len(run_sql(conn, "SELECT * FROM users")) == 1
    service.end_registration(conn, REQUEST, OWNER, release=True)
    assert service.handle_registration_scan(conn, "rpi2", CARD, SCAN)["registration_only"]
    assert service.handle_registration_scan(conn, "rpi2", CARD, "2" * 32) is None


def test_rollback_keeps_request_waiting(conn, monkeypatch):
    service.begin_registration(conn, "rpi2", REQUEST, OWNER)
    conn.commit()
    monkeypatch.setattr(service.history, "insert", lambda *_: (_ for _ in ()).throw(RuntimeError("db failure")))
    with pytest.raises(RuntimeError):
        service.handle_registration_scan(conn, "rpi2", CARD, SCAN)
    conn.rollback()
    assert not run_sql(conn, "SELECT * FROM users")
    assert service.get_registration(conn, REQUEST, OWNER)["status"] == "waiting"


def test_offline_or_old_clients_cannot_start_registration(conn):
    run_sql(conn, "UPDATE unit_config_snapshots SET config_json='{}'")
    assert not service.registration_units(conn)
    with pytest.raises(service.RegistrationError, match="UNIT_UNAVAILABLE"):
        service.begin_registration(conn, "rpi2", REQUEST, OWNER)


def test_inflight_dispense_prevents_registration(conn):
    run_sql(conn, "INSERT INTO dispense_events VALUES ('pending','rpi2','authorized')")
    with pytest.raises(service.RegistrationError, match="DISPENSE_PENDING"):
        service.begin_registration(conn, "rpi2", REQUEST, OWNER)


def test_legacy_scan_cannot_consume_lease_or_dispense(conn):
    service.begin_registration(conn, "rpi2", REQUEST, OWNER)
    response = service.handle_registration_scan(conn, "rpi2", CARD, None)
    assert response["registration_only"] and not response["authorized"]
    assert not run_sql(conn, "SELECT * FROM users")
    assert service.get_registration(conn, REQUEST, OWNER)["status"] == "waiting"


def test_two_connections_cannot_arm_same_child(conn):
    import pymysql
    from tests.conftest import _mysql_settings
    from pymysql.cursors import DictCursor
    database = run_sql(conn, "SELECT DATABASE() AS name")[0]["name"]
    assert database.endswith("_test")
    conn.commit()
    def start(index):
        other = pymysql.connect(**_mysql_settings(), database=database, cursorclass=DictCursor)
        try:
            with other:
                result = service.begin_registration(other, "rpi2", str(index) * 32, hashlib.sha256(str(index).encode()).hexdigest())
                other.commit()
                return result["status"]
        except service.RegistrationError as error:
            return error.code
        finally:
            if other.open:
                other.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(start, (1, 2))) == ["UNIT_BUSY", "waiting"]


def test_duplicate_request_id_cannot_overwrite_other_child_owner(conn):
    import pymysql
    service.begin_registration(conn, "rpi2", REQUEST, OWNER)
    conn.commit()
    with pytest.raises(pymysql.IntegrityError):
        service.begin_registration(conn, "other", REQUEST, "e" * 64)
    conn.rollback()
    assert service.get_registration(conn, REQUEST, OWNER)["unit_name"] == "rpi2"
    with pytest.raises(service.RegistrationError, match="REQUEST_NOT_FOUND"):
        service.get_registration(conn, REQUEST, "e" * 64)
