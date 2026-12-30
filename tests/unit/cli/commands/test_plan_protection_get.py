"""Unit tests for apm plan protection get command (table/JSON/YAML output, copy policy, copy status)."""
from __future__ import annotations

import json

from synology_apm.sdk.enums import (
    RetentionType,
    ScheduleFrequency,
    WorkloadCategory,
)
from synology_apm.sdk.exceptions import ResourceNotFoundError
from synology_apm.sdk.models.location import LocationInfo
from synology_apm.sdk.models.protection_plan import (
    BackupCopyPolicy,
    GFSRetention,
    PlanBackupCopyStatus,
    ProtectionPlan,
    ProtectionPlanPolicy,
    ProtectionRetentionPolicy,
    ProtectionSchedule,
)
from tests.unit.cli.commands._plan_fixtures import make_mock_apm
from tests.unit.cli.conftest import assert_usage_error, invoke_cli
from tests.unit.client_double import make_mock_client
from tests.unit.factories import MACHINE_PLAN_NO_SCHEDULE


def _plan_error() -> ResourceNotFoundError:
    return ResourceNotFoundError("not found", resource_type="Plan", resource_id="x")


# ═══════════════════════════════════════════════════════════════════════════
# apm plan protection get
# ═══════════════════════════════════════════════════════════════════════════


def test_protection_get_advanced_rules() -> None:
    """KEEP_ADVANCED retention in get detail view should display individual rules."""
    plan = ProtectionPlan(
        plan_id="p-gfs-get",
        name="GFS Plan",
        category=WorkloadCategory.MACHINE,
        policy=ProtectionPlanPolicy(
            retention=ProtectionRetentionPolicy(
                retention_type=RetentionType.KEEP_ADVANCED,
                days=30,
                versions=5,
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
    mock_apm.plans.get.return_value = plan

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "p-gfs-get"])

    assert result.exit_code == 0, result.output
    # Full rule-string contracts live in test_display.py::test_fmt_advanced_rules_lines.
    assert "Keep all versions for 30 days" in result.output
    assert "Number of latest versions to keep: 5" in result.output


def test_protection_get_retention_none() -> None:
    """NONE retention type should display '-' in the get detail view."""
    plan = ProtectionPlan(
        plan_id="p-none",
        name="No Retention Plan",
        category=WorkloadCategory.MACHINE,
        policy=ProtectionPlanPolicy(
            retention=ProtectionRetentionPolicy(retention_type=RetentionType.NONE),
            schedule=None,
        ),
        workload_count=0,
    )
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "p-none"])

    assert result.exit_code == 0, result.output
    assert "Default Schedule: -" in result.output
    assert "days" not in result.output
    assert "versions" not in result.output
    assert "Keep all" not in result.output


def test_protection_get_search_mode() -> None:
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "Daily Backup"])

    assert result.exit_code == 0, result.output
    assert "Daily Backup" in result.output
    mock_apm.plans.get_by_name.assert_called_once_with("Daily Backup")
    mock_apm.plans.get.assert_not_called()


def test_protection_get_table() -> None:
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "machine-plan-001"])

    assert result.exit_code == 0, result.output
    assert "Daily Backup" in result.output
    assert "Backup Policy" in result.output
    assert "Backup Copy Policy" in result.output
    assert "No Backup Copy enabled." in result.output
    mock_apm.plans.get.assert_called_once_with("machine-plan-001")
    mock_apm.plans.get_by_name.assert_not_called()


def test_protection_get_mutual_exclusion() -> None:
    """NAME and --id are mutually exclusive; should exit 2."""
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "Daily Backup", "--id", "plan-001"])

    assert result.exit_code == 2


def test_protection_get_json() -> None:
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "machine-plan-001", "--output", "json"])

    assert result.exit_code == 0, result.output
    data = json.loads(result.output.strip())
    assert data["plan_id"] == "machine-plan-001"
    assert "policy" in data
    assert "schedule" in data["policy"]
    assert data["policy"]["schedule"]["start_time"] == "02:00"


