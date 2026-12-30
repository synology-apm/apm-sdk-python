"""Tests for tools/plans/protection.py, plus the list/get/delete contract that protection, retirement
and tiering plans share."""
from __future__ import annotations

import dataclasses
from collections.abc import Callable
from datetime import time
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, call

import pytest
from fastmcp import FastMCP

from synology_apm.sdk import (
    BackupCopyConfig,
    DbActionOnError,
    GFSRetention,
    MachineBackupWindow,
    MachineDbConfig,
    MachinePcConfig,
    MachinePlanCreateRequest,
    MachinePsConfig,
    MachineVmConfig,
    PlanBackupCopyStatus,
    ProtectionPlan,
    ProtectionPlanPolicy,
    ProtectionRetentionPolicy,
    ProtectionSchedule,
    RetentionType,
    ScheduleFrequency,
    VersionCopyStatus,
    WeekDay,
    WorkloadCategory,
)
from tests.unit.factories import (
    make_backup_copy_policy,
    make_backup_server,
    make_machine_plan,
    make_remote_storage,
    make_retirement_plan,
    make_saas_plan,
)
from tests.unit.mcp.conftest import (
    assert_destructive_preview_then_execute,
    audit_entries,
    call_tool,
    client_error,
    make_protection_plan,
    make_tiering_plan,
    plan_request,
    tool_error,
)

_PLAN_LIST_GET_CASES: list[tuple[str, str, Callable[..., Any], str, str]] = [
    # (kind, collection_attr, resource_factory, plan_id, expected_name)
    ("protection", "plans", make_protection_plan, "plan-001", "Daily Backup"),
    ("retirement", "retirement_plans", make_retirement_plan, "ret-001", "Compliance Retention"),
    ("tiering", "tiering_plans", make_tiering_plan, "tier-001", "30-Day Tiering"),
]


class TestListPlans:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("kind", "collection_attr", "resource_factory", "plan_id", "expected_name"),
        _PLAN_LIST_GET_CASES, ids=[c[0] for c in _PLAN_LIST_GET_CASES],
    )
    async def test_returns_items_and_total(
        self,
        mock_apm: MagicMock,
        mock_ctx: MagicMock,
        admin_server: FastMCP,
        kind: str,
        collection_attr: str,
        resource_factory: Callable[..., Any],
        plan_id: str,
        expected_name: str,
    ) -> None:
        plan = resource_factory()
        getattr(mock_apm, collection_attr).list.return_value = ([plan], 1)

        result = await call_tool(admin_server, f"list_{kind}_plans", mock_ctx)

        assert result["total"] == 1
        assert result["items"][0]["name"] == expected_name


class TestGetPlan:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("kind", "collection_attr", "resource_factory", "plan_id", "expected_name"),
        _PLAN_LIST_GET_CASES, ids=[c[0] for c in _PLAN_LIST_GET_CASES],
    )
    async def test_resolves_by_id_and_returns_dict(
        self,
        mock_apm: MagicMock,
        mock_ctx: MagicMock,
        admin_server: FastMCP,
        kind: str,
        collection_attr: str,
        resource_factory: Callable[..., Any],
        plan_id: str,
        expected_name: str,
    ) -> None:
        plan = resource_factory(plan_id=plan_id)
        getattr(mock_apm, collection_attr).get.return_value = plan

        result = await call_tool(admin_server, f"get_{kind}_plan", mock_ctx, plan_id=plan_id)

        assert result["plan_id"] == plan_id
        assert result["name"] == expected_name
        getattr(mock_apm, collection_attr).get.assert_called_once_with(plan_id)


