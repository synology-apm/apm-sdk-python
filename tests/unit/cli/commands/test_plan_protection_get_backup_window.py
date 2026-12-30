"""Unit tests for apm plan protection get command's Backup Window section."""
from __future__ import annotations

import dataclasses
import json

from synology_apm.sdk.enums import (
    WeekDay,
)
from synology_apm.sdk.exceptions import ResourceNotFoundError
from synology_apm.sdk.models.protection_plan import (
    MachineBackupWindow,
)
from tests.unit.cli.commands._plan_fixtures import make_mock_apm
from tests.unit.cli.conftest import invoke_cli
from tests.unit.factories import MACHINE_PLAN


def _plan_error() -> ResourceNotFoundError:
    return ResourceNotFoundError("not found", resource_type="Plan", resource_id="x")


# ═══════════════════════════════════════════════════════════════════════════
# apm plan protection get — Backup Window section
# ═══════════════════════════════════════════════════════════════════════════


def test_protection_get_backup_window_disabled_shows_no_restriction() -> None:
    plan = dataclasses.replace(
        MACHINE_PLAN,
        backup_window=MachineBackupWindow(enabled=False),
    )
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "machine-plan-001"])

    assert result.exit_code == 0, result.output
    assert "Backup Window" in result.output
    assert "No restriction" in result.output


def test_protection_get_backup_window_all_hours_shows_unrestricted() -> None:
    plan = dataclasses.replace(
        MACHINE_PLAN,
        backup_window=MachineBackupWindow(
            enabled=True,
            allowed_hours={d: frozenset(range(24)) for d in WeekDay},
        ),
    )
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "machine-plan-001"])

    assert result.exit_code == 0, result.output
    assert "unrestricted" in result.output
    assert "00:00" not in result.output


def test_protection_get_backup_window_hour_ranges() -> None:
    """Contiguous hour set renders as a compact range; non-contiguous renders multiple ranges."""
    plan = dataclasses.replace(
        MACHINE_PLAN,
        backup_window=MachineBackupWindow(
            enabled=True,
            allowed_hours={
                WeekDay.MONDAY: frozenset(range(0, 8)) | frozenset(range(20, 24)),
                WeekDay.TUESDAY: frozenset(range(0, 6)),
            },
        ),
    )
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "machine-plan-001"])

    assert result.exit_code == 0, result.output
    assert "00:00–08:00" in result.output
    assert "20:00–24:00" in result.output
    assert "00:00–06:00" in result.output


def test_protection_get_backup_window_blocked_day() -> None:
    """A day absent from allowed_hours renders as 'blocked'."""
    plan = dataclasses.replace(
        MACHINE_PLAN,
        backup_window=MachineBackupWindow(
            enabled=True,
            allowed_hours={
                d: frozenset(range(24))
                for d in WeekDay if d != WeekDay.WEDNESDAY
            },
        ),
    )
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "machine-plan-001"])

    assert result.exit_code == 0, result.output
    assert "Wed." in result.output
    assert "blocked" in result.output


def test_protection_get_backup_window_not_shown_when_none() -> None:
    plan = dataclasses.replace(MACHINE_PLAN, backup_window=None)
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "machine-plan-001"])

    assert result.exit_code == 0, result.output
    assert "Backup Window" not in result.output


def test_protection_get_backup_window_day_order() -> None:
    """Days are shown Mon–Sun regardless of insertion order in allowed_hours."""
    plan = dataclasses.replace(
        MACHINE_PLAN,
        backup_window=MachineBackupWindow(
            enabled=True,
            allowed_hours={d: frozenset(range(24)) for d in WeekDay},
        ),
    )
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "machine-plan-001"])

    assert result.exit_code == 0, result.output
    mon_pos = result.output.index("Mon.")
    sun_pos = result.output.index("Sun.")
    assert mon_pos < sun_pos


def test_protection_get_json_includes_backup_window() -> None:
    """JSON output includes backup_window with enabled flag and allowed_hours."""
    plan = dataclasses.replace(
        MACHINE_PLAN,
        backup_window=MachineBackupWindow(
            enabled=True,
            allowed_hours={WeekDay.MONDAY: frozenset(range(0, 8))},
        ),
    )
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "machine-plan-001", "--output", "json"])

    assert result.exit_code == 0, result.output
    data = json.loads(result.output.strip())
    assert "backup_window" in data
    bw = data["backup_window"]
    assert bw["enabled"] is True
    assert "monday" in bw["allowed_hours"]
    assert bw["allowed_hours"]["monday"] == list(range(0, 8))


def test_protection_get_json_backup_window_null_when_absent() -> None:
    plan = dataclasses.replace(MACHINE_PLAN, backup_window=None)
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "machine-plan-001", "--output", "json"])

    assert result.exit_code == 0, result.output
    data = json.loads(result.output.strip())
    assert data["backup_window"] is None
