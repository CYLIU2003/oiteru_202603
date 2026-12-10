"""Registration API boundaries and hardware-free motor suppression."""

from contextlib import contextmanager
import ast
from pathlib import Path
from queue import Queue
from types import SimpleNamespace

import pytest
from flask import Flask

from app.api import card_registration as api
from app.api import dispense
from unit.card_registration import handle_registration_response


@contextmanager
def fake_connection():
    yield object()


@pytest.fixture
def client(monkeypatch):
    app = Flask(__name__)
    app.secret_key = "registration-test-session-key"
    app.register_blueprint(api.card_registration_bp)
    app.register_blueprint(dispense.dispense_bp)
    monkeypatch.setattr(api, "get_connection", fake_connection)
    monkeypatch.setattr(dispense, "get_connection", fake_connection)
    return app.test_client()


def test_anonymous_registration_requires_csrf(client, monkeypatch):
    monkeypatch.setattr(api, "begin_registration", lambda *_: pytest.fail("must reject before DB"))
    assert client.post("/api/v1/card-registration", json={}).status_code == 400
    with client.session_transaction() as session:
        session["csrf_token"] = "test-csrf"
    assert client.post("/api/v1/card-registration", json={}, headers={"X-CSRF-Token": "wrong"}).status_code == 400


def test_valid_start_binds_browser_owner_and_validates_input(client, monkeypatch):
    owners = []
    monkeypatch.setattr(api, "begin_registration", lambda c, u, r, o: owners.append(o) or {"status": "waiting"})
    with client.session_transaction() as session:
        session["csrf_token"] = "test-csrf"
    headers = {"X-CSRF-Token": "test-csrf"}
    assert client.post("/api/v1/card-registration", json=[], headers=headers).status_code == 400
    assert client.post("/api/v1/card-registration", json={"unit_name": [], "request_id": "x"}, headers=headers).status_code == 400
    response = client.post("/api/v1/card-registration", json={"unit_name": "rpi2", "request_id": "a" * 32}, headers=headers)
    assert response.status_code == 200
    assert len(owners[0]) == 64
    assert "owner" not in response.get_data(as_text=True)


def test_invalid_device_cannot_intercept_or_register(client, monkeypatch):
    monkeypatch.setattr(dispense, "get_authenticated_unit_local", lambda *_: None)
    monkeypatch.setattr(dispense, "handle_registration_scan", lambda *_: pytest.fail("unauthorized scan"))
    response = client.post("/api/record_usage", json={"card_id": "0123456789abcdef", "unit_name": "rpi2", "unit_password": "bad"})
    assert response.status_code == 401


def test_registration_short_circuits_dispense_authorization(client, monkeypatch):
    monkeypatch.setattr(dispense, "get_authenticated_unit_local", lambda *_: object())
    seen = []
    def scan(conn, unit_name, card_ref, scan_id):
        seen.append(card_ref)
        return {"registration_only": True, "authorized": False, "event_id": None, "success": True}
    monkeypatch.setattr(dispense, "handle_registration_scan", scan)
    monkeypatch.setattr(dispense, "authorize_dispense", lambda *args, **kwargs: pytest.fail("motor authorization must not run"))
    response = client.post("/api/record_usage", json={"card_id": "0123456789abcdef", "unit_name": "rpi2", "unit_password": "test", "registration_scan_id": "1" * 32})
    assert response.status_code == 200
    assert response.json["registration_only"] is True
    assert response.json["event_id"] is None
    assert len(seen[0]) == 64 and seen[0] != "0123456789abcdef"


def test_normal_touch_keeps_existing_authorization(client, monkeypatch):
    monkeypatch.setattr(dispense, "get_authenticated_unit_local", lambda *_: object())
    monkeypatch.setattr(dispense, "handle_registration_scan", lambda *_: None)
    monkeypatch.setattr(dispense, "authorize_dispense", lambda *args, **kwargs: SimpleNamespace(authorized=True, message="ok", event_id="event-1"))
    response = client.post("/api/record_usage", json={"card_id": "0123456789abcdef", "unit_name": "rpi2", "unit_password": "test"})
    assert response.json["authorized"] is True and response.json["event_id"] == "event-1"


@pytest.mark.parametrize("code", ["REGISTERED", "ALREADY_REGISTERED", "REGISTRATION_EXPIRED", "REGISTRATION_CANCELLED", None])
def test_child_consumes_all_registration_responses_without_hardware(code):
    queue, indications, logs = Queue(), [], []
    assert handle_registration_response({"registration_only": True, "result_code": code, "authorized": True, "event_id": "must-ignore"}, queue, indications.append, logs.append)
    assert queue.get()["nfc"]
    assert len(indications) == 1
    assert logs == ["学生証登録専用の読み取りを処理しました"]
    assert not handle_registration_response({"authorized": True}, queue, indications.append, logs.append)


@pytest.mark.parametrize("code", ["REGISTERED", "ALREADY_REGISTERED", "REGISTRATION_CANCELLED", "REGISTRATION_EXPIRED"])
def test_actual_child_callback_never_reaches_motor_for_registration(code):
    # Compile the real callback in isolation so importing the legacy launcher
    # cannot initialize GPIO, spawn threads or install hardware packages.
    source = Path(__file__).resolve().parents[1] / "unit/unit_client.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    run_client = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "run_client")
    callback = next(node for node in run_client.body if isinstance(node, ast.FunctionDef) and node.name == "handle_card_touch")
    import requests
    from uuid import uuid4
    logs = []
    response = SimpleNamespace(status_code=200, json=lambda: {"registration_only": True, "authorized": False, "event_id": None, "result_code": code})
    scope = {
        "UNIT_NAME": "test-child", "gui_queue": Queue(), "requests": requests, "uuid4": uuid4,
        "post_to_parent": lambda *_args, **_kwargs: response,
        "dispense_item": lambda: pytest.fail("registration moved motor"),
        "handle_offline_touch": lambda *_: pytest.fail("registration fell through to offline dispense"),
        "send_log_to_server": logs.append, "indicate": lambda *_: None,
        "handle_registration_response": handle_registration_response,
        "time": SimpleNamespace(sleep=lambda *_: None),
        "stop_event": SimpleNamespace(is_set=lambda: False),
    }
    exec(compile(ast.Module(body=[callback], type_ignores=[]), str(source), "exec"), scope)
    assert scope["handle_card_touch"](SimpleNamespace(identifier=bytes.fromhex("0123456789abcdef"))) is True
    assert "0123456789abcdef" not in str(logs)
