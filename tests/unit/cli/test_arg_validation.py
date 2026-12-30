"""Tests for argument validation edge cases not covered by existing command test files."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from tests.unit.cli.conftest import assert_usage_error, invoke_cli
from tests.unit.client_double import make_mock_client

# ── --since / --until ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("value", [
    "notaduration", "1h30m", "2026-13-01", "nand", "infh", "-infm", "999999d", "99999999999d", "1e400h",
])
@pytest.mark.parametrize("option", ["--since", "--until"])
@pytest.mark.parametrize("activity", ["backup", "restore"])
def test_invalid_time_is_a_usage_error(mock_apm: AsyncMock, activity: str, option: str, value: str) -> None:
    """Also a time that is not finite, or before the first year."""
    result = invoke_cli(mock_apm, ["activity", activity, "list", f"{option}={value}"], env={"COLUMNS": "200"})
    assert_usage_error(result, f"Cannot parse time format: {value!r}.")
    assert mock_apm.mock_calls == []


# ── --status ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("command", [
    ["activity", "backup", "list"],
    ["activity", "restore", "list"],
    ["infra", "server", "list"],
    ["machine", "list"],
    ["machine", "version", "list", "CORP-PC-001"],
    ["m365", "exchange", "list"],
    ["m365", "exchange", "version", "list", "alice@contoso.com"],
    ["gws", "mail", "list"],
    ["gws", "mail", "version", "list", "alice@gwsdemo.example.com"],
], ids=" ".join)
def test_invalid_status_exits_2(mock_apm: AsyncMock, command: list[str]) -> None:
    """An invalid --status exits as an invalid --since does, before anything is requested."""
    result = invoke_cli(mock_apm, [*command, "--status", "nope"])
    assert result.exit_code == 2
    assert result.stdout == ""
    assert result.stderr.startswith("✗ Unsupported --status value: nope (available: ")
    assert mock_apm.mock_calls == []


# ── plan protection list ──────────────────────────────────────────────────────

def test_plan_protection_list_invalid_category_exits_2(mock_apm: AsyncMock) -> None:
    result = invoke_cli(mock_apm, ["plan", "protection", "list", "--category", "bad_category"])
    assert result.exit_code == 2
    assert "Unsupported --category value" in result.output


# ── machine version ───────────────────────────────────────────────────────────

def test_machine_version_list_id_without_namespace_exits_2() -> None:
    result = invoke_cli(make_mock_client(), [
        "machine", "version", "list", "--workload-id", "wl-001",
    ])
    assert result.exit_code == 2
    assert "--namespace" in result.output


def test_machine_version_list_name_and_id_conflict_exits_2() -> None:
    """machine version list NAME --workload-id X --namespace Y should exit 2."""
    result = invoke_cli(make_mock_client(), [
        "machine", "version", "list", "vm-web-01",
        "--workload-id", "wl-001", "--namespace", "ns-001",
    ])
    assert result.exit_code == 2
    assert "--workload-id" in result.output or "--namespace" in result.output


@pytest.mark.parametrize(("command", "option", "value"), [
    (["machine", "list"], "--limit", "0"),
    (["machine", "list"], "--limit", "-1"),
    (["machine", "list"], "--offset", "-1"),
    (["machine", "version", "list", "vm-web-01"], "--limit", "0"),
    (["activity", "backup", "list"], "--limit", "0"),
    (["activity", "backup", "list"], "--offset", "-1"),
])
def test_limit_or_offset_out_of_range_exits_2(
    mock_apm: AsyncMock, command: list[str], option: str, value: str,
) -> None:
    """A page of no rows and a negative page or start are usage errors; nothing is requested."""
    result = invoke_cli(mock_apm, [*command, f"{option}={value}"], env={"COLUMNS": "200"})

    assert result.exit_code == 2
    assert f"Invalid value for '{option}'" in result.output
    assert mock_apm.mock_calls == []