def test_protection_get_no_schedule() -> None:
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = MACHINE_PLAN_NO_SCHEDULE

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "machine-plan-002"])

    assert result.exit_code == 0, result.output
    assert "Weekly Backup" in result.output
    assert "No Backup Copy enabled." in result.output


def test_protection_get_shows_copy_policy_section() -> None:
    """When backup_copy_policy is present, the Backup Copy Policy section should be displayed (including Schedule / Retention / Destination)."""
    plan_with_copy = ProtectionPlan(
        plan_id="copy-plan-001",
        name="Copy Plan",
        category=WorkloadCategory.MACHINE,
        policy=ProtectionPlanPolicy(
            retention=ProtectionRetentionPolicy(retention_type=RetentionType.KEEP_DAYS, days=30),
            schedule=ProtectionSchedule(frequency=ScheduleFrequency.DAILY, start_time=None),
        ),
        workload_count=1,
        backup_copy_policy=BackupCopyPolicy(
            destination=LocationInfo(
                is_remote_storage=False,
                identifier="ns-001",
                name="My NAS",
                endpoint="192.0.2.1",
                vault=None,
            ),
            retention=ProtectionRetentionPolicy(retention_type=RetentionType.KEEP_DAYS, days=1),
            schedule=ProtectionSchedule(frequency=ScheduleFrequency.AFTER_BACKUP, start_time=None),
        ),
    )
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan_with_copy

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "copy-plan-001"])

    assert result.exit_code == 0, result.output
    assert "Backup Policy" in result.output
    assert "Backup Copy Policy" in result.output
    assert "After Backup" in result.output
    assert "1 day" in result.output
    assert "My NAS" in result.output
    assert "No Backup Copy enabled." not in result.output


# ── YAML output ───────────────────────────────────────────────────────────


def test_protection_get_yaml_output() -> None:
    mock_apm = make_mock_apm()

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "plan-001", "--output", "yaml"])

    assert result.exit_code == 0, result.output
    assert "plan_id" in result.output


# ── error paths: SDK raises APMError → exit 1 ────────────────────────────


def test_protection_get_sdk_error_exits_1() -> None:
    mock_apm = make_mock_apm()
    mock_apm.plans.get.side_effect = _plan_error()

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "plan-001"])

    assert result.exit_code == 1


# ── Additional output format / edge case tests ────────────────────────────


def test_protection_get_no_args_is_usage_error() -> None:
    result = invoke_cli(make_mock_client(), ["plan", "protection", "get"])

    assert_usage_error(result, "Missing NAME or --id.")


# ── Copy status section ────────────────────────────────────────────────────


def test_protection_get_shows_copy_status_section() -> None:
    """plan protection get should display Copy Status in the Successful/Unsuccessful section, before Backup Policy."""
    from synology_apm.sdk.enums import CopyReason, VersionCopyStatus

    plan_with_copy = ProtectionPlan(
        plan_id="copy-plan-bcs",
        name="Copy Plan With Status",
        category=WorkloadCategory.MACHINE,
        policy=ProtectionPlanPolicy(
            retention=ProtectionRetentionPolicy(retention_type=RetentionType.KEEP_DAYS, days=30),
            schedule=None,
        ),
        workload_count=1,
        backup_copy_policy=BackupCopyPolicy(
            destination=LocationInfo(
                is_remote_storage=False, identifier="ns-copy-001",
                name="apm-server-02", endpoint="192.0.2.2", vault=None,
            ),
            retention=ProtectionRetentionPolicy(retention_type=RetentionType.KEEP_DAYS, days=1),
            schedule=ProtectionSchedule(frequency=ScheduleFrequency.AFTER_BACKUP, start_time=None),
        ),
        backup_copy_status=PlanBackupCopyStatus(
            status=VersionCopyStatus.RETRY,
            reason=CopyReason.AUTH_FAILED,
        ),
    )
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan_with_copy

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "copy-plan-bcs"])

    assert result.exit_code == 0, result.output
    assert "Copy Status" in result.output
    assert "Waiting for retry" in result.output  # RETRY display string
    assert "Authentication error" in result.output  # AUTH_FAILED reason


