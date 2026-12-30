"""Unit tests for apm plan tiering commands: list/get."""
from __future__ import annotations

import json

from synology_apm.sdk.enums import (
    CopyReason,
    VersionCopyStatus,
)
from synology_apm.sdk.exceptions import ResourceNotFoundError
from synology_apm.sdk.models.tiering_plan import TieringPlan, TieringStatus
from tests.unit.cli.commands._plan_fixtures import make_mock_apm
from tests.unit.cli.conftest import assert_usage_error, invoke_cli
from tests.unit.client_double import make_mock_client
from tests.unit.factories import TIERING_PLAN


def _plan_error() -> ResourceNotFoundError:
    return ResourceNotFoundError("not found", resource_type="Plan", resource_id="x")


# ═══════════════════════════════════════════════════════════════════════════
# apm plan tiering list
# ═══════════════════════════════════════════════════════════════════════════


def test_tiering_list_table() -> None:
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "tiering", "list"])

    assert result.exit_code == 0, result.output
    assert "30-Day Tiering" in result.output
    mock_apm.tiering_plans.list.assert_called_once()


def test_tiering_list_shows_tier_after_and_destination() -> None:
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "tiering", "list"])

    assert "30 days" in result.output
    assert "My S3 Storage" in result.output
    assert "01:30" in result.output


def test_tiering_list_hides_plan_id_by_default() -> None:
    """Plan ID is hidden by default and shown only with --verbose."""
    mock_apm = make_mock_apm()

    default_result = invoke_cli(mock_apm, ["plan", "tiering", "list"])
    verbose_result = invoke_cli(mock_apm, ["plan", "tiering", "list", "-v"])

    assert "tiering-plan-001" not in default_result.output
    assert "tiering-plan-001" in verbose_result.output


def test_tiering_list_json() -> None:
    """tiering list --output json should include all TieringPlan fields."""
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "tiering", "list", "--output", "json"])

    assert result.exit_code == 0, result.output
    data = json.loads(result.output.strip())
    assert isinstance(data, list)
    assert data[0]["name"] == "30-Day Tiering"
    assert data[0]["tiering_after_days"] == 30
    assert data[0]["daily_check_time"] == "01:30"
    assert data[0]["destination"]["name"] == "My S3 Storage"
    assert data[0]["server_count"] == 2


def test_tiering_list_csv() -> None:
    """tiering list --output csv should produce flat CSV with required headers."""
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "tiering", "list", "--output", "csv"])

    assert result.exit_code == 0, result.output
    lines = result.output.strip().splitlines()
    headers = lines[0].split(",")
    assert "plan_id" in headers
    assert "tiering_after_days" in headers
    assert "daily_check_time" in headers
    assert "destination_name" in headers
    assert "destination" not in headers  # nested field must not appear as-is
    assert "tiering-plan-001" in result.output


# ═══════════════════════════════════════════════════════════════════════════
# apm plan tiering get
# ═══════════════════════════════════════════════════════════════════════════


def test_tiering_get_search_mode() -> None:
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "tiering", "get", "30-Day Tiering"])

    assert result.exit_code == 0, result.output
    assert "30-Day Tiering" in result.output
    mock_apm.tiering_plans.get_by_name.assert_called_once_with("30-Day Tiering")
    mock_apm.tiering_plans.get.assert_not_called()


def test_tiering_get_table() -> None:
    """get --id <UUID> calls tiering_plans.get (direct mode)."""
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "tiering", "get", "--id", "tiering-plan-001"])

    assert result.exit_code == 0, result.output
    assert "30-Day Tiering" in result.output
    assert "30 days" in result.output
    assert "My S3 Storage" in result.output
    assert "01:30" in result.output
    assert "Included Servers: 2" in result.output
    mock_apm.tiering_plans.get.assert_called_once_with("tiering-plan-001")
    mock_apm.tiering_plans.get_by_name.assert_not_called()


def test_tiering_get_json() -> None:
    """tiering get --output json should include all TieringPlan fields."""
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "tiering", "get", "--id", "tiering-plan-001", "--output", "json"])

    assert result.exit_code == 0, result.output
    data = json.loads(result.output.strip())
    assert data["plan_id"] == "tiering-plan-001"
    assert data["tiering_after_days"] == 30
    assert data["daily_check_time"] == "01:30"
    assert data["destination"]["name"] == "My S3 Storage"
    assert data["server_count"] == 2


def test_tiering_get_mutual_exclusion() -> None:
    """NAME and --id are mutually exclusive; providing both exits 2."""
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "tiering", "get", "30-Day Tiering", "--id", "tiering-plan-001"])

    assert result.exit_code == 2


def test_tiering_get_no_args_is_usage_error() -> None:
    result = invoke_cli(make_mock_client(), ["plan", "tiering", "get"])

    assert_usage_error(result, "Missing NAME or --id.")


