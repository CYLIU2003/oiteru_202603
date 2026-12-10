"""Admin deletion API permissions, confirmation and responsive page contract."""

from contextlib import contextmanager

import pytest
from flask import Flask

from app.api import admin_cards as api
from app.services.card_deletion_service import CardDeletionError


@pytest.fixture
def client(monkeypatch):
    app = Flask(__name__)
    app.secret_key = "admin-delete-test-session"
    app.register_blueprint(api.admin_cards_bp)
    @contextmanager
    def connection():
        yield object()
    monkeypatch.setattr(api, "get_connection", connection)
    return app.test_client()


def login(client, identity=7):
    with client.session_transaction() as session:
        session["admin_logged_in"] = True
        if identity is not None:
            session["admin_user_id"] = identity
        session["csrf_token"] = "test-csrf"


def remove(client, body=None, csrf="test-csrf"):
    return client.delete("/api/v1/admin/users/12/card-registration",
                         json=body if body is not None else {"user_id":12,"confirmed":True},
                         headers={"X-CSRF-Token":csrf})


def test_unauthenticated_request_cannot_delete(client, monkeypatch):
    monkeypatch.setattr(api, "delete_card_registration", lambda *_: pytest.fail("unauthorized deletion"))
    assert remove(client).status_code == 401
    assert client.get("/api/v1/admin/users/12/card-registration").status_code == 405


def test_authenticated_identity_and_csrf_are_required(client, monkeypatch):
    monkeypatch.setattr(api, "delete_card_registration", lambda *_: pytest.fail("invalid authorization"))
    login(client, None)
    assert remove(client).status_code == 403
    login(client)
    assert remove(client, csrf="").status_code == 400
    assert remove(client, csrf="wrong").status_code == 400


@pytest.mark.parametrize("body", [{}, {"confirmed":True,"user_id":13}, {"confirmed":"yes","user_id":12}, {"confirmed":True,"user_id":"12"}, []])
def test_confirmation_must_match_target(client, monkeypatch, body):
    login(client)
    monkeypatch.setattr(api, "delete_card_registration", lambda *_: pytest.fail("unconfirmed deletion"))
    assert remove(client, body).status_code == 400


def test_delete_returns_json_without_redirecting(client, monkeypatch):
    login(client)
    calls=[]
    monkeypatch.setattr(api,"delete_card_registration",lambda conn,user,admin:calls.append((user,admin)) or {"user_id":user,"deleted":True,"already_deleted":False})
    response=remove(client)
    assert response.status_code==200 and response.json["success"]
    assert response.headers.get("Location") is None
    assert calls==[(12,7)]


def test_pending_dispense_is_reported_without_deleting(client, monkeypatch):
    login(client)
    def pending(*_):
        raise CardDeletionError("DISPENSE_PENDING","排出完了を確認してください。",409)
    monkeypatch.setattr(api,"delete_card_registration",pending)
    response=remove(client)
    assert response.status_code==409
    assert response.json["error"]["code"]=="DISPENSE_PENDING"


def test_db_failure_does_not_expose_exception_contents(client, monkeypatch):
    login(client)
    def failure(*_):
        raise RuntimeError("private-card-uid-must-never-be-shown")
    monkeypatch.setattr(api,"delete_card_registration",failure)
    response=remove(client)
    assert response.status_code==503
    assert "private-card" not in response.get_data(as_text=True)


def test_users_page_renders_all_fields_and_same_page_warning(monkeypatch):
    import server
    @contextmanager
    def connection():
        yield object()
    monkeypatch.setattr(server,"get_connection",connection)
    monkeypatch.setattr(server.db,"fetchall",lambda *_:[{"id":12,"user_number":1,"card_id":"a"*64,"allow":1,"stock":2,"total":9,"entry":"2026-12-10 12:00"}])
    browser=server.app.test_client()
    login(browser)
    response=browser.get("/admin/users")
    page=response.get_data(as_text=True)
    assert response.status_code==200
    for label in ("カードID","カード番号","残り利用回数","累計利用","登録日","カード登録を削除","元に戻すことはできません"):
        assert label in page
    assert '<dialog' in page and "data-user-delete" in page
    assert '<table class="users-table"' in page
    assert 'class="user-row"' in page
    assert 'role="menu"' in page and 'aria-haspopup="menu"' in page
    assert 'data-menu-detail' in page and 'data-user-menu' in page
    assert "a"*64 in page


def test_existing_detail_delete_uses_same_guarded_service(monkeypatch):
    import server
    @contextmanager
    def connection():
        yield object()
    calls=[]
    monkeypatch.setattr(api,"get_connection",connection)
    monkeypatch.setattr(api,"delete_card_registration",lambda conn,user,admin:calls.append((user,admin)) or {"deleted":True})
    browser=server.app.test_client()
    login(browser)
    response=browser.post("/admin/user_detail/12",data={"action":"delete","csrf_token":"test-csrf"})
    assert response.status_code==303
    assert response.headers["Location"].endswith("/admin/users")
    assert calls==[(12,7)]


def test_existing_detail_delete_cannot_bypass_csrf(monkeypatch):
    import server
    monkeypatch.setattr(api,"delete_card_registration",lambda *_:pytest.fail("CSRF bypass"))
    browser=server.app.test_client()
    login(browser)
    assert browser.post("/admin/user_detail/12",data={"action":"delete"}).status_code==400
