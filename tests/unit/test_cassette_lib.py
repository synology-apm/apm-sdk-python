"""Unit tests for the integration-test cassette recording and replay matching."""
from __future__ import annotations

import inspect
import pathlib
from typing import Any

import pytest
from aiointercept import aiointercept

import tests.cassette_lib as cassette_lib
from synology_apm.sdk import exceptions
from synology_apm.sdk.exceptions import APMError, ResourceNotFoundError
from tests.cassette_lib import _Cassette, install_recording, install_replay
from tests.unit.sdk.conftest import BASE_URL, LOGIN_OK, LOGIN_URL, LOGOUT_OK, make_session

_LOGOUT_PATH = "/api/v1/preference/logout"


def _entry(path: str, data: Any, *, params: Any = None, body: Any = None, headers: Any = None,
           without_headers: bool = False) -> dict[str, Any]:
    entry: dict[str, Any] = {"kind": "api", "method": "POST", "path": path, "params": params, "body": body}
    if not without_headers:
        entry["headers"] = headers
    entry["result"] = {"type": "data", "data": data}
    return entry


def _cassette(*entries: dict[str, Any]) -> _Cassette:
    c = _Cassette()
    c.interactions = list(entries)
    return c


def test_same_path_requests_replay_by_headers_regardless_of_order() -> None:
    c = _cassette(
        _entry("/x", "from-a", body={"isEdit": False}, headers={"route": "a"}),
        _entry("/x", "from-b", body={"isEdit": False}, headers={"route": "b"}),
    )
    assert c.consume_api("POST", "/x", None, {"isEdit": False}, {"route": "b"}) == "from-b"
    assert c.consume_api("POST", "/x", None, {"isEdit": False}, {"route": "a"}) == "from-a"


def test_params_compared_as_recorded_json() -> None:
    c = _cassette(
        _entry("/x", "first", params=[["id", "1"]]),
        _entry("/x", "second", params=[["id", "2"]]),
    )
    assert c.consume_api("POST", "/x", [("id", "2")]) == "second"


def test_identical_requests_replay_in_recorded_order() -> None:
    c = _cassette(_entry("/poll", "restoring"), _entry("/poll", "ready"))
    assert [c.consume_api("POST", "/poll"), c.consume_api("POST", "/poll")] == ["restoring", "ready"]


def test_entry_recorded_without_headers_matches_any_headers() -> None:
    c = _cassette(_entry("/x", "recorded", params={"id": "1"}, without_headers=True))
    assert c.consume_api("POST", "/x", {"id": "1"}, None, {"route": "a"}) == "recorded"


def test_params_mismatch_raises_instead_of_falling_back() -> None:
    c = _cassette(_entry("/x", "recorded", params={"id": "1"}, without_headers=True))
    with pytest.raises(AssertionError, match=r"params: expected \{'id': '1'\}, got \{'id': '2'\}"):
        c.consume_api("POST", "/x", {"id": "2"})


def test_body_mismatch_raises_naming_body() -> None:
    c = _cassette(_entry("/x", "recorded", body={"name": "plan-a"}))
    with pytest.raises(AssertionError) as exc_info:
        c.consume_api("POST", "/x", None, {"name": "plan-b"})
    message = str(exc_info.value)
    assert "body: expected {'name': 'plan-a'}, got {'name': 'plan-b'}" in message
    assert "params" not in message


def test_headers_mismatch_raises_naming_headers() -> None:
    c = _cassette(_entry("/x", "recorded", headers={"route": "a"}))
    with pytest.raises(AssertionError, match=r"headers: expected \{'route': 'a'\}, got \{'route': 'b'\}"):
        c.consume_api("POST", "/x", None, None, {"route": "b"})


def test_mismatch_message_redacts_secrets() -> None:
    c = _cassette(_entry("/x", "recorded", body={"user": "admin", "password": "recorded-secret"}))
    with pytest.raises(AssertionError) as exc_info:
        c.consume_api("POST", "/x", None, {"user": "operator", "password": "actual-secret"})
    message = str(exc_info.value)
    assert "recorded-secret" not in message
    assert "actual-secret" not in message
    assert "'password': '***'" in message


def test_volatile_params_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cassette_lib, "VOLATILE_PARAMS", frozenset({"since"}))
    c = _cassette(_entry("/x", "recorded", params=[["id", "1"], ["since", "t1"]]))
    assert c.consume_api("POST", "/x", [("id", "1"), ("since", "t2")]) == "recorded"


