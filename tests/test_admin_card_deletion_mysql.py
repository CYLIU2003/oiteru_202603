"""Real InnoDB: preserve history, block unfinished dispensing and roll back."""

import pytest

from app.services import card_deletion_service as service
from tests.conftest import run_sql

CARD="a"*64


@pytest.fixture
def conn(mysql_conn):
    run_sql(mysql_conn,"CREATE TABLE users (id INT PRIMARY KEY,card_id VARCHAR(255),card_id_hash VARCHAR(255)) ENGINE=InnoDB")
    run_sql(mysql_conn,"CREATE TABLE dispense_events (event_id VARCHAR(64) PRIMARY KEY,card_id VARCHAR(255),status VARCHAR(20)) ENGINE=InnoDB")
    run_sql(mysql_conn,"CREATE TABLE history (id INT AUTO_INCREMENT PRIMARY KEY,txt TEXT,type VARCHAR(20),created_at DATETIME) ENGINE=InnoDB")
    run_sql(mysql_conn,"CREATE TABLE admin_users (id INT PRIMARY KEY,username VARCHAR(64),role VARCHAR(32),is_active TINYINT) ENGINE=InnoDB")
    run_sql(mysql_conn,"CREATE TABLE admin_audit_logs (id INT AUTO_INCREMENT PRIMARY KEY,admin_user_id INT,action VARCHAR(64),target_type VARCHAR(32),target_id VARCHAR(64),created_at DATETIME) ENGINE=InnoDB")
    run_sql(mysql_conn,"INSERT INTO users VALUES (12,%s,%s),(13,'other','other')",(CARD,CARD))
    run_sql(mysql_conn,"INSERT INTO admin_users VALUES (7,'test-admin','administrator',1)")
    run_sql(mysql_conn,"INSERT INTO dispense_events VALUES ('past',%s,'recorded')",(CARD,))
    mysql_conn.commit()
    return mysql_conn


def test_only_target_registration_is_deleted_and_history_remains(conn):
    result=service.delete_card_registration(conn,12,7)
    conn.commit()
    assert result["deleted"]
    assert run_sql(conn,"SELECT id FROM users")==[{"id":13}]
    assert run_sql(conn,"SELECT event_id FROM dispense_events")==[{"event_id":"past"}]
    audit=run_sql(conn,"SELECT action,target_type,target_id FROM admin_audit_logs")
    assert audit==[{"action":"card_registration_deleted","target_type":"user","target_id":"12"}]
    assert CARD not in str(run_sql(conn,"SELECT txt FROM history"))
    assert service.delete_card_registration(conn,12,7)["already_deleted"]
    assert len(run_sql(conn,"SELECT * FROM admin_audit_logs"))==1


@pytest.mark.parametrize("status",["requested","authorized","dispensing","dispensed"])
def test_pending_physical_result_blocks_deletion(conn,status):
    run_sql(conn,"INSERT INTO dispense_events VALUES ('pending',%s,%s)",(CARD,status))
    with pytest.raises(service.CardDeletionError) as caught:
        service.delete_card_registration(conn,12,7)
    assert caught.value.code=="DISPENSE_PENDING"
    assert run_sql(conn,"SELECT id FROM users WHERE id=12")
    assert not run_sql(conn,"SELECT * FROM admin_audit_logs")


def test_failed_audit_rolls_back_deletion_and_history(conn,monkeypatch):
    def failure(*_):
        raise RuntimeError("audit unavailable")
    monkeypatch.setattr(service.admins,"record_audit",failure)
    with pytest.raises(RuntimeError):
        service.delete_card_registration(conn,12,7)
    conn.rollback()
    assert run_sql(conn,"SELECT id FROM users WHERE id=12")
    assert not run_sql(conn,"SELECT * FROM history")


def test_disabled_admin_cannot_delete(conn):
    run_sql(conn,"UPDATE admin_users SET is_active=0 WHERE id=7")
    with pytest.raises(service.CardDeletionError) as caught:
        service.delete_card_registration(conn,12,7)
    assert caught.value.status==403
    assert run_sql(conn,"SELECT id FROM users WHERE id=12")


def test_pending_check_sees_commit_after_admin_snapshot(conn,monkeypatch):
    """A normal SELECT would miss this authorization under REPEATABLE READ."""
    import pymysql
    from pymysql.cursors import DictCursor
    from tests.conftest import _mysql_settings
    database=run_sql(conn,"SELECT DATABASE() AS name")[0]["name"]
    assert database.endswith("_test")
    original=service.admins.find_active_by_id
    def authorize_between_reads(connection,admin_id):
        admin=original(connection,admin_id)
        other=pymysql.connect(**_mysql_settings(),database=database,cursorclass=DictCursor)
        try:
            run_sql(other,"INSERT INTO dispense_events VALUES ('new-authorization',%s,'authorized')",(CARD,))
            other.commit()
        finally:
            other.close()
        return admin
    monkeypatch.setattr(service.admins,"find_active_by_id",authorize_between_reads)
    with pytest.raises(service.CardDeletionError) as caught:
        service.delete_card_registration(conn,12,7)
    assert caught.value.code=="DISPENSE_PENDING"
    conn.rollback()
    assert run_sql(conn,"SELECT id FROM users WHERE id=12")
