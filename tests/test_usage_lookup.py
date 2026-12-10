"""Usage checks use the shared scan-only lease, never dispense authorization."""

import ast
from pathlib import Path
from queue import Queue
from types import SimpleNamespace
from uuid import uuid4

import pytest
import requests

from tests.test_remote_card_registration import client
from app.api import card_registration as api, dispense
from app.services import usage_lookup_service as lookup
from unit.card_registration import handle_registration_response


def test_usage_start_requires_csrf_and_sets_server_owned_purpose(client, monkeypatch):
    calls = []
    monkeypatch.setattr(api, "begin_registration", lambda *args, **kwargs: calls.append(kwargs) or {"status": "waiting"})
    body = {"unit_name": "rpi2", "request_id": "a" * 32, "purpose": "registration"}
    assert client.post("/api/v1/card-lookup", json=body).status_code == 400
    assert not calls
    with client.session_transaction() as session:
        session["csrf_token"] = "csrf"
    result = client.post("/api/v1/card-lookup", json=body, headers={"X-CSRF-Token": "csrf"})
    assert result.status_code == 200 and calls == [{"purpose": "usage"}]
    assert result.headers["Cache-Control"] == "no-store"


def test_usage_status_and_end_are_scoped_to_usage_purpose(client, monkeypatch):
    seen = []
    monkeypatch.setattr(api, "get_registration", lambda *args, **kwargs: seen.append(kwargs) or {})
    monkeypatch.setattr(api, "end_registration", lambda *args, **kwargs: seen.append(kwargs) or {})
    assert client.get("/api/v1/card-lookup/" + "a" * 32).status_code == 200
    with client.session_transaction() as session:
        session["csrf_token"] = "csrf"
    assert client.post("/api/v1/card-lookup/" + "a" * 32, json={"action": "release"}, headers={"X-CSRF-Token": "csrf"}).status_code == 200
    assert seen == [{"purpose": "usage"}, {"release": True, "purpose": "usage"}]


def test_unknown_usage_never_registers_or_reserves(monkeypatch):
    monkeypatch.setattr(lookup.UserRepository, "find_by_card_ref", lambda *_: None)
    monkeypatch.setattr(lookup.UserRepository, "insert", lambda *_args, **_kwargs: pytest.fail("usage registered a user"))
    assert lookup.lookup_usage(object(), "c" * 64) == {"registered": False}


@pytest.mark.parametrize("allow,stock", [(0, 0), (1, 2), (1, 0)])
def test_usage_returns_only_public_fields_and_does_not_mutate_user(monkeypatch, allow, stock):
    user = SimpleNamespace(allow=allow, stock=stock, total=8, entry="2026-12-10 12:00", last_reset_date="9999-12-31", card_uid="SECRET", card_id="c" * 64)
    monkeypatch.setattr(lookup.UserRepository, "find_by_card_ref", lambda *_: user)
    monkeypatch.setattr(lookup.SettingsRepository, "find", lambda *_: None)
    before = dict(vars(user))
    result = lookup.lookup_usage(object(), "c" * 64)
    assert set(result) == {"registered", "allow", "stock", "total", "entry"}
    assert result["stock"] == stock and result["allow"] == bool(allow)
    assert vars(user) == before


def test_stale_allowance_is_presented_without_reset_write(monkeypatch):
    user = SimpleNamespace(allow=1, stock=0, total=5, entry="date", last_reset_date="2000-01-01")
    monkeypatch.setattr(lookup.UserRepository, "find_by_card_ref", lambda *_: user)
    monkeypatch.setattr(lookup.SettingsRepository, "find", lambda *_: SimpleNamespace(limit_period="day", auto_register_stock=2))
    assert lookup.lookup_usage(object(), "c" * 64)["stock"] == 2
    assert user.stock == 0 and user.last_reset_date == "2000-01-01"


@pytest.mark.parametrize("code", ["USAGE_FOUND", "CARD_NOT_REGISTERED", "REGISTRATION_EXPIRED", "REGISTRATION_CANCELLED"])
def test_actual_child_callback_consumes_usage_without_motor(code):
    _run_callback({"scan_only": True, "scan_purpose": "usage", "result_code": code,
                   "authorized": True, "event_id": "must-ignore"})


@pytest.mark.parametrize("authorization", [False, None, "true", 1])
def test_child_rejects_event_id_without_explicit_boolean_authorization(authorization):
    _run_callback({"authorized": authorization, "event_id": "must-not-dispense"})


def test_normal_explicit_authorization_keeps_mock_dispense_working():
    _run_callback({"authorized": True, "event_id": "normal-event"}, expected_motor_calls=1)


def test_disconnected_scan_with_offline_disabled_cannot_reach_motor():
    _run_callback({}, disconnected=True)


def _run_callback(data, expected_motor_calls=0, disconnected=False):
    source = Path(__file__).resolve().parents[1] / "unit/unit_client.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    client = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "run_client")
    callback = next(node for node in client.body if isinstance(node, ast.FunctionDef) and node.name == "handle_card_touch")
    offline_callback = next(node for node in client.body if isinstance(node, ast.FunctionDef) and node.name == "handle_offline_touch")
    calls = []
    def post(path, *_args, **_kwargs):
        if disconnected: raise requests.exceptions.Timeout()
        return SimpleNamespace(status_code=200, json=lambda: {"success": True} if path.endswith("dispense_result") else data)
    scope = {
        "UNIT_NAME": "test-child", "gui_queue": Queue(), "requests": requests, "uuid4": uuid4,
        "post_to_parent": post,
        "dispense_item": lambda: calls.append("motor") or True,
        "offline_store": SimpleNamespace(authorize=lambda *_: SimpleNamespace(allowed=False, reason="OFFLINE_DISABLED")),
        "send_log_to_server": lambda *_: None, "indicate": lambda *_: None,
        "handle_registration_response": handle_registration_response,
        "time": SimpleNamespace(sleep=lambda *_: None), "stop_event": SimpleNamespace(is_set=lambda: False),
    }
    exec(compile(ast.Module(body=[offline_callback, callback], type_ignores=[]), str(source), "exec"), scope)
    assert scope["handle_card_touch"](SimpleNamespace(identifier=bytes.fromhex("0123456789abcdef"))) is True
    assert len(calls) == expected_motor_calls


def test_public_pages_have_one_registration_action_and_usage_needs_no_local_reader():
    from jinja2 import Environment, FileSystemLoader
    root = Path(__file__).resolve().parents[1]
    env = Environment(loader=FileSystemLoader(root / "templates"))
    env.globals.update(csrf_token=lambda: "csrf", url_for=lambda endpoint, **kw: "/" + endpoint)
    # Use a minimal base to isolate the public scan UI contract.
    from jinja2 import ChoiceLoader, DictLoader
    env.loader = ChoiceLoader([DictLoader({"base.html": "{% block content %}{% endblock %}"}), env.loader])
    page = env.get_template("register.html").render(reader_connected=True)
    assert page.count('id="registration-start"') == 1
    assert "登録を開始" not in page and 'type="submit"' not in page
    usage = env.get_template("usage.html").render(reader_connected=False)
    assert 'data-purpose="usage"' in usage and 'id="registration-start"' in usage
    assert 'id="usage-details"' in usage
