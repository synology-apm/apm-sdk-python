"""Unit tests for apm plan protection list command."""
from __future__ import annotations

import dataclasses
import json

import pytest

from synology_apm.sdk.enums import (
    RetentionType,
    WorkloadCategory,
)
from synology_apm.sdk.exceptions import ResourceNotFoundError
from synology_apm.sdk.models.protection_plan import (
    GFSRetention,
    PlanBackupCopyStatus,
    ProtectionPlan,
    ProtectionPlanPolicy,
    ProtectionRetentionPolicy,
)
from tests.unit.cli.commands._plan_fixtures import make_mock_apm
from tests.unit.cli.conftest import invoke_cli
from tests.unit.factories import M365_PLAN, MACHINE_PLAN, MACHINE_PLAN_NO_SCHEDULE


def _plan_error() -> ResourceNotFoundError:
    return ResourceNotFoundError("not found", resource_type="Plan", resource_id="x")


# ═══════════════════════════════════════════════════════════════════════════
# apm plan protection list
# ═══════════════════════════════════════════════════════════════════════════


def test_protection_list_all_shows_both_categories() -> None:
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "protection", "list"])

    assert result.exit_code == 0, result.output
    assert "Daily Backup" in result.output
    assert "Daily Backup (M365)" in result.output
    mock_apm.plans.list.assert_called_once_with(category=None, keyword=None, limit=25, offset=0)


@pytest.mark.parametrize(("cli_category", "sdk_category"), [
    ("machine", WorkloadCategory.MACHINE),
    ("m365", WorkloadCategory.M365),
    ("gws", WorkloadCategory.GWS),
])
def test_protection_list_category_filter(
    cli_category: str, sdk_category: WorkloadCategory
) -> None:
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "protection", "list", "--category", cli_category])

    assert result.exit_code == 0, result.output
    mock_apm.plans.list.assert_called_once_with(
        category=sdk_category, keyword=None, limit=25, offset=0
    )


def test_protection_list_invalid_category() -> None:
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "protection", "list", "--category", "unknown"])

    assert result.exit_code == 2


def test_protection_list_json() -> None:
    mock_apm = make_mock_apm()
    mock_apm.plans.list.return_value = ([MACHINE_PLAN], 5)

    result = invoke_cli(mock_apm, ["plan", "protection", "list", "--category", "machine", "--output", "json"])

    assert result.exit_code == 0, result.output
    data = json.loads(result.output.strip())
    assert isinstance(data, list)
    assert data[0]["name"] == "Daily Backup"


def test_protection_list_csv() -> None:
    """plan protection list --output csv should output flat CSV with retention_type, not nested policy dict."""
    mock_apm = make_mock_apm()
    mock_apm.plans.list.return_value = ([MACHINE_PLAN], 5)

    result = invoke_cli(mock_apm, ["plan", "protection", "list", "--category", "machine", "--output", "csv"])

    assert result.exit_code == 0, result.output
    lines = result.output.strip().splitlines()
    headers = lines[0].split(",")
    assert "plan_id" in headers
    assert "retention_type" in headers          # flattened field
    assert "retention_versions" in headers
    assert "policy" not in headers              # nested field name must not appear
    assert "machine-plan-001" in result.output


def test_protection_list_shows_plan_id_in_verbose() -> None:
    """Plan ID is shown only in verbose mode (-v)."""
    mock_apm = make_mock_apm()
    mock_apm.plans.list.return_value = ([MACHINE_PLAN], 5)

    default_result = invoke_cli(mock_apm, ["plan", "protection", "list", "--category", "machine"])
    verbose_result = invoke_cli(mock_apm, ["plan", "protection", "list", "--category", "machine", "-v"])

    assert default_result.exit_code == 0, default_result.output
    assert "machine-plan-001" not in default_result.output
    assert verbose_result.exit_code == 0, verbose_result.output
    assert "machine-plan-001" in verbose_result.output


def test_protection_list_retention_by_days() -> None:
    mock_apm = make_mock_apm()
    mock_apm.plans.list.return_value = ([MACHINE_PLAN_NO_SCHEDULE], 5)

    result = invoke_cli(mock_apm, ["plan", "protection", "list", "--category", "machine"])

    assert result.exit_code == 0, result.output
    assert "30 days" in result.output


