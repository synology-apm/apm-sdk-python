"""Unit tests for apm plan protection get command's Custom Scopes & Schedules (tasks) section."""
from __future__ import annotations

import dataclasses
import json
from datetime import time, timedelta

from synology_apm.sdk.enums import (
    MachineOsType,
    MachineTaskScope,
    MachineWorkloadType,
    RetentionType,
    ScheduleFrequency,
    WorkloadCategory,
)
from synology_apm.sdk.exceptions import ResourceNotFoundError
from synology_apm.sdk.models.protection_plan import (
    EventTriggerConfig,
    MachineTaskConfig,
    MachineTaskSchedule,
    ProtectionPlan,
    ProtectionPlanPolicy,
    ProtectionRetentionPolicy,
    ProtectionSchedule,
)
from tests.unit.cli.commands._plan_fixtures import make_mock_apm
from tests.unit.cli.conftest import invoke_cli
from tests.unit.factories import MACHINE_PLAN


def _plan_error() -> ResourceNotFoundError:
    return ResourceNotFoundError("not found", resource_type="Plan", resource_id="x")


# ═══════════════════════════════════════════════════════════════════════════
# apm plan protection get — Custom Scopes & Schedules section
# ═══════════════════════════════════════════════════════════════════════════


def _make_default_tasks() -> tuple[MachineTaskConfig, ...]:
    return (
        MachineTaskConfig(workload_type=MachineWorkloadType.PC, os_type=MachineOsType.WINDOWS,
                          scope=MachineTaskScope.ENTIRE_MACHINE, use_main_schedule=True),
        MachineTaskConfig(workload_type=MachineWorkloadType.PC, os_type=MachineOsType.MAC,
                          scope=MachineTaskScope.ENTIRE_MACHINE, use_main_schedule=True),
        MachineTaskConfig(workload_type=MachineWorkloadType.PS, os_type=MachineOsType.WINDOWS,
                          scope=MachineTaskScope.ENTIRE_MACHINE, use_main_schedule=True),
        MachineTaskConfig(workload_type=MachineWorkloadType.PS, os_type=MachineOsType.LINUX,
                          scope=MachineTaskScope.ENTIRE_MACHINE, use_main_schedule=True),
        MachineTaskConfig(workload_type=MachineWorkloadType.FS, os_type=MachineOsType.NONE,
                          use_main_schedule=True),
        MachineTaskConfig(workload_type=MachineWorkloadType.VM, os_type=MachineOsType.NONE,
                          use_main_schedule=True),
    )


def test_protection_get_tasks_section_shown_for_machine_plan() -> None:
    """Custom Scopes & Schedules section is shown in the detail view when tasks are present."""
    plan = dataclasses.replace(MACHINE_PLAN, tasks=_make_default_tasks())
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "machine-plan-001"])

    assert result.exit_code == 0, result.output
    assert "Custom Scopes & Schedules" in result.output
    assert "PC" in result.output
    assert "Windows" in result.output
    assert "Mac" in result.output
    assert "Physical Server" in result.output
    assert "Linux" in result.output
    assert "File Server" in result.output
    assert "Virtual Machine" in result.output


def test_protection_get_tasks_use_main_schedule_label() -> None:
    """use_main_schedule=True renders as 'Follow the default schedule'."""
    plan = dataclasses.replace(MACHINE_PLAN, tasks=(
        MachineTaskConfig(workload_type=MachineWorkloadType.VM, os_type=MachineOsType.NONE,
                          use_main_schedule=True),
    ))
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "machine-plan-001"])

    assert result.exit_code == 0, result.output
    assert "Follow the default schedule" in result.output


def test_protection_get_tasks_custom_schedule() -> None:
    """use_main_schedule=False with a time schedule renders the schedule string."""
    plan = dataclasses.replace(MACHINE_PLAN, tasks=(
        MachineTaskConfig(
            workload_type=MachineWorkloadType.PS,
            os_type=MachineOsType.WINDOWS,
            scope=MachineTaskScope.ENTIRE_MACHINE,
            use_main_schedule=False,
            schedule=MachineTaskSchedule(
                time_schedule=ProtectionSchedule(
                    frequency=ScheduleFrequency.DAILY, start_time=time(14, 30)
                ),
                event_trigger=None,
            ),
        ),
    ))
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "machine-plan-001"])

    assert result.exit_code == 0, result.output
    assert "Daily, 14:30" in result.output
    assert "Follow the default schedule" not in result.output


