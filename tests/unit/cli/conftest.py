"""Shared helpers for CLI unit tests.

Import these in command test files to avoid repeating boilerplate:

    from tests.unit.cli.conftest import BASE_ARGS, invoke_cli

``invoke_cli`` wraps the ``fake_get_client`` + ``patch`` + ``runner.invoke`` pattern
that every CLI test repeats:

    result = invoke_cli(mock_apm, ["machine", "list", "--type", "vm"])
"""
from __future__ import annotations

import functools
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import patch

import pytest
import typer
from typer.testing import CliRunner, Result

# Must be set before importing any synology_apm.cli module so that every Rich
# Console — including the module-level Console in output.py and the temporary
# consoles Typer creates for help-text rendering — is initialized with
# color_system=None and produces no ANSI output.
#
# TERM=dumb is the only flag that suppresses ALL ANSI codes (colors AND
# bold/dim formatting). NO_COLOR=1 alone still allows bold/dim, which causes
# Typer to render option flags like --id as split sequences
# (\x1b[2m-\x1b[0m\x1b[1;2m-id\x1b[0m), breaking simple substring assertions.
# We override unconditionally (not setdefault) so that no environment escapes this guard.
os.environ["TERM"] = "dumb"
# Rich or Typer takes each of these as a terminal, which is 80 columns wide when it is a dumb one.
os.environ.pop("FORCE_COLOR", None)
os.environ.pop("PY_COLORS", None)
os.environ.pop("GITHUB_ACTIONS", None)
os.environ.pop("NO_COLOR", None)  # would take the colours from the consoles that a test gives them

from synology_apm.cli.main import app
from tests.unit.client_double import make_mock_client

runner = CliRunner()

BASE_ARGS: list[str] = ["--host", "https://x", "--username", "u", "--password", "p"]


@functools.cache
def _command() -> Any:
    """The app as a Click command, which takes far longer to build than most commands take to run."""
    return typer.main.get_command(app)


def invoke_cli(
    mock_apm: Any,
    args: list[str],
    **runner_kwargs: Any,
) -> Result:
    """Invoke a CLI command with a mocked APM client.

    Args:
        mock_apm: Double from ``make_mock_client()`` to inject as the APM client
                  (patched in as ``_helpers.get_client``, which every command
                  reaches through ``apm_session``).
        args:     CLI args (without the global connection flags — those are prepended
                  automatically via BASE_ARGS, except for ``config`` commands, which do not
                  connect with them).
        **runner_kwargs: Passed through to ``CliRunner.invoke``. ``APM_PROFILE`` is unset unless
                  ``env`` sets it.

    Returns:
        The ``typer.testing.Result`` from the CLI invocation.
    """
    @asynccontextmanager
    async def fake_get_client(ctx: typer.Context) -> AsyncIterator[Any]:
        yield mock_apm

    with (
        patch("synology_apm.cli._helpers.get_client", fake_get_client),
        patch("typer.testing._get_command", return_value=_command()),
    ):
        base_args = [] if "config" in args else BASE_ARGS
        env = {"APM_PROFILE": None, **runner_kwargs.pop("env", {})}
        return runner.invoke(app, base_args + args, env=env, **runner_kwargs)


def assert_usage_error(result: Result, message: str) -> None:
    """Assert that a command rejected its arguments: usage line and message on stderr, exit code 2."""
    assert result.exit_code == 2, result.output
    assert result.stdout == ""
    assert "Usage:" in result.stderr
    assert message in result.stderr


@pytest.fixture(autouse=True)
def _no_connection_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """The developer's own settings do not choose the profile a test works on, or connect it to a real APM."""
    for name in ("APM_HOST", "APM_USERNAME", "APM_PASSWORD", "APM_PROFILE", "APM_NO_VERIFY_SSL"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def mock_apm() -> Any:
    """A double of the APM client for configuring per-test SDK return values."""
    return make_mock_client()