def test_tiering_list_sdk_error_exits_1() -> None:
    mock_apm = make_mock_apm()
    mock_apm.tiering_plans.list.side_effect = _plan_error()

    result = invoke_cli(mock_apm, ["plan", "tiering", "list"])

    assert result.exit_code == 1


def test_tiering_get_sdk_error_exits_1() -> None:
    mock_apm = make_mock_apm()
    mock_apm.tiering_plans.get_by_name.side_effect = _plan_error()

    result = invoke_cli(mock_apm, ["plan", "tiering", "get", "Non-Existent Plan"])

    assert result.exit_code == 1


# ═══════════════════════════════════════════════════════════════════════════
# Tiering Status display
# ═══════════════════════════════════════════════════════════════════════════


def test_tiering_list_shows_tiering_status_in_progress() -> None:
    plan_with_status = TieringPlan(
        **{**TIERING_PLAN.__dict__,
           "tiering_status": TieringStatus(
               status=VersionCopyStatus.IN_PROGRESS, reason=None,
               pending_version_count=4, remaining_bytes=2097152,
           )},
    )
    mock_apm = make_mock_apm()
    mock_apm.tiering_plans.list.return_value = ([plan_with_status], 1)

    result = invoke_cli(mock_apm, ["plan", "tiering", "list"])

    assert result.exit_code == 0, result.output
    assert "Copying" in result.output


def test_tiering_list_shows_dash_when_no_tiering_status() -> None:
    mock_apm = make_mock_apm()
    mock_apm.tiering_plans.list.return_value = ([TIERING_PLAN], 1)

    result = invoke_cli(mock_apm, ["plan", "tiering", "list"])

    assert result.exit_code == 0, result.output
    assert "Tiering Status" in result.output


def test_tiering_get_shows_tiering_status_with_pending_count() -> None:
    plan_with_status = TieringPlan(
        **{**TIERING_PLAN.__dict__,
           "tiering_status": TieringStatus(
               status=VersionCopyStatus.IN_PROGRESS, reason=None,
               pending_version_count=7, remaining_bytes=4194304,
           )},
    )
    mock_apm = make_mock_apm()
    mock_apm.tiering_plans.get_by_name.return_value = plan_with_status

    result = invoke_cli(mock_apm, ["plan", "tiering", "get", "30-Day Tiering"])

    assert result.exit_code == 0, result.output
    assert "Tiering Status" in result.output
    assert "7 versions pending, 4.0 MB remaining" in result.output


def test_tiering_get_shows_tiering_status_retry_with_reason() -> None:
    plan_with_status = TieringPlan(
        **{**TIERING_PLAN.__dict__,
           "tiering_status": TieringStatus(
               status=VersionCopyStatus.RETRY,
               reason=CopyReason.DESTINATION_DISCONNECTED,
           )},
    )
    mock_apm = make_mock_apm()
    mock_apm.tiering_plans.get_by_name.return_value = plan_with_status

    result = invoke_cli(mock_apm, ["plan", "tiering", "get", "30-Day Tiering"])

    assert result.exit_code == 0, result.output
    assert "Tiering Status" in result.output
    assert "disconnected" in result.output.lower()


def test_tiering_get_no_status_block_when_not_enabled() -> None:
    plan_with_status = TieringPlan(
        **{**TIERING_PLAN.__dict__,
           "tiering_status": TieringStatus(
               status=VersionCopyStatus.NOT_ENABLED, reason=None,
           )},
    )
    mock_apm = make_mock_apm()
    mock_apm.tiering_plans.get_by_name.return_value = plan_with_status

    result = invoke_cli(mock_apm, ["plan", "tiering", "get", "30-Day Tiering"])

    assert result.exit_code == 0, result.output
    assert "Tiering Status" not in result.output


def test_tiering_get_json_includes_tiering_status() -> None:
    """tiering get --output json should include tiering_status sub-dict."""
    plan_with_status = TieringPlan(
        **{**TIERING_PLAN.__dict__,
           "tiering_status": TieringStatus(
               status=VersionCopyStatus.COMPLETED, reason=None,
           )},
    )
    mock_apm = make_mock_apm()
    mock_apm.tiering_plans.get.return_value = plan_with_status

    result = invoke_cli(
        mock_apm, ["plan", "tiering", "get", "--id", "tiering-plan-001", "--output", "json"]
    )

    assert result.exit_code == 0, result.output
    data = json.loads(result.output.strip())
    assert data["tiering_status"] is not None
    assert data["tiering_status"]["status"] == "completed"
    assert data["tiering_status"]["reason"] is None


def test_tiering_get_json_tiering_status_none_when_absent() -> None:
    mock_apm = make_mock_apm()
    mock_apm.tiering_plans.get.return_value = TIERING_PLAN

    result = invoke_cli(
        mock_apm, ["plan", "tiering", "get", "--id", "tiering-plan-001", "--output", "json"]
    )

    assert result.exit_code == 0, result.output
    data = json.loads(result.output.strip())
    assert data["tiering_status"] is None
