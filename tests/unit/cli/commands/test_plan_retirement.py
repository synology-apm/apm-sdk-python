"""Unit tests for apm plan retirement commands: list/get."""
from __future__ import annotations

import json

from synology_apm.sdk.exceptions import ResourceNotFoundError
from tests.unit.cli.commands._plan_fixtures import make_mock_apm
from tests.unit.cli.conftest import invoke_cli


def _plan_error() -> ResourceNotFoundError:
    return ResourceNotFoundError("not found", resource_type="Plan", resource_id="x")


# ═══════════════════════════════════════════════════════════════════════════
# apm plan retirement list
# ═══════════════════════════════════════════════════════════════════════════


def test_retirement_list_table() -> None:
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "retirement", "list"])

    assert result.exit_code == 0, result.output
    assert "30-Day Retention" in result.output
    mock_apm.retirement_plans.list.assert_called_once()


def test_retirement_list_json() -> None:
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "retirement", "list", "--output", "json"])

    assert result.exit_code == 0, result.output
    data = json.loads(result.output.strip())
    assert isinstance(data, list)
    assert data[0]["name"] == "30-Day Retention"
    assert data[0]["retention"]["days"] == 30
    assert data[0]["retention"]["keep_latest_version"] is False


def test_retirement_list_csv() -> None:
    """plan retirement list --output csv should output flat CSV with retention_days/keep_latest, not nested dict."""
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "retirement", "list", "--output", "csv"])

    assert result.exit_code == 0, result.output
    lines = result.output.strip().splitlines()
    headers = lines[0].split(",")
    assert "plan_id" in headers
    assert "retention_days" in headers
    assert "retention_keep_latest" in headers
    assert "retention_type" not in headers
    assert "retention_versions" not in headers
    assert "retention" not in headers           # nested field must not appear
    assert "retire-plan-001" in result.output


def test_retirement_list_shows_plan_id_in_verbose() -> None:
    """Plan ID is hidden by default and shown only with --verbose."""
    mock_apm = make_mock_apm()

    default_result = invoke_cli(mock_apm, ["plan", "retirement", "list"])
    verbose_result = invoke_cli(mock_apm, ["plan", "retirement", "list", "-v"])

    assert default_result.exit_code == 0, default_result.output
    assert "retire-plan-001" not in default_result.output
    assert verbose_result.exit_code == 0, verbose_result.output
    assert "retire-plan-001" in verbose_result.output


# ═══════════════════════════════════════════════════════════════════════════
# apm plan retirement get
# ═══════════════════════════════════════════════════════════════════════════


def test_retirement_get_search_mode() -> None:
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "retirement", "get", "30-Day Retention"])

    assert result.exit_code == 0, result.output
    assert "30-Day Retention" in result.output
    mock_apm.retirement_plans.get_by_name.assert_called_once_with("30-Day Retention")
    mock_apm.retirement_plans.get.assert_not_called()


def test_retirement_get_table() -> None:
    """get --id <UUID> calls retirement_plans.get (direct mode)."""
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "retirement", "get", "--id", "retire-plan-001"])

    assert result.exit_code == 0, result.output
    assert "30-Day Retention" in result.output
    mock_apm.retirement_plans.get.assert_called_once_with("retire-plan-001")
    mock_apm.retirement_plans.get_by_name.assert_not_called()


def test_retirement_get_json() -> None:
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "retirement", "get", "--id", "retire-plan-001", "--output", "json"])

    assert result.exit_code == 0, result.output
    data = json.loads(result.output.strip())
    assert data["plan_id"] == "retire-plan-001"
    assert data["retention"]["days"] == 30


def test_retirement_get_mutual_exclusion() -> None:
    """NAME and --id are mutually exclusive; should exit 2."""
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "retirement", "get", "Compliance Retention", "--id", "retire-plan-001"])

    assert result.exit_code == 2


# ── YAML output ───────────────────────────────────────────────────────────


def test_retirement_list_yaml_output() -> None:
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "retirement", "list", "--output", "yaml"])

    assert result.exit_code == 0, result.output
    assert "plan_id" in result.output


def test_retirement_get_yaml_output() -> None:
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "retirement", "get", "--id", "cc39711f-0000-0000-0000-000000000000", "--output", "yaml"])

    assert result.exit_code == 0, result.output
    assert "plan_id" in result.output


# ── error paths: SDK raises APMError → exit 1 ────────────────────────────


def test_retirement_list_sdk_error_exits_1() -> None:
    mock_apm = make_mock_apm()
    mock_apm.retirement_plans.list.side_effect = _plan_error()

    result = invoke_cli(mock_apm, ["plan", "retirement", "list"])

    assert result.exit_code == 1


def test_retirement_get_sdk_error_exits_1() -> None:
    mock_apm = make_mock_apm()
    mock_apm.retirement_plans.get_by_name.side_effect = _plan_error()

    result = invoke_cli(mock_apm, ["plan", "retirement", "get", "Non-Existent Plan"])

    assert result.exit_code == 1


# ── Additional output format / edge case tests ────────────────────────────


def test_retirement_list_csv_output() -> None:
    """plan retirement list --output csv should produce CSV with plan_id header."""
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "retirement", "list", "--output", "csv"])

    assert result.exit_code == 0, result.output
    lines = result.output.strip().splitlines()
    assert "plan_id" in lines[0]