class TestDeletePlan:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("kind", "collection_attr", "resource_factory", "plan_id", "expected_name"),
        _PLAN_LIST_GET_CASES, ids=[c[0] for c in _PLAN_LIST_GET_CASES],
    )
    async def test_preview_then_execute(
        self,
        mock_apm: MagicMock,
        mock_ctx: MagicMock,
        admin_server: FastMCP,
        kind: str,
        collection_attr: str,
        resource_factory: Callable[..., Any],
        plan_id: str,
        expected_name: str,
    ) -> None:
        collection = getattr(mock_apm, collection_attr)
        plan = resource_factory(plan_id=plan_id)
        collection.get.return_value = plan
        collection.delete.return_value = None
        usage = {"server_count": 2} if kind == "tiering" else {"workload_count": plan.workload_count}

        await assert_destructive_preview_then_execute(
            admin_server,
            mock_ctx,
            f"delete_{kind}_plan",
            {"plan_id": plan_id},
            collection.delete,
            expected_target={"name": plan.name, "plan_id": plan.plan_id, **usage},
        )

        collection.delete.assert_called_once_with(plan)

    @pytest.mark.asyncio
    async def test_protection_plan_warning_says_a_plan_in_use_is_refused(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        mock_apm.plans.get.return_value = make_protection_plan(workload_count=5)

        preview = await call_tool(admin_server, "delete_protection_plan", mock_ctx, plan_id="plan-001")

        assert preview["target"]["workload_count"] == 5
        assert "cannot be deleted" in preview["warning"]


# ── Create and update ─────────────────────────────────────────────────────────

_CATEGORIES = ["machine", "m365", "gws"]
_STORAGE = make_remote_storage()
_SERVER = make_backup_server(backup_server_id="srv-002", namespace="ns-server-002", name="apm-server-02")
_COPY: dict[str, Any] = {
    "destination": {"is_remote_storage": True, "identifier": "stor-001"},
    "retention": {"retention_type": "keep_days", "days": 60},
    "schedule": {"frequency": "daily", "start_time": "23:00"},
}
_COPY_TO_SERVER = {**_COPY, "destination": {"is_remote_storage": False, "identifier": "ns-server-002"}}


def _saas_plan(category: str, **overrides: Any) -> ProtectionPlan:
    policy = ProtectionPlanPolicy(
        retention=ProtectionRetentionPolicy(RetentionType.KEEP_DAYS, days=30),
        schedule=ProtectionSchedule(ScheduleFrequency.WEEKLY, time(3, 0), (WeekDay.MONDAY, WeekDay.WEDNESDAY)),
    )
    return make_saas_plan(category=WorkloadCategory(category), **{
        "policy": policy, "description": "All mailboxes", "backup_copy_policy": make_backup_copy_policy(), **overrides,
    })


def _plan(category: str, **overrides: Any) -> ProtectionPlan:
    """A plan of the category as get() returns it, with a Backup Copy to _STORAGE."""
    return make_machine_plan(**overrides) if category == "machine" else _saas_plan(category, **overrides)


def _plans(mock_apm: MagicMock, category: str) -> MagicMock:
    collection: MagicMock = getattr(mock_apm, category).plans
    return collection


class TestCreateProtectionPlan:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("category", _CATEGORIES)
    async def test_only_the_name_is_required(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path, category: str
    ) -> None:
        created = _plan(category, name="New Plan")
        _plans(mock_apm, category).create.return_value = created

        tool = f"create_{category}_protection_plan"
        result = await call_tool(admin_server, tool, mock_ctx, plan={"name": "New Plan"})

        assert result == created.to_dict()
        _plans(mock_apm, category).create.assert_called_once_with(plan_request(ProtectionPlan(
            plan_id="", name="New Plan", category=WorkloadCategory(category),
            policy=ProtectionPlanPolicy(
                retention=ProtectionRetentionPolicy(RetentionType.KEEP_DAYS, days=30),
                schedule=ProtectionSchedule(ScheduleFrequency.DAILY, time(2, 0)),
            ),
        )))
        mock_apm.remote_storages.get.assert_not_called()
        mock_apm.backup_servers.list.assert_not_called()
        [entry] = audit_entries(audit_log)
        assert (entry["tool"], entry["params"], entry["outcome"]) == (tool, {"plan": {"name": "New Plan"}}, "ok")

    @pytest.mark.asyncio
    @pytest.mark.parametrize("category", _CATEGORIES)
    async def test_run_schedule_by_controller_time_and_backup_copy_reach_request(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path, category: str
    ) -> None:
        mock_apm.remote_storages.get.return_value = _STORAGE
        _plans(mock_apm, category).create.return_value = _plan(category)

        await call_tool(admin_server, f"create_{category}_protection_plan", mock_ctx, plan={
            "name": "New Plan", "run_schedule_by_controller_time": True, "backup_copy_policy": _COPY,
        })

        mock_apm.remote_storages.get.assert_called_once_with("stor-001")
        mock_apm.backup_servers.list.assert_not_called()
        (request,), _ = _plans(mock_apm, category).create.call_args
        assert request.run_schedule_by_controller_time is True
        assert request.backup_copy == BackupCopyConfig(
            destination=_STORAGE,
            retention=ProtectionRetentionPolicy(RetentionType.KEEP_DAYS, days=60),
            schedule=ProtectionSchedule(ScheduleFrequency.DAILY, time(23, 0)),
        )
        [entry] = audit_entries(audit_log)
        assert entry["params"] == {
            "plan": {"name": "New Plan", "backup_copy_policy": {"destination": {"identifier": "stor-001"}}},
        }

    @pytest.mark.asyncio
    async def test_backup_copy_to_a_server_names_it_by_namespace(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        """The server is on the second page of the list; its id is never asked for."""
        mock_apm.backup_servers.list.side_effect = [([make_backup_server()], 2), ([_SERVER], 2)]
        mock_apm.machine.plans.create.return_value = make_machine_plan()

        await call_tool(
            admin_server, "create_machine_protection_plan", mock_ctx,
            plan={"name": "New Plan", "backup_copy_policy": _COPY_TO_SERVER},
        )

        assert mock_apm.backup_servers.list.call_args_list == [
            call(limit=500, offset=0), call(limit=500, offset=1),
        ]
        mock_apm.backup_servers.get.assert_not_called()
        mock_apm.remote_storages.get.assert_not_called()
        (request,), _ = mock_apm.machine.plans.create.call_args
        assert request.backup_copy.destination is _SERVER

    @pytest.mark.asyncio
    async def test_no_server_with_the_namespace(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        mock_apm.backup_servers.list.side_effect = [([make_backup_server()], 1)]

        error = await tool_error(
            admin_server, "create_machine_protection_plan", mock_ctx,
            plan={"name": "New Plan", "backup_copy_policy": _COPY_TO_SERVER},
        )

        assert error == {
            "error": "not_found", "message": "No backup server has namespace 'ns-server-002'.",
            "resource_type": "BackupServer", "resource_id": "ns-server-002",
        }
        mock_apm.machine.plans.create.assert_not_called()

    @pytest.mark.asyncio
    async def test_every_machine_setting_reaches_the_request(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        """Retention by generation, device settings, backup window and tasks included."""
        plan = make_machine_plan()
        mock_apm.remote_storages.get.return_value = _STORAGE
        mock_apm.machine.plans.create.return_value = plan

        await call_tool(admin_server, "create_machine_protection_plan", mock_ctx, plan=plan.to_dict())

        mock_apm.machine.plans.create.assert_called_once_with(plan_request(plan, _STORAGE))

    @pytest.mark.asyncio
    async def test_retention_without_what_its_type_needs(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        error = await tool_error(
            admin_server, "create_machine_protection_plan", mock_ctx,
            plan={"name": "New Plan", "policy": {"retention": {"retention_type": "keep_advanced"}}},
        )

        assert error == {
            "error": "invalid_argument", "argument": "plan.policy.retention.gfs",
            "message": "retention_type keep_advanced requires gfs.",
        }
        mock_apm.machine.plans.create.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_combination_the_sdk_refuses(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        error = await tool_error(
            admin_server, "create_m365_protection_plan", mock_ctx,
            plan={"name": "New Plan", "policy": {"schedule": {"frequency": "weekly"}}},
        )

        assert error == {"error": "invalid_argument", "message": "weekly schedule requires at least one weekday."}
        mock_apm.m365.plans.create.assert_not_called()


def _tasks(**change: Any) -> dict[str, Any]:
    """A task list whose first entry is changed; a value of ... leaves the key out."""
    first = {"workload_type": "pc", "os_type": "windows", **change}
    return {"tasks": [{key: value for key, value in first.items() if value is not ...}]}


def _copy_without(part: str) -> dict[str, Any]:
    return {"backup_copy_policy": {name: value for name, value in _COPY.items() if name != part}}


def _start_time(value: str) -> dict[str, Any]:
    return {"policy": {"schedule": {"frequency": "daily", "start_time": value}}}


def _window(hours: Any) -> dict[str, Any]:
    return {"backup_window": {"enabled": True, "allowed_hours": hours}}


class TestPlanSchema:
    """What the schema rejects, so that no request is made. The create form is used for all of them;
    test_models.py compares the update form with it."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("settings", "argument"), [
        (_start_time("22"), "plan.policy.schedule.start_time"),
        (_start_time("22:05:30"), "plan.policy.schedule.start_time"),
        (_start_time(""), "plan.policy.schedule.start_time"),
        (_start_time("noon"), "plan.policy.schedule.start_time"),
        ({"policy": {"schedule": {"frequency": "after_backup"}}}, "plan.policy.schedule.frequency"),
        (
            {"policy": {"schedule": {"frequency": "weekly", "weekdays": ["monday", "mon"]}}},
            "plan.policy.schedule.weekdays[1]",
        ),
        ({"policy": {"schedule": None}}, "plan.policy.schedule"),
        (_window({"monday": [24]}), "plan.backup_window.allowed_hours.monday[0]"),
        (_window({"monday": [-1]}), "plan.backup_window.allowed_hours.monday[0]"),
        (_window({"weekend": [1]}), "plan.backup_window.allowed_hours.weekend.[key]"),
        (_window("mon:0-8"), "plan.backup_window.allowed_hours"),
        ({"tasks": "[]"}, "plan.tasks"),
        ({"tasks": {"workload_type": "pc"}}, "plan.tasks"),
        ({"tasks": ["not-an-object"]}, "plan.tasks[0]"),
        (_tasks(workload_type=...), "plan.tasks[0].workload_type"),
        (_tasks(workload_type=None), "plan.tasks[0].workload_type"),
        (_tasks(os_type="beos"), "plan.tasks[0].os_type"),
        (_tasks(custom_volumes="C:"), "plan.tasks[0].custom_volumes"),
        (_tasks(schedule="daily"), "plan.tasks[0].schedule"),
        (_tasks(schedule={"time_schedule": {}}), "plan.tasks[0].schedule.time_schedule.frequency"),
        (
            _tasks(schedule={"time_schedule": {"frequency": "daily", "start_time": "25:00"}}),
            "plan.tasks[0].schedule.time_schedule.start_time",
        ),
        (
            _tasks(schedule={"event_trigger": {"min_interval_seconds": 0}}),
            "plan.tasks[0].schedule.event_trigger.min_interval_seconds",
        ),
        ({"category": "m365"}, "plan.category"),
        (_copy_without("destination"), "plan.backup_copy_policy.destination"),
        (_copy_without("retention"), "plan.backup_copy_policy.retention"),
        (_copy_without("schedule"), "plan.backup_copy_policy.schedule"),
        (
            {"backup_copy_policy": {**_COPY, "destination": {"is_remote_storage": "ftp", "identifier": "stor-001"}}},
            "plan.backup_copy_policy.destination.is_remote_storage",
        ),
        (
            {"backup_copy_policy": {**_COPY, "schedule": {"frequency": "hourly"}}},
            "plan.backup_copy_policy.schedule.frequency",
        ),
    ])
    async def test_a_value_outside_the_schema_is_named(
        self, mock_apm: MagicMock, client_server: Callable[[str], FastMCP], settings: dict[str, Any], argument: str
    ) -> None:
        error = await client_error(
            client_server("admin"), "create_machine_protection_plan", {"plan": {"name": "New Plan", **settings}},
        )

        assert (error["error"], error["argument"]) == ("invalid_argument", argument)
        assert mock_apm.mock_calls == []

    @pytest.mark.asyncio
    async def test_a_saas_plan_has_no_machine_settings(
        self, mock_apm: MagicMock, client_server: Callable[[str], FastMCP]
    ) -> None:
        error = await client_error(
            client_server("admin"), "create_gws_protection_plan", {"plan": {"name": "New Plan", "vm_config": {}}},
        )

        assert error["argument"] == "plan.vm_config"
        assert mock_apm.mock_calls == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("settings", [
        _start_time("22:05"),
        {"backup_window": {"enabled": False, "allowed_hours": {"tuesday": [23, 0]}}},
        {"backup_copy_policy": {**_COPY, "schedule": {"frequency": "after_backup"}}},
    ], ids=["time", "disabled-window", "copy-after-backup"])
    async def test_accepted_values(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, settings: dict[str, Any]
    ) -> None:
        mock_apm.remote_storages.get.return_value = _STORAGE
        mock_apm.machine.plans.create.return_value = make_machine_plan()

        await call_tool(admin_server, "create_machine_protection_plan", mock_ctx, plan={"name": "New Plan", **settings})

        mock_apm.machine.plans.create.assert_called_once()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("category", _CATEGORIES)
    @pytest.mark.parametrize("verb", ["create", "update"])
    async def test_an_item_of_a_plan_list_cannot_be_sent_back(
        self, mock_apm: MagicMock, client_server: Callable[[str], FastMCP], verb: str, category: str
    ) -> None:
        """It has no schedule, which must not be read as "none"."""
        plan = _plan(category)
        assert plan.policy is not None
        item = dataclasses.replace(plan, policy=dataclasses.replace(plan.policy, schedule=None)).to_dict()
        address = {"plan_id": plan.plan_id} if verb == "update" else {}

        error = await client_error(
            client_server("admin"), f"{verb}_{category}_protection_plan", {**address, "plan": item},
        )

        assert (error["error"], error["argument"]) == ("invalid_argument", "plan.policy.schedule")
        assert mock_apm.mock_calls == []


_MACHINE = make_machine_plan()
_MACHINE_REQUEST = plan_request(_MACHINE, _STORAGE)
assert isinstance(_MACHINE_REQUEST, MachinePlanCreateRequest)
assert _MACHINE_REQUEST.backup_copy is not None
assert _MACHINE_REQUEST.tasks is not None
_RETENTION, _SCHEDULE = _MACHINE_REQUEST.retention, _MACHINE_REQUEST.schedule
_MACHINE_COPY, _TASKS = _MACHINE_REQUEST.backup_copy, _MACHINE_REQUEST.tasks


_NOTHING = {"error": "invalid_argument", "argument": "plan", "message": "No field to change was given."}


class TestCreateDefaults:
    """A section given in part takes the defaults an omitted one has."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("category", _CATEGORIES)
    @pytest.mark.parametrize(("policy", "retention", "schedule"), [
        (
            {"schedule": {"frequency": "weekly", "weekdays": ["monday"]}},
            ProtectionRetentionPolicy(RetentionType.KEEP_DAYS, days=30),
            ProtectionSchedule(ScheduleFrequency.WEEKLY, time(2, 0), (WeekDay.MONDAY,)),
        ),
        (
            {"schedule": {"start_time": "03:00"}, "retention": {"retention_type": "keep_days"}},
            ProtectionRetentionPolicy(RetentionType.KEEP_DAYS, days=30),
            ProtectionSchedule(ScheduleFrequency.DAILY, time(3, 0)),
        ),
        (
            {"schedule": {}, "retention": {"days": 60}},
            ProtectionRetentionPolicy(RetentionType.KEEP_DAYS, days=60),
            ProtectionSchedule(ScheduleFrequency.DAILY, time(2, 0)),
        ),
        (
            {"retention": {"retention_type": "keep_versions", "versions": 5}},
            ProtectionRetentionPolicy(RetentionType.KEEP_VERSIONS, days=30, versions=5),
            ProtectionSchedule(ScheduleFrequency.DAILY, time(2, 0)),
        ),
    ], ids=["weekly", "start-time", "days", "versions"])
    async def test_the_policy(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, category: str,
        policy: dict[str, Any], retention: ProtectionRetentionPolicy, schedule: ProtectionSchedule,
    ) -> None:
        _plans(mock_apm, category).create.return_value = _plan(category)

        await call_tool(
            admin_server, f"create_{category}_protection_plan", mock_ctx, plan={"name": "New Plan", "policy": policy},
        )

        (request,) = _plans(mock_apm, category).create.call_args.args
        assert (request.retention, request.schedule) == (retention, schedule)

    @pytest.mark.asyncio
    async def test_a_backup_window_is_off(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        mock_apm.machine.plans.create.return_value = _MACHINE

        await call_tool(
            admin_server, "create_machine_protection_plan", mock_ctx,
            plan={"name": "New Plan", "backup_window": {"allowed_hours": {"monday": [1]}}},
        )

        (request,) = mock_apm.machine.plans.create.call_args.args
        assert request.backup_window == MachineBackupWindow(False, {WeekDay.MONDAY: frozenset({1})})


class TestUpdateProtectionPlan:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(("plan", "changed"), [
        ({"name": "Renamed"}, {"name": "Renamed"}),
        ({"description": ""}, {"description": ""}),
        ({"plan_id": None, "name": "Renamed"}, {"name": "Renamed"}),
        ({"run_schedule_by_controller_time": False}, {"run_schedule_by_controller_time": False}),
        (
            {"policy": {"retention": {"days": 60}}},
            {"retention": dataclasses.replace(_RETENTION, days=60)},
        ),
        (
            {"policy": {"retention": {"gfs": {"yearly_versions": 1}}}},
            {"retention": dataclasses.replace(_RETENTION, gfs=GFSRetention(7, 4, 12, 1))},
        ),
        (
            {"policy": {"schedule": {"weekdays": ["sunday"]}}},
            {"schedule": dataclasses.replace(_SCHEDULE, weekdays=(WeekDay.SUNDAY,))},
        ),
        (
            {"vm_config": {"enable_verification": True}},
            {"vm_config": MachineVmConfig(
                enable_app_aware_bkp=False, enable_verification=True, datastore_min_free_space_percent=20,
            )},
        ),
        (
            {"pc_config": {"shutdown_after_backup": True}},
            {"pc_config": MachinePcConfig(shutdown_after_backup=True, wake_for_backup=True)},
        ),
        (
            {"ps_config": {"verification_video_duration_seconds": 90}},
            {"ps_config": MachinePsConfig(enable_verification=True, verification_video_duration_seconds=90)},
        ),
        ({"db_config": None}, {"db_config": None}),
        (
            {"db_config": {"mssql_log_setting": "do_not_truncate"}},
            {"db_config": MachineDbConfig(action_on_error=DbActionOnError.STOP)},
        ),
        (
            {"backup_window": {"allowed_hours": {"sunday": [5]}}},
            {"backup_window": MachineBackupWindow(True, {WeekDay.SUNDAY: frozenset({5})})},
        ),
        ({"backup_window": None}, {"backup_window": None}),
        ({"tasks": None}, {"tasks": None}),
        ({"tasks": _MACHINE.to_dict()["tasks"][::-1]}, {"tasks": _TASKS[::-1]}),
        ({"backup_copy_policy": None}, {"backup_copy": None}),
        (
            {"backup_copy_policy": {"retention": {"versions": 20}}},
            {"backup_copy": dataclasses.replace(
                _MACHINE_COPY, retention=ProtectionRetentionPolicy(RetentionType.KEEP_VERSIONS, versions=20),
            )},
        ),
        (_MACHINE.to_dict(), {}),
        ({**_MACHINE.to_dict(), "name": "Renamed", "workload_count": 99}, {"name": "Renamed"}),
    ], ids=[
        "name", "description", "null-id", "clock", "days", "gfs", "weekdays", "vm", "pc", "ps", "db-off", "db", "window-hours",
        "window-off", "default-tasks", "tasks", "copy-off", "copy-retention", "get-result", "edited-get-result",
    ])
    async def test_only_the_given_fields_of_a_machine_plan_change(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        plan: dict[str, Any], changed: dict[str, Any],
    ) -> None:
        updated = make_machine_plan(name="As stored")
        mock_apm.plans.get.return_value = _MACHINE
        mock_apm.remote_storages.get.return_value = _STORAGE
        mock_apm.machine.plans.update.return_value = updated

        result = await call_tool(
            admin_server, "update_machine_protection_plan", mock_ctx, plan_id="machine-plan-003", plan=plan,
        )

        assert result == updated.to_dict()
        mock_apm.plans.get.assert_called_once_with("machine-plan-003")
        mock_apm.machine.plans.update.assert_called_once_with(
            "machine-plan-003", dataclasses.replace(_MACHINE_REQUEST, **changed),
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("category", ["m365", "gws"])
    @pytest.mark.parametrize("whole", [False, True], ids=["one-field", "edited-get-result"])
    async def test_only_the_given_field_of_a_saas_plan_changes(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path,
        category: str, whole: bool,
    ) -> None:
        current, updated = _plan(category), _plan(category, name="As stored")
        mock_apm.plans.get.return_value = current
        mock_apm.remote_storages.get.return_value = _STORAGE
        _plans(mock_apm, category).update.return_value = updated

        tool, plan_id = f"update_{category}_protection_plan", current.plan_id
        plan = {**current.to_dict(), "name": "Renamed"} if whole else {"name": "Renamed"}
        result = await call_tool(admin_server, tool, mock_ctx, plan_id=plan_id, plan=plan)

        assert result == updated.to_dict()
        _plans(mock_apm, category).update.assert_called_once_with(
            plan_id, plan_request(dataclasses.replace(current, name="Renamed"), _STORAGE),
        )
        [entry] = audit_entries(audit_log)
        assert (entry["tool"], entry["params"]["plan_id"], entry["params"]["plan"]["name"], entry["outcome"]) == (
            tool, plan_id, "Renamed", "ok",
        )

    @pytest.mark.asyncio
    async def test_a_new_destination_replaces_the_current_one_whole(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        mock_apm.plans.get.return_value = _MACHINE
        mock_apm.backup_servers.list.return_value = ([_SERVER], 1)
        mock_apm.machine.plans.update.return_value = _MACHINE

        await call_tool(
            admin_server, "update_machine_protection_plan", mock_ctx, plan_id="machine-plan-003",
            plan={"backup_copy_policy": {"destination": _COPY_TO_SERVER["destination"]}},
        )

        _, request = mock_apm.machine.plans.update.call_args.args
        assert request.backup_copy == dataclasses.replace(_MACHINE_COPY, destination=_SERVER)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("category", _CATEGORIES)
    @pytest.mark.parametrize("plan", [
        {}, {"workload_count": 3, "backup_copy_status": None}, "category",
    ], ids=["empty", "read-only", "fixed"])
    async def test_no_field_to_change_is_rejected_before_any_request(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, category: str, plan: Any
    ) -> None:
        error = await tool_error(
            admin_server, f"update_{category}_protection_plan", mock_ctx, plan_id="plan-001",
            plan={"category": category} if plan == "category" else plan,
        )

        assert error == _NOTHING
        assert mock_apm.mock_calls == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("category", ["m365", "gws"])
    async def test_the_machine_settings_of_a_saas_plan_are_no_field_to_change(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, category: str
    ) -> None:
        names = ("vm_config", "pc_config", "ps_config", "db_config", "backup_window", "tasks")

        error = await tool_error(
            admin_server, f"update_{category}_protection_plan", mock_ctx, plan_id="plan-001", plan=dict.fromkeys(names),
        )

        assert error == _NOTHING
        assert mock_apm.mock_calls == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("plan", [
        {"policy": {}}, {"db_config": {}}, {"backup_window": {}},
        {"policy": {"retention": {"gfs": {}}, "schedule": {}}, "backup_copy_policy": {"retention": {}}},
    ], ids=["policy", "db", "window", "nested"])
    async def test_an_empty_section_over_a_current_one_is_no_field_to_change(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, plan: dict[str, Any]
    ) -> None:
        mock_apm.plans.get.return_value = _MACHINE

        error = await tool_error(
            admin_server, "update_machine_protection_plan", mock_ctx, plan_id="machine-plan-003", plan=plan,
        )

        assert error == _NOTHING
        mock_apm.machine.plans.update.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("plan", "changed"), [
        ({"db_config": {}}, {"db_config": MachineDbConfig()}),
        ({"vm_config": {}}, {"vm_config": MachineVmConfig()}),
        (
            {"backup_window": {"enabled": True, "allowed_hours": {"monday": [1]}}},
            {"backup_window": MachineBackupWindow(True, {WeekDay.MONDAY: frozenset({1})})},
        ),
    ], ids=["db", "vm", "window"])
    async def test_a_section_over_null_takes_the_create_defaults(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        plan: dict[str, Any], changed: dict[str, Any],
    ) -> None:
        off: dict[str, Any] = {"db_config": None, "vm_config": None, "backup_window": None}
        mock_apm.plans.get.return_value = dataclasses.replace(_MACHINE, **off)
        mock_apm.remote_storages.get.return_value = _STORAGE
        mock_apm.machine.plans.update.return_value = _MACHINE

        await call_tool(
            admin_server, "update_machine_protection_plan", mock_ctx, plan_id="machine-plan-003", plan=plan,
        )

        mock_apm.machine.plans.update.assert_called_once_with(
            "machine-plan-003", dataclasses.replace(_MACHINE_REQUEST, **{**off, **changed}),
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("plan", "section", "missing"), [
        ({"backup_window": {"allowed_hours": {"monday": [1]}}}, "backup_window", ["enabled"]),
        ({"backup_window": {}}, "backup_window", ["enabled"]),
        ({"backup_copy_policy": {}}, "backup_copy_policy", ["destination", "retention", "schedule"]),
        (
            {"backup_copy_policy": {"retention": {"retention_type": "keep_days", "days": 3}}},
            "backup_copy_policy", ["destination", "schedule"],
        ),
        (
            {"backup_copy_policy": {**_COPY, "retention": {"days": 3}}},
            "backup_copy_policy", ["retention.retention_type"],
        ),
    ], ids=["window-hours", "window-empty", "copy-empty", "copy-retention", "copy-nested"])
    async def test_a_section_over_null_names_every_field_it_lacks(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        plan: dict[str, Any], section: str, missing: list[str],
    ) -> None:
        mock_apm.plans.get.return_value = make_machine_plan(backup_window=None, backup_copy_policy=None)

        error = await tool_error(
            admin_server, "update_machine_protection_plan", mock_ctx, plan_id="machine-plan-003", plan=plan,
        )

        path = f"plan.{section}"
        assert error == {
            "error": "invalid_argument", "argument": f"{path}.{missing[0]}",
            "message": "; ".join(
                f"{path}.{name}: Field required to turn on {path}, which is null now" for name in missing
            ),
        }
        mock_apm.machine.plans.update.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_current_value_that_cannot_be_sent_back_is_told_from_a_field_a_new_section_lacks(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        assert _MACHINE.policy is not None
        mock_apm.plans.get.return_value = make_machine_plan(
            policy=dataclasses.replace(_MACHINE.policy, schedule=None), backup_copy_policy=None,
        )

        error = await tool_error(
            admin_server, "update_machine_protection_plan", mock_ctx, plan_id="machine-plan-003",
            plan={"backup_copy_policy": {"destination": _COPY["destination"], "schedule": _COPY["schedule"]}},
        )

        schedule, copy = error["message"].split("; ")
        assert schedule.startswith("plan.policy.schedule: ")
        assert schedule.endswith(". This is the current value, which cannot be sent back: give this field.")
        assert copy == (
            "plan.backup_copy_policy.retention: Field required to turn on plan.backup_copy_policy, which is null now"
        )

    @pytest.mark.asyncio
    async def test_the_object_of_another_plan_is_rejected(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        mock_apm.plans.get.return_value = _MACHINE

        error = await tool_error(
            admin_server, "update_machine_protection_plan", mock_ctx,
            plan_id="machine-plan-003", plan={"plan_id": "plan-002", "name": "Renamed"},
        )

        assert (error["error"], error["argument"]) == ("invalid_argument", "plan.plan_id")
        mock_apm.machine.plans.update.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("category", "actual"), [("machine", "gws"), ("m365", "machine"), ("gws", "m365")])
    async def test_a_plan_of_another_category_names_its_tool(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, category: str, actual: str
    ) -> None:
        mock_apm.plans.get.return_value = _plan(actual, name="Daily Backup")

        error = await tool_error(
            admin_server, f"update_{category}_protection_plan", mock_ctx, plan_id="plan-001", plan={"name": "Renamed"},
        )

        assert error == {
            "error": "invalid_argument", "argument": "plan_id",
            "message": f"Plan 'Daily Backup' is a {actual} plan: use update_{actual}_protection_plan.",
        }
        _plans(mock_apm, category).update.assert_not_called()


_UNREADABLE = PlanBackupCopyStatus(status=VersionCopyStatus.FAILED, reason=None)
_NOT_ENABLED = PlanBackupCopyStatus(status=VersionCopyStatus.NOT_ENABLED, reason=None)
_MUST_CHOOSE = {
    "error": "invalid_argument", "argument": "plan.backup_copy_policy",
    "message": (
        "This plan has a Backup Copy whose destination cannot be read, so the update cannot keep it. Give "
        "backup_copy_policy with a destination to replace it, or pass discard_unreadable_backup_copy=true to turn "
        "Backup Copy off."
    ),
}
_NO_EFFECT = {
    "error": "invalid_argument", "argument": "discard_unreadable_backup_copy",
    "message": (
        "discard_unreadable_backup_copy has no effect: it applies only when the plan's Backup Copy destination cannot "
        "be read and no backup_copy_policy is given."
    ),
}


class TestUnreadableBackupCopy:
    """A plan reports no Backup Copy both when it has none and when its destination cannot be resolved."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("category", "plan"), [
        ("machine", {"name": "Renamed"}), ("machine", {"backup_copy_policy": None}),
        ("m365", {"name": "Renamed"}), ("gws", {"name": "Renamed"}),
    ], ids=["machine", "machine-null", "m365", "gws"])
    async def test_dropping_it_is_refused(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, category: str, plan: dict[str, Any]
    ) -> None:
        mock_apm.plans.get.return_value = _plan(category, backup_copy_policy=None, backup_copy_status=_UNREADABLE)

        error = await tool_error(
            admin_server, f"update_{category}_protection_plan", mock_ctx, plan_id="plan-001", plan=plan,
        )

        assert error == _MUST_CHOOSE
        _plans(mock_apm, category).update.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("status", "plan", "discard", "copied"), [
        (_UNREADABLE, {"backup_copy_policy": _COPY}, False, True),
        (_UNREADABLE, {"name": "Renamed"}, True, False),
        (_NOT_ENABLED, {"name": "Renamed"}, False, False),
        (None, {"name": "Renamed"}, False, False),
    ], ids=["replaced", "discarded", "not-enabled", "no-status"])
    async def test_sent(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        status: PlanBackupCopyStatus | None, plan: dict[str, Any], discard: bool, copied: bool,
    ) -> None:
        mock_apm.plans.get.return_value = make_machine_plan(backup_copy_policy=None, backup_copy_status=status)
        mock_apm.remote_storages.get.return_value = _STORAGE
        mock_apm.machine.plans.update.return_value = _MACHINE

        await call_tool(
            admin_server, "update_machine_protection_plan", mock_ctx,
            plan_id="machine-plan-003", plan=plan, discard_unreadable_backup_copy=discard,
        )

        _, request = mock_apm.machine.plans.update.call_args.args
        assert (request.backup_copy is not None) is copied

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("current", "plan"), [
        (make_machine_plan(backup_copy_policy=None, backup_copy_status=_UNREADABLE), {"backup_copy_policy": _COPY}),
        (_MACHINE, {"name": "Renamed"}),
        (make_machine_plan(backup_copy_policy=None), {"name": "Renamed"}),
    ], ids=["replaced", "readable", "none"])
    async def test_the_switch_where_it_has_no_effect(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        current: ProtectionPlan, plan: dict[str, Any],
    ) -> None:
        mock_apm.plans.get.return_value = current

        error = await tool_error(
            admin_server, "update_machine_protection_plan", mock_ctx,
            plan_id="machine-plan-003", plan=plan, discard_unreadable_backup_copy=True,
        )

        assert error == _NO_EFFECT
        mock_apm.machine.plans.update.assert_not_called()
