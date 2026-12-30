"""Tests for the smoke tools' .env loading: tests/smoke/_env.py and the loaders that use it."""
from __future__ import annotations

import pytest

from tests.smoke._env import env_no_verify_ssl
from tests.smoke.cli import _cli_runner
from tests.smoke.sdk import _client_env

_TRUE_VALUES = ["true", "1", "yes", "on", "TRUE", "Yes", " on "]
_FALSE_VALUES = ["false", "0", "no", "off", "", "FALSE", "Off", " no ", "  "]


@pytest.fixture(autouse=True)
def _connection_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Provide a complete connection environment without reading the developer's real .env."""
    monkeypatch.setattr(_client_env, "load_dotenv", lambda: None)
    monkeypatch.setattr(_cli_runner, "load_dotenv", lambda: None)
    monkeypatch.setenv("APM_HOST", "apm.corp.com")
    monkeypatch.setenv("APM_USERNAME", "admin")
    monkeypatch.setenv("APM_PASSWORD", "secret")
    monkeypatch.delenv("APM_NO_VERIFY_SSL", raising=False)


@pytest.mark.parametrize(
    ("value", "expected"),
    [(v, True) for v in _TRUE_VALUES] + [(v, False) for v in _FALSE_VALUES],
)
def test_env_no_verify_ssl_parses_value(monkeypatch: pytest.MonkeyPatch, value: str, expected: bool) -> None:
    monkeypatch.setenv("APM_NO_VERIFY_SSL", value)
    assert env_no_verify_ssl() is expected


def test_env_no_verify_ssl_defaults_to_false_when_unset() -> None:
    assert env_no_verify_ssl() is False


def test_env_no_verify_ssl_rejects_unknown_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APM_NO_VERIFY_SSL", "flase")
    with pytest.raises(RuntimeError, match=r"APM_NO_VERIFY_SSL.*'flase'"):
        env_no_verify_ssl()


@pytest.mark.parametrize(("value", "no_verify"), [("on", True), ("true", True), ("false", False), (None, False)])
def test_loaders_agree_on_ssl_verification(
    monkeypatch: pytest.MonkeyPatch, value: str | None, no_verify: bool
) -> None:
    """Both tools reach the same decision; the CLI subprocess always receives it explicitly, in
    a spelling the CLI accepts, so neither the raw value nor a stored profile can change it."""
    if value is not None:
        monkeypatch.setenv("APM_NO_VERIFY_SSL", value)

    assert _client_env.load_sdk_env().verify_ssl is not no_verify
    assert _cli_runner.load_cli_env().cred_env["APM_NO_VERIFY_SSL"] == ("true" if no_verify else "false")