def test_protection_get_copy_status_waiting_shows_pending_count() -> None:
    from synology_apm.sdk.enums import VersionCopyStatus

    plan_waiting = ProtectionPlan(
        plan_id="copy-plan-wait",
        name="Waiting Copy Plan",
        category=WorkloadCategory.MACHINE,
        policy=ProtectionPlanPolicy(
            retention=ProtectionRetentionPolicy(retention_type=RetentionType.KEEP_DAYS, days=30),
            schedule=None,
        ),
        workload_count=1,
        backup_copy_policy=BackupCopyPolicy(
            destination=LocationInfo(
                is_remote_storage=False, identifier="ns-copy-001",
                name="apm-server-02", endpoint="192.0.2.2", vault=None,
            ),
            retention=ProtectionRetentionPolicy(retention_type=RetentionType.KEEP_DAYS, days=7),
            schedule=ProtectionSchedule(frequency=ScheduleFrequency.AFTER_BACKUP, start_time=None),
        ),
        backup_copy_status=PlanBackupCopyStatus(
            status=VersionCopyStatus.WAITING,
            reason=None,
            pending_version_count=5,
            remaining_bytes=None,
        ),
    )
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan_waiting

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "copy-plan-wait"])

    assert result.exit_code == 0, result.output
    assert "Waiting" in result.output
    assert "5 versions pending" in result.output


def test_protection_get_shows_copy_status_when_backup_copy_policy_is_none() -> None:
    from synology_apm.sdk.enums import CopyReason, VersionCopyStatus

    plan_no_copy = ProtectionPlan(
        plan_id="plan-no-copy-policy",
        name="Daily Backup",
        category=WorkloadCategory.MACHINE,
        policy=ProtectionPlanPolicy(
            retention=ProtectionRetentionPolicy(retention_type=RetentionType.KEEP_DAYS, days=30),
            schedule=None,
        ),
        workload_count=1,
        backup_copy_status=PlanBackupCopyStatus(
            status=VersionCopyStatus.FAILED,
            reason=CopyReason.INFRASTRUCTURE_ERROR,
        ),
    )
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan_no_copy

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "plan-no-copy-policy"])

    assert result.exit_code == 0, result.output
    assert "No Backup Copy enabled." in result.output
    assert "Copy Status" in result.output
    assert "Unable to perform" in result.output  # FAILED display string
    assert "Issue detected" in result.output      # INFRASTRUCTURE_ERROR reason
    assert "Destination:" not in result.output    # no copy destination line


def test_protection_get_in_progress_shows_pending_count() -> None:
    """plan protection get with IN_PROGRESS copy status should display pending count and remaining bytes."""
    from synology_apm.sdk.enums import VersionCopyStatus

    plan_in_progress = ProtectionPlan(
        plan_id="copy-plan-ip",
        name="In Progress Copy Plan",
        category=WorkloadCategory.MACHINE,
        policy=ProtectionPlanPolicy(
            retention=ProtectionRetentionPolicy(retention_type=RetentionType.KEEP_DAYS, days=30),
            schedule=None,
        ),
        workload_count=1,
        backup_copy_policy=BackupCopyPolicy(
            destination=LocationInfo(
                is_remote_storage=False, identifier="ns-copy-001",
                name="apm-server-02", endpoint="192.0.2.2", vault=None,
            ),
            retention=ProtectionRetentionPolicy(retention_type=RetentionType.KEEP_DAYS, days=7),
            schedule=ProtectionSchedule(frequency=ScheduleFrequency.AFTER_BACKUP, start_time=None),
        ),
        backup_copy_status=PlanBackupCopyStatus(
            status=VersionCopyStatus.IN_PROGRESS,
            reason=None,
            pending_version_count=7,
            remaining_bytes=2097152,
        ),
    )
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan_in_progress

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "copy-plan-ip"])

    assert result.exit_code == 0, result.output
    assert "Copying" in result.output          # IN_PROGRESS display string
    assert "7 versions pending, 2.0 MB remaining" in result.output