def test_tuple_params_survive_save_and_load(tmp_path: pathlib.Path) -> None:
    recorded = _Cassette()
    recorded.push_api("GET", "/x", [("id", "1"), ("status", "a")], None, {"ok": True}, None)
    path = tmp_path / "cassette.json"
    recorded.save(path)

    replayed = _Cassette.load(path)
    assert replayed.consume_api("GET", "/x", [("id", "1"), ("status", "a")]) == {"ok": True}


_EXCEPTION_CLASSES = [
    cls for _, cls in inspect.getmembers(exceptions, inspect.isclass) if issubclass(cls, APMError)
]
_SAMPLE_VALUES: dict[str, Any] = {"str": "sample", "int": 7, "int | None": 418, "bool": True, "Any": {"code": 5}}


@pytest.mark.parametrize("cls", _EXCEPTION_CLASSES, ids=lambda cls: cls.__name__)
def test_every_sdk_exception_survives_recording_and_replay(cls: type[APMError], tmp_path: pathlib.Path) -> None:
    parameters = inspect.signature(cls).parameters.values()
    exc = cls(**{p.name: _SAMPLE_VALUES[p.annotation] for p in parameters})
    recorded = _Cassette()
    recorded.push_api("GET", "/x", None, None, None, exc)
    path = tmp_path / "cassette.json"
    recorded.save(path)

    with pytest.raises(APMError) as exc_info:
        _Cassette.load(path).consume_api("GET", "/x")
    assert type(exc_info.value) is cls
    assert exc_info.value.args == exc.args
    assert vars(exc_info.value) == vars(exc)


def _error_entry(error_class: str) -> dict[str, Any]:
    entry = _entry("/x", None)
    entry["result"] = {"type": "error", "error_class": error_class, "message": "failed", "error_code": None}
    return entry


@pytest.mark.parametrize("error_class", ["RemovedError", "SandboxSettingsError"])
def test_replaying_an_unknown_exception_class_fails_with_its_name(error_class: str) -> None:
    with pytest.raises(AssertionError, match=error_class):
        _cassette(_error_entry(error_class)).consume_api("POST", "/x")


def test_replaying_an_exception_without_a_required_attribute_fails_with_its_name() -> None:
    with pytest.raises(AssertionError, match=r"ResourceNotFoundError.*resource_type"):
        _cassette(_error_entry("ResourceNotFoundError")).consume_api("POST", "/x")


def test_exhausted_cassette_raises() -> None:
    c = _cassette(_entry("/x", "only"))
    c.consume_api("POST", "/x")
    with pytest.raises(AssertionError, match=r"Cassette exhausted: expected api\(POST /x\)"):
        c.consume_api("POST", "/x")


def test_logout_replays_empty_once_cassette_is_exhausted() -> None:
    c = _cassette()
    assert c.consume_api("GET", _LOGOUT_PATH) == {}


def test_login_must_be_next_entry() -> None:
    c = _cassette(_entry("/x", "first"), {"kind": "login"})
    with pytest.raises(AssertionError, match="expected 'login'"):
        c.consume_login()
    assert c.consume_api("POST", "/x") == "first"
    c.consume_login()


async def test_recorded_session_replays_and_a_request_retried_after_a_401_is_recorded_once() -> None:
    recorded = _Cassette()
    session = make_session()
    install_recording(session, recorded)
    async with aiointercept(mock_external_urls=True) as m:
        m.get(LOGIN_URL, payload=LOGIN_OK, repeat=True)
        m.get(f"{BASE_URL}/x?id=1", status=401)
        m.get(f"{BASE_URL}/x?id=1", payload={"ok": True})
        m.get(f"{BASE_URL}/missing", status=404)
        m.get(f"{BASE_URL}{_LOGOUT_PATH}", payload=LOGOUT_OK)
        await session.connect()
        await session.get("/x", params={"id": "1"})
        with pytest.raises(ResourceNotFoundError):
            await session.get("/missing")
        await session.disconnect()

    assert [(e["kind"], e.get("path")) for e in recorded.interactions] == [
        ("login", None), ("login", None), ("api", "/x"), ("api", "/missing"), ("api", _LOGOUT_PATH),
    ]

    replaying = make_session()
    install_replay(replaying, recorded)
    await replaying.connect()
    assert await replaying.get("/x", params={"id": "1"}) == {"ok": True}
    with pytest.raises(ResourceNotFoundError):
        await replaying.get("/missing")
    await replaying.disconnect()
    # The re-login belongs to the request it was recorded in, so a replay does not ask for it.
    assert recorded.interactions == [{"kind": "login"}]
    assert recorded.unused_requests() == []


def test_unused_requests_lists_the_entries_not_replayed() -> None:
    c = _cassette(_entry("/a", 1), _entry("/b", 2), _entry("/c", 3))
    c.consume_api("POST", "/b")
    assert c.unused_requests() == ["POST /a", "POST /c"]