def test_protection_get_tasks_event_trigger_shows_enabled_events() -> None:
    """Event trigger with on_sign_out and on_lock shows only those two events."""
    plan = dataclasses.replace(MACHINE_PLAN, tasks=(
        MachineTaskConfig(
            workload_type=MachineWorkloadType.PC,
            os_type=MachineOsType.WINDOWS,
            scope=MachineTaskScope.ENTIRE_MACHINE,
            use_main_schedule=False,
            schedule=MachineTaskSchedule(
                time_schedule=ProtectionSchedule(
                    frequency=ScheduleFrequency.DAILY, start_time=time(2, 0)
                ),
                event_trigger=EventTriggerConfig(
                    on_sign_out=True, on_lock=True, on_startup=False,
                    min_interval=timedelta(hours=1),
                ),
            ),
        ),
    ))
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "machine-plan-001"])

    assert result.exit_code == 0, result.output
    assert "Sign-out" in result.output
    assert "Screen lock" in result.output
    assert "Startup" not in result.output
    assert "1h" in result.output


def test_protection_get_tasks_event_only_schedule() -> None:
    """time_schedule=None + event_trigger renders Events line directly on Schedule."""
    plan = dataclasses.replace(MACHINE_PLAN, tasks=(
        MachineTaskConfig(
            workload_type=MachineWorkloadType.PC,
            os_type=MachineOsType.MAC,
            scope=MachineTaskScope.ENTIRE_MACHINE,
            use_main_schedule=False,
            schedule=MachineTaskSchedule(
                time_schedule=None,
                event_trigger=EventTriggerConfig(
                    on_sign_out=True, on_lock=False, on_startup=True,
                    min_interval=timedelta(minutes=30),
                ),
            ),
        ),
    ))
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "machine-plan-001"])

    assert result.exit_code == 0, result.output
    assert "Events:" in result.output
    assert "Sign-out" in result.output
    assert "Startup" in result.output
    assert "Screen lock" not in result.output
    assert "30 min." in result.output


def test_protection_get_tasks_include_external_drives() -> None:
    """include_external_drives=True is shown; False is not shown."""
    plan = dataclasses.replace(MACHINE_PLAN, tasks=(
        MachineTaskConfig(
            workload_type=MachineWorkloadType.PC,
            os_type=MachineOsType.WINDOWS,
            scope=MachineTaskScope.ENTIRE_MACHINE,
            include_external_drives=True,
            use_main_schedule=True,
        ),
        MachineTaskConfig(
            workload_type=MachineWorkloadType.PC,
            os_type=MachineOsType.MAC,
            scope=MachineTaskScope.ENTIRE_MACHINE,
            include_external_drives=False,
            use_main_schedule=True,
        ),
    ))
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "machine-plan-001"],
                        env={"COLUMNS": "200"})

    assert result.exit_code == 0, result.output
    assert "Include external drives" in result.output


def test_protection_get_tasks_custom_volume_scope() -> None:
    """Custom Volume scope shows volume list and Include boot partition when set."""
    plan = dataclasses.replace(MACHINE_PLAN, tasks=(
        MachineTaskConfig(
            workload_type=MachineWorkloadType.PS,
            os_type=MachineOsType.WINDOWS,
            scope=MachineTaskScope.CUSTOM_VOLUME,
            custom_volumes=("C:", "D:"),
            include_boot_partition=True,
            use_main_schedule=True,
        ),
    ))
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "machine-plan-001"],
                        env={"COLUMNS": "200"})

    assert result.exit_code == 0, result.output
    assert "Custom Volume" in result.output
    assert "C:" in result.output
    assert "D:" in result.output
    assert "Include boot partition" in result.output


def test_protection_get_tasks_not_shown_when_none() -> None:
    """Custom Scopes & Schedules section is not shown when plan.tasks is None (e.g. list-level data)."""
    plan = dataclasses.replace(MACHINE_PLAN, tasks=None)
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "machine-plan-001"])

    assert result.exit_code == 0, result.output
    assert "Custom Scopes & Schedules" not in result.output