def test_protection_get_in_progress_omits_remaining_when_none() -> None:
    from synology_apm.sdk.enums import VersionCopyStatus

    plan_in_progress_no_bytes = ProtectionPlan(
        plan_id="copy-plan-ip2",
        name="In Progress No Bytes",
        category=WorkloadCategory.MACHINE,
        policy=ProtectionPlanPolicy(
            retention=ProtectionRetentionPolicy(retention_type=RetentionType.KEEP_DAYS, days=30),
            schedule=None,
        ),
        workload_count=1,
        backup_copy_policy=BackupCopyPolicy(
            destination=LocationInfo(
                is_remote_storage=False, identifier="ns-copy-001",
                name="apm-server-02", endpoint="192.0.2.2", vault=None,
            ),
            retention=ProtectionRetentionPolicy(retention_type=RetentionType.KEEP_DAYS, days=7),
            schedule=ProtectionSchedule(frequency=ScheduleFrequency.AFTER_BACKUP, start_time=None),
        ),
        backup_copy_status=PlanBackupCopyStatus(
            status=VersionCopyStatus.IN_PROGRESS,
            reason=None,
            pending_version_count=3,
            remaining_bytes=None,
        ),
    )
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan_in_progress_no_bytes

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "copy-plan-ip2"])

    assert result.exit_code == 0, result.output
    assert "3 versions pending" in result.output
    assert "remaining" not in result.output    # no bytes suffix when remaining_bytes is None


def test_protection_get_shows_copy_reason_when_present() -> None:
    """plan protection get should display the copy reason detail string when reason is non-None."""
    from synology_apm.sdk.enums import CopyReason, VersionCopyStatus

    plan_with_reason = ProtectionPlan(
        plan_id="plan-reason-001",
        name="Plan With Reason",
        category=WorkloadCategory.MACHINE,
        policy=ProtectionPlanPolicy(
            retention=ProtectionRetentionPolicy(retention_type=RetentionType.KEEP_DAYS, days=30),
            schedule=None,
        ),
        workload_count=1,
        backup_copy_policy=BackupCopyPolicy(
            destination=LocationInfo(
                is_remote_storage=False,
                identifier="ns-copy-002",
                name="apm-server-02",
                endpoint="192.0.2.2",
                vault=None,
            ),
            retention=ProtectionRetentionPolicy(retention_type=RetentionType.KEEP_DAYS, days=7),
            schedule=ProtectionSchedule(frequency=ScheduleFrequency.AFTER_BACKUP, start_time=None),
        ),
        backup_copy_status=PlanBackupCopyStatus(
            status=VersionCopyStatus.FAILED,
            reason=CopyReason.STORAGE_FULL,
        ),
    )
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan_with_reason

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "plan-reason-001"])

    assert result.exit_code == 0, result.output
    assert "Copy Status" in result.output
    assert "Unable to perform" in result.output  # FAILED display string
    assert "Storage is full" in result.output    # STORAGE_FULL reason from fmt_copy_reason


def test_protection_get_skipped_copy_status_shows_skipped_count() -> None:
    from synology_apm.sdk.enums import VersionCopyStatus

    plan_skipped = ProtectionPlan(
        plan_id="copy-plan-skip",
        name="Skipped Copy Plan",
        category=WorkloadCategory.MACHINE,
        policy=ProtectionPlanPolicy(
            retention=ProtectionRetentionPolicy(retention_type=RetentionType.KEEP_DAYS, days=30),
            schedule=None,
        ),
        workload_count=1,
        backup_copy_status=PlanBackupCopyStatus(
            status=VersionCopyStatus.SKIPPED,
            reason=None,
            pending_version_count=0,
            remaining_bytes=None,
            skipped_workload_count=4,
        ),
    )
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan_skipped

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "copy-plan-skip"])

    assert result.exit_code == 0, result.output
    assert "4 workloads skipped." in result.output