def test_protection_list_retention_keep_all() -> None:
    plan = ProtectionPlan(
        plan_id="p-keep-all",
        name="Keep All Plan",
        category=WorkloadCategory.MACHINE,
        policy=ProtectionPlanPolicy(
            retention=ProtectionRetentionPolicy(retention_type=RetentionType.KEEP_ALL),
            schedule=None,
        ),
        workload_count=0,
    )
    mock_apm = make_mock_apm()
    mock_apm.plans.list.return_value = ([plan], 1)

    result = invoke_cli(mock_apm, ["plan", "protection", "list", "--category", "machine"])

    assert result.exit_code == 0, result.output
    assert "Keep all" in result.output


def test_protection_list_retention_keep_advanced() -> None:
    """KEEP_ADVANCED retention should display 'GFS' with slot summary in the table."""
    plan = ProtectionPlan(
        plan_id="p-gfs",
        name="GFS Plan",
        category=WorkloadCategory.MACHINE,
        policy=ProtectionPlanPolicy(
            retention=ProtectionRetentionPolicy(
                retention_type=RetentionType.KEEP_ADVANCED,
                gfs=GFSRetention(
                    daily_versions=7,
                    weekly_versions=4,
                    monthly_versions=12,
                    yearly_versions=1,
                ),
            ),
            schedule=None,
        ),
        workload_count=0,
    )
    mock_apm = make_mock_apm()
    mock_apm.plans.list.return_value = ([plan], 1)

    result = invoke_cli(mock_apm, ["plan", "protection", "list", "--category", "machine"])

    assert result.exit_code == 0, result.output
    assert "Advanced rules" in result.output


# ── YAML output ───────────────────────────────────────────────────────────


def test_protection_list_yaml_output() -> None:
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "protection", "list", "--output", "yaml"])

    assert result.exit_code == 0, result.output
    assert "plan_id" in result.output


# ── error paths: SDK raises APMError → exit 1 ────────────────────────────


def test_protection_list_sdk_error_exits_1() -> None:
    mock_apm = make_mock_apm()
    mock_apm.plans.list.side_effect = _plan_error()

    result = invoke_cli(mock_apm, ["plan", "protection", "list"])

    assert result.exit_code == 1


# ── Additional output format / edge case tests ────────────────────────────


def test_protection_list_csv_output() -> None:
    """plan protection list --output csv should produce CSV with plan_id header."""
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "protection", "list", "--output", "csv"])

    assert result.exit_code == 0, result.output
    lines = result.output.strip().splitlines()
    assert "plan_id" in lines[0]
    assert "machine-plan-001" in result.output


# ── --page-all ───────────────────────────────────────────────────────────────


def test_protection_list_page_all_combines_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    """plan protection list --page-all --limit 1 should fetch every page and render one combined table."""
    monkeypatch.setattr("synology_apm.cli.output._PAGE_FETCH_DELAY_SECONDS", 0)
    second_plan = dataclasses.replace(M365_PLAN, plan_id="machine-plan-002", name="Weekly Backup")
    mock_apm = make_mock_apm()
    mock_apm.plans.list.side_effect = [
        ([MACHINE_PLAN], 2),
        ([second_plan], 2),
    ]

    result = invoke_cli(mock_apm, [
        "plan", "protection", "list", "--limit", "1", "--page-all",
    ], env={"COLUMNS": "300"})

    assert result.exit_code == 0, result.output
    assert "Daily Backup" in result.output
    assert "Weekly Backup" in result.output
    assert "Showing 2 of 2" in result.output
    assert mock_apm.plans.list.call_args_list[0].kwargs["offset"] == 0
    assert mock_apm.plans.list.call_args_list[1].kwargs["offset"] == 1


def test_protection_list_shows_copy_status_column() -> None:
    """plan protection list table should include 'Copy Status' column when plan has backup_copy_status."""
    from synology_apm.sdk.enums import VersionCopyStatus

    plan_with_bcs = dataclasses.replace(
        MACHINE_PLAN,
        backup_copy_status=PlanBackupCopyStatus(status=VersionCopyStatus.COMPLETED, reason=None),
    )
    mock_apm = make_mock_apm()
    mock_apm.plans.list.return_value = ([plan_with_bcs], 1)

    result = invoke_cli(mock_apm, ["plan", "protection", "list", "--category", "machine"], env={"COLUMNS": "300"})

    assert result.exit_code == 0, result.output
    assert "Copy Status" in result.output