def test_protection_get_json_includes_tasks() -> None:
    """JSON output includes a 'tasks' array when tasks are present."""
    plan = dataclasses.replace(MACHINE_PLAN, tasks=(
        MachineTaskConfig(
            workload_type=MachineWorkloadType.VM,
            os_type=MachineOsType.NONE,
            use_main_schedule=True,
        ),
    ))
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "machine-plan-001", "--output", "json"])

    assert result.exit_code == 0, result.output
    data = json.loads(result.output.strip())
    assert "tasks" in data
    assert isinstance(data["tasks"], list)
    assert len(data["tasks"]) == 1
    task = data["tasks"][0]
    assert task["workload_type"] == "vm"
    assert task["os_type"] == "none"
    assert task["use_main_schedule"] is True
    assert task["schedule"] is None


def test_protection_get_json_tasks_none_when_absent() -> None:
    plan = dataclasses.replace(MACHINE_PLAN, tasks=None)
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "machine-plan-001", "--output", "json"])

    assert result.exit_code == 0, result.output
    data = json.loads(result.output.strip())
    assert data["tasks"] is None


def test_protection_get_json_tasks_with_custom_schedule() -> None:
    """JSON output serializes per-task schedule correctly."""
    plan = dataclasses.replace(MACHINE_PLAN, tasks=(
        MachineTaskConfig(
            workload_type=MachineWorkloadType.PC,
            os_type=MachineOsType.WINDOWS,
            scope=MachineTaskScope.SYSTEM_VOLUME,
            use_main_schedule=False,
            schedule=MachineTaskSchedule(
                time_schedule=ProtectionSchedule(
                    frequency=ScheduleFrequency.DAILY, start_time=time(3, 0)
                ),
                event_trigger=EventTriggerConfig(
                    on_sign_out=True, on_lock=False, on_startup=False,
                    min_interval=timedelta(hours=2),
                ),
            ),
        ),
    ))
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "machine-plan-001", "--output", "json"])

    assert result.exit_code == 0, result.output
    data = json.loads(result.output.strip())
    task = data["tasks"][0]
    assert task["scope"] == "system_volume"
    assert task["use_main_schedule"] is False
    sched = task["schedule"]
    assert sched["time_schedule"]["frequency"] == "daily"
    assert sched["time_schedule"]["start_time"] == "03:00"
    assert sched["event_trigger"]["on_sign_out"] is True
    assert sched["event_trigger"]["on_lock"] is False
    assert sched["event_trigger"]["min_interval_seconds"] == 7200


def test_protection_get_task_event_interval_mixed_hours_and_minutes() -> None:
    """A 90-minute event-trigger interval renders as '1h 30 min.'."""
    from datetime import timedelta

    from synology_apm.sdk.enums import MachineOsType, MachineWorkloadType
    from synology_apm.sdk.models.protection_plan import (
        EventTriggerConfig,
        MachineTaskConfig,
        MachineTaskSchedule,
    )

    plan = ProtectionPlan(
        plan_id="p-interval",
        name="Interval Plan",
        category=WorkloadCategory.MACHINE,
        policy=ProtectionPlanPolicy(
            retention=ProtectionRetentionPolicy(retention_type=RetentionType.KEEP_DAYS, days=30),
            schedule=None,
        ),
        workload_count=0,
        tasks=(
            MachineTaskConfig(
                MachineWorkloadType.PC, MachineOsType.WINDOWS,
                use_main_schedule=False,
                schedule=MachineTaskSchedule(
                    time_schedule=None,
                    event_trigger=EventTriggerConfig(on_sign_out=True, min_interval=timedelta(minutes=90)),
                ),
            ),
        ),
    )
    mock_apm = make_mock_apm()
    mock_apm.plans.get.return_value = plan

    result = invoke_cli(mock_apm, ["plan", "protection", "get", "--id", "p-interval"], env={"COLUMNS": "300"})

    assert result.exit_code == 0, result.output
    assert "1h 30 min." in result.output
