"""Tests for tools/workload.py.

One set of tools serves the three workload categories, so a test runs over all of them
(machine, m365, gws) unless what it checks does not depend on the category.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from fastmcp import FastMCP

from synology_apm.sdk import (
    BackupActivityStatus,
    ConnectionTimeoutError,
    GWSWorkload,
    GWSWorkloadType,
    M365Workload,
    M365WorkloadType,
    MachineWorkload,
    ResourceNotFoundError,
    VersionStatus,
)
from tests.unit.factories import make_retirement_plan
from tests.unit.mcp.conftest import (
    assert_destructive_preview_then_execute,
    audit_entries,
    call_tool,
    client_error,
    make_backup_activity,
    make_gws_workload,
    make_m365_workload,
    make_machine_workload,
    make_protection_plan,
    make_workload_version,
    tool_error,
    workload_key,
)

AnyWorkload = MachineWorkload | M365Workload | GWSWorkload
WorkloadFactory = Callable[..., AnyWorkload]

_KINDS = [("machine", make_machine_workload), ("m365", make_m365_workload), ("gws", make_gws_workload)]
_each_kind = pytest.mark.parametrize(("kind", "wl_factory"), _KINDS, ids=[kind for kind, _ in _KINDS])


def _workload_collection(mock_apm: MagicMock, kind: str) -> MagicMock:
    collection = {"machine": mock_apm.machine.workloads, "m365": mock_apm.m365.workloads, "gws": mock_apm.gws.workloads}[kind]
    return cast("MagicMock", collection)


class TestBackupWorkload:
    @pytest.mark.asyncio
    @_each_kind
    async def test_backs_up_resolved_workload(
        self,
        mock_apm: MagicMock,
        mock_ctx: MagicMock,
        admin_server: FastMCP,
        kind: str,
        wl_factory: WorkloadFactory,
    ) -> None:
        collection = _workload_collection(mock_apm, kind)
        wl = wl_factory()
        collection.get.return_value = wl
        collection.backup_now.return_value = None

        await call_tool(
            admin_server, "backup_workload", mock_ctx,
            workload=workload_key(wl),
        )

        collection.backup_now.assert_called_once_with(wl)


class TestCancelWorkloadBackup:
    @pytest.mark.asyncio
    @_each_kind
    async def test_cancels_resolved_workload(
        self,
        mock_apm: MagicMock,
        mock_ctx: MagicMock,
        admin_server: FastMCP,
        kind: str,
        wl_factory: WorkloadFactory,
    ) -> None:
        collection = _workload_collection(mock_apm, kind)
        wl = wl_factory()
        collection.get.return_value = wl
        collection.cancel_backup.return_value = None
        mock_apm.activities.backup.list.return_value = ([make_backup_activity(status=BackupActivityStatus.QUEUING)], 1)

        await call_tool(
            admin_server, "cancel_workload_backup", mock_ctx,
            workload=workload_key(wl),
        )

        get_args_by_kind = {
            "machine": (wl.workload_id, "default"),
            "m365": (wl.workload_id, "default", "tenant-001", M365WorkloadType.EXCHANGE),
            "gws": (wl.workload_id, "default", "gwsdemo.example.com", GWSWorkloadType.MAIL),
        }
        collection.get.assert_called_once_with(*get_args_by_kind[kind])
        collection.cancel_backup.assert_called_once_with(wl)

    @pytest.mark.asyncio
    @_each_kind
    async def test_refused_when_no_backup_is_ongoing(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path,
        kind: str, wl_factory: WorkloadFactory,
    ) -> None:
        collection = _workload_collection(mock_apm, kind)
        wl = wl_factory()
        collection.get.return_value = wl
        mock_apm.activities.backup.list.return_value = ([], 0)

        error = await tool_error(admin_server, "cancel_workload_backup", mock_ctx, workload=workload_key(wl))

        assert error == {
            "error": "invalid_operation",
            "message": (
                f"Workload '{wl.name}' has no ongoing backup to cancel. One that was started a moment ago may not "
                "be listed yet: check list_backup_activities, then call again."
            ),
            "resource_type": "Workload", "resource_id": wl.workload_id,
        }
        listed = mock_apm.activities.backup.list.call_args.kwargs
        assert listed["workload"] is wl
        assert not listed.get("history")
        collection.cancel_backup.assert_not_called()
        [entry] = audit_entries(audit_log)
        assert entry["outcome"] == "error: InvalidOperationError"


class TestLockUnlockWorkloadVersion:
    @pytest.mark.asyncio
    @_each_kind
    async def test_lock_version_calls_sdk(
        self,
        mock_apm: MagicMock,
        mock_ctx: MagicMock,
        admin_server: FastMCP,
        kind: str,
        wl_factory: WorkloadFactory,
    ) -> None:
        collection = _workload_collection(mock_apm, kind)
        wl = wl_factory()
        version = make_workload_version()
        collection.get.return_value = wl
        collection.get_version.return_value = version
        collection.lock_version.return_value = None

        await call_tool(
            admin_server, "lock_workload_version", mock_ctx,
            version_id="ver-001", workload=workload_key(wl),
        )

        collection.get_version.assert_called_once_with(wl, "ver-001")
        collection.lock_version.assert_called_once_with(version)

    @pytest.mark.asyncio
    @_each_kind
    async def test_unlock_version_calls_sdk(
        self,
        mock_apm: MagicMock,
        mock_ctx: MagicMock,
        admin_server: FastMCP,
        kind: str,
        wl_factory: WorkloadFactory,
    ) -> None:
        collection = _workload_collection(mock_apm, kind)
        wl = wl_factory()
        version = make_workload_version()
        collection.get.return_value = wl
        collection.get_version.return_value = version
        collection.unlock_version.return_value = None

        await call_tool(
            admin_server, "unlock_workload_version", mock_ctx,
            version_id="ver-001", workload=workload_key(wl),
        )

        collection.unlock_version.assert_called_once_with(version)


class TestChangeWorkloadPlan:
    """The plan type (protection vs retirement) is determined by the workload's is_retired, not
    guessed from the plan id."""

    @pytest.mark.asyncio
    @_each_kind
    async def test_active_workload_uses_protection_plan_collection(
        self,
        mock_apm: MagicMock,
        mock_ctx: MagicMock,
        admin_server: FastMCP,
        kind: str,
        wl_factory: WorkloadFactory,
    ) -> None:
        collection = _workload_collection(mock_apm, kind)
        wl = wl_factory(is_retired=False)
        plan = make_protection_plan()
        collection.get.return_value = wl
        mock_apm.plans.get.return_value = plan
        collection.change_plan.return_value = None

        await call_tool(
            admin_server, "change_workload_plan", mock_ctx,
            plan_id="plan-001", workload=workload_key(wl),
        )

        mock_apm.plans.get.assert_called_once_with("plan-001")
        mock_apm.retirement_plans.get.assert_not_called()
        collection.change_plan.assert_called_once_with(wl, plan)

    @pytest.mark.asyncio
    @_each_kind
    async def test_retired_workload_uses_retirement_plan_collection(
        self,
        mock_apm: MagicMock,
        mock_ctx: MagicMock,
        admin_server: FastMCP,
        kind: str,
        wl_factory: WorkloadFactory,
    ) -> None:
        collection = _workload_collection(mock_apm, kind)
        wl = wl_factory(is_retired=True)
        plan = make_retirement_plan()
        collection.get.return_value = wl
        mock_apm.retirement_plans.get.return_value = plan
        collection.change_plan.return_value = None

        await call_tool(
            admin_server, "change_workload_plan", mock_ctx,
            plan_id="ret-001", workload=workload_key(wl),
        )

        mock_apm.retirement_plans.get.assert_called_once_with("ret-001")
        mock_apm.plans.get.assert_not_called()
        collection.change_plan.assert_called_once_with(wl, plan)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("is_retired", "expected"), [(False, "ProtectionPlan"), (True, "RetirementPlan")])
    @pytest.mark.parametrize("other_error", [
        ResourceNotFoundError("not found", "Other", "plan-missing"), ConnectionTimeoutError("timed out"),
    ], ids=["neither-kind", "lookup-fails"])
    async def test_plan_that_does_not_exist_gives_the_error_of_the_kind_the_workload_takes(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        is_retired: bool, expected: str, other_error: Exception,
    ) -> None:
        wl = make_machine_workload(is_retired=is_retired)
        mock_apm.machine.workloads.get.return_value = wl
        own, other = mock_apm.plans, mock_apm.retirement_plans
        if is_retired:
            own, other = other, own
        own.get.side_effect = ResourceNotFoundError("not found", expected, "plan-missing")
        other.get.side_effect = other_error

        error = await tool_error(
            admin_server, "change_workload_plan", mock_ctx, workload=workload_key(wl), plan_id="plan-missing",
        )

        assert (error["error"], error["resource_type"], error["resource_id"]) == ("not_found", expected, "plan-missing")
        mock_apm.machine.workloads.change_plan.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("is_retired", "message"), [
        (True, "Workload 'vm-web-01' is retired and takes a retirement plan; 'Daily Backup' is a protection plan."),
        (False, "Workload 'vm-web-01' is not retired and takes a protection plan; 'Old Archive' is a retirement plan. "
                "Use retire_workload to retire it."),
    ], ids=["retired", "active"])
    async def test_plan_of_the_other_kind_is_refused(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path,
        is_retired: bool, message: str,
    ) -> None:
        wl = make_machine_workload(is_retired=is_retired)
        mock_apm.machine.workloads.get.return_value = wl
        own, other = mock_apm.retirement_plans, mock_apm.plans
        if not is_retired:
            own, other = other, own
        own.get.side_effect = ResourceNotFoundError("not found", "Plan", "plan-other")
        other.get.return_value = make_protection_plan() if is_retired else make_retirement_plan(name="Old Archive")

        error = await tool_error(
            admin_server, "change_workload_plan", mock_ctx, workload=workload_key(wl), plan_id="plan-other",
        )

        assert error == {
            "error": "invalid_operation", "message": message,
            "resource_type": "Workload", "resource_id": wl.workload_id,
        }
        mock_apm.machine.workloads.change_plan.assert_not_called()
        [entry] = audit_entries(audit_log)
        assert entry["outcome"] == "error: InvalidOperationError"

    @pytest.mark.asyncio
    async def test_audit_log_records_workload_id_and_plan_id(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, tmp_path: Path) -> None:
        import os
        from unittest.mock import patch

        wl = make_machine_workload(is_retired=False)
        plan = make_protection_plan()
        mock_apm.machine.workloads.get.return_value = wl
        mock_apm.plans.get.return_value = plan
        mock_apm.machine.workloads.change_plan.return_value = None

        log_file = tmp_path / "audit.jsonl"
        with patch.dict(os.environ, {"APM_MCP_AUDIT_LOG": str(log_file)}):
            await call_tool(
                admin_server, "change_workload_plan", mock_ctx,
                workload=workload_key(wl), plan_id="plan-001",
            )

        entry = json.loads(log_file.read_text().strip())
        assert entry["tool"] == "change_workload_plan"
        assert entry["params"] == {"workload": workload_key(wl), "plan_id": "plan-001"}
        assert entry["outcome"] == "ok"


class TestListWorkloadVersions:
    @pytest.mark.asyncio
    @_each_kind
    async def test_passes_since_until_to_sdk(
        self,
        mock_apm: MagicMock,
        mock_ctx: MagicMock,
        admin_server: FastMCP,
        kind: str,
        wl_factory: WorkloadFactory,
    ) -> None:
        collection = _workload_collection(mock_apm, kind)
        wl = wl_factory()
        collection.get.return_value = wl
        collection.list_versions.return_value = ([], 0)

        await call_tool(
            admin_server, "list_workload_versions", mock_ctx,
            workload=workload_key(wl), since="2026-07-01T00:00:00", until="2026-07-14T00:00:00",
        )

        collection.list_versions.assert_called_once()
        _, kwargs = collection.list_versions.call_args
        assert kwargs["since"] == datetime(2026, 7, 1, 0, 0, 0, tzinfo=UTC)
        assert kwargs["until"] == datetime(2026, 7, 14, 0, 0, 0, tzinfo=UTC)

    @pytest.mark.asyncio
    @_each_kind
    async def test_since_until_default_to_none(
        self,
        mock_apm: MagicMock,
        mock_ctx: MagicMock,
        admin_server: FastMCP,
        kind: str,
        wl_factory: WorkloadFactory,
    ) -> None:
        collection = _workload_collection(mock_apm, kind)
        wl = wl_factory()
        collection.get.return_value = wl
        collection.list_versions.return_value = ([], 0)

        await call_tool(admin_server, "list_workload_versions", mock_ctx, workload=workload_key(wl))

        _, kwargs = collection.list_versions.call_args
        assert kwargs["since"] is None
        assert kwargs["until"] is None
        assert kwargs["statuses"] is None

    @pytest.mark.asyncio
    @_each_kind
    async def test_status_filter_forwarded_as_enums(
        self,
        mock_apm: MagicMock,
        mock_ctx: MagicMock,
        admin_server: FastMCP,
        kind: str,
        wl_factory: WorkloadFactory,
    ) -> None:
        collection = _workload_collection(mock_apm, kind)
        wl = wl_factory()
        collection.get.return_value = wl
        collection.list_versions.return_value = ([], 0)

        await call_tool(
            admin_server, "list_workload_versions", mock_ctx,
            workload=workload_key(wl), status=["success", "partial"],
        )

        _, kwargs = collection.list_versions.call_args
        assert kwargs["statuses"] == [VersionStatus.SUCCESS, VersionStatus.PARTIAL]


class TestGetWorkloadVersion:
    @pytest.mark.asyncio
    @_each_kind
    async def test_gets_version_by_id(
        self,
        mock_apm: MagicMock,
        mock_ctx: MagicMock,
        admin_server: FastMCP,
        kind: str,
        wl_factory: WorkloadFactory,
    ) -> None:
        collection = _workload_collection(mock_apm, kind)
        wl = wl_factory()
        version = make_workload_version()
        collection.get.return_value = wl
        collection.get_version.return_value = version

        result = await call_tool(
            admin_server, "get_workload_version", mock_ctx,
            workload=workload_key(wl), version_id="ver-001",
        )

        assert result["version_id"] == "ver-001"
        collection.get_version.assert_called_once_with(wl, "ver-001")
        collection.get_latest_version.assert_not_called()

    @pytest.mark.asyncio
    @_each_kind
    async def test_gets_latest_version_when_version_id_omitted(
        self,
        mock_apm: MagicMock,
        mock_ctx: MagicMock,
        admin_server: FastMCP,
        kind: str,
        wl_factory: WorkloadFactory,
    ) -> None:
        collection = _workload_collection(mock_apm, kind)
        wl = wl_factory()
        version = make_workload_version()
        collection.get.return_value = wl
        collection.get_latest_version.return_value = version

        result = await call_tool(admin_server, "get_workload_version", mock_ctx, workload=workload_key(wl))

        assert result["version_id"] == version.version_id
        collection.get_latest_version.assert_called_once_with(wl)
        collection.get_version.assert_not_called()


class TestRetireWorkload:
    @pytest.mark.asyncio
    @_each_kind
    async def test_preview_then_execute(
        self,
        mock_apm: MagicMock,
        mock_ctx: MagicMock,
        admin_server: FastMCP,
        kind: str,
        wl_factory: WorkloadFactory,
        audit_log: Path,
    ) -> None:
        collection = _workload_collection(mock_apm, kind)
        wl = wl_factory()
        plan = make_retirement_plan(plan_id="ret-001")
        collection.get.return_value = wl
        mock_apm.retirement_plans.get.return_value = plan
        collection.retire.return_value = None

        await assert_destructive_preview_then_execute(
            admin_server,
            mock_ctx,
            "retire_workload",
            {"workload": workload_key(wl), "retirement_plan_id": "ret-001"},
            collection.retire,
            expected_target={
                "name": wl.name, "category": kind, "workload_type": wl.workload_type.value,
                "workload_id": wl.workload_id, "namespace": "default",
                "retirement_plan_name": plan.name, "retirement_plan_id": "ret-001",
            },
        )

        collection.retire.assert_called_once_with(wl, plan)
        mock_apm.retirement_plans.get.assert_called_with("ret-001")
        assert audit_entries(audit_log)[0]["params"] == {
            "workload": workload_key(wl), "retirement_plan_id": "ret-001", "confirm": True,
        }

    @pytest.mark.asyncio
    async def test_unknown_retirement_plan_fails_at_the_preview(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        wl = make_machine_workload()
        mock_apm.machine.workloads.get.return_value = wl
        mock_apm.retirement_plans.get.side_effect = ResourceNotFoundError("not found", "RetirementPlan", "ret-missing")

        error = await tool_error(
            admin_server, "retire_workload", mock_ctx,
            workload=workload_key(wl), retirement_plan_id="ret-missing",
        )

        assert (error["error"], error["resource_id"]) == ("not_found", "ret-missing")


    @pytest.mark.asyncio
    @pytest.mark.parametrize("confirm", [False, True], ids=["preview", "confirmed"])
    @_each_kind
    async def test_retired_workload_is_refused(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path,
        kind: str, wl_factory: WorkloadFactory, confirm: bool,
    ) -> None:
        collection = _workload_collection(mock_apm, kind)
        wl = wl_factory(is_retired=True)
        collection.get.return_value = wl
        mock_apm.retirement_plans.get.return_value = make_retirement_plan(plan_id="ret-001")

        error = await tool_error(
            admin_server, "retire_workload", mock_ctx,
            workload=workload_key(wl), retirement_plan_id="ret-001", confirm=confirm,
        )

        assert error == {
            "error": "invalid_operation", "message": f"Workload '{wl.name}' is already retired.",
            "resource_type": "Workload", "resource_id": wl.workload_id,
        }
        collection.retire.assert_not_called()
        outcomes = [entry["outcome"] for entry in audit_entries(audit_log)] if audit_log.exists() else []
        assert outcomes == (["error: InvalidOperationError"] if confirm else [])


class TestDeleteWorkload:
    @pytest.mark.asyncio
    @_each_kind
    async def test_preview_then_execute(
        self,
        mock_apm: MagicMock,
        mock_ctx: MagicMock,
        admin_server: FastMCP,
        kind: str,
        wl_factory: WorkloadFactory,
    ) -> None:
        collection = _workload_collection(mock_apm, kind)
        wl = wl_factory()
        collection.get.return_value = wl

        await assert_destructive_preview_then_execute(
            admin_server,
            mock_ctx,
            "delete_workload",
            {"workload": workload_key(wl)},
            collection.delete,
            expected_target={
                "name": wl.name, "category": kind, "workload_type": wl.workload_type.value,
                "workload_id": wl.workload_id, "namespace": "default",
            },
        )

        collection.delete.assert_called_once_with(wl)


_SAAS_SCOPES = {
    "m365": {"tenant_id": "tenant-001", "workload_type": "exchange"},
    "gws": {"domain": "gwsdemo.example.com", "workload_type": "mail"},
}


@pytest.mark.parametrize(("kind", "owner", "lookup"), [
    ("m365", "tenant-001", "get_m365_tenant"), ("gws", "gwsdemo.example.com", "get_gws_domain"),
], ids=["m365", "gws"])
class TestListOfATenantOrDomain:
    @pytest.mark.asyncio
    async def test_unknown_owner_is_not_found(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, kind: str, owner: str, lookup: str
    ) -> None:
        _workload_collection(mock_apm, kind).list.return_value = ([], 0)
        getattr(mock_apm.saas, lookup).side_effect = ResourceNotFoundError("not found", "Owner", owner)

        error = await tool_error(admin_server, f"list_{kind}_workloads", mock_ctx, **_SAAS_SCOPES[kind])

        assert (error["error"], error["resource_type"], error["resource_id"]) == ("not_found", "Owner", owner)
        getattr(mock_apm.saas, lookup).assert_called_once_with(owner)

    @pytest.mark.asyncio
    async def test_known_owner_without_workloads_gives_an_empty_list(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, kind: str, owner: str, lookup: str
    ) -> None:
        _workload_collection(mock_apm, kind).list.return_value = ([], 0)

        result = await call_tool(admin_server, f"list_{kind}_workloads", mock_ctx, **_SAAS_SCOPES[kind])

        assert result == {"items": [], "total": 0}

    @pytest.mark.asyncio
    async def test_failed_lookup_of_the_owner_leaves_the_empty_list(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, kind: str, owner: str, lookup: str
    ) -> None:
        _workload_collection(mock_apm, kind).list.return_value = ([], 0)
        getattr(mock_apm.saas, lookup).side_effect = ConnectionTimeoutError("timed out")

        result = await call_tool(admin_server, f"list_{kind}_workloads", mock_ctx, **_SAAS_SCOPES[kind])

        assert result == {"items": [], "total": 0}

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("listed", "offset"), [(True, 0), (False, 100)], ids=["found", "past-the-end"])
    async def test_owner_is_looked_up_only_for_an_empty_first_page(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, kind: str, owner: str, lookup: str,
        listed: bool, offset: int,
    ) -> None:
        wl = make_m365_workload() if kind == "m365" else make_gws_workload()
        _workload_collection(mock_apm, kind).list.return_value = ([wl] if listed else [], 1)

        await call_tool(admin_server, f"list_{kind}_workloads", mock_ctx, **_SAAS_SCOPES[kind], offset=offset)

        getattr(mock_apm.saas, lookup).assert_not_called()

    @pytest.mark.asyncio
    async def test_workload_type_is_required(
        self, mock_apm: MagicMock, client_server: Callable[[str], FastMCP], kind: str, owner: str, lookup: str
    ) -> None:
        scope = {name: value for name, value in _SAAS_SCOPES[kind].items() if name != "workload_type"}

        error = await client_error(client_server("readonly"), f"list_{kind}_workloads", scope)

        assert (error["error"], error["argument"]) == ("invalid_argument", "workload_type")
        assert mock_apm.mock_calls == []


class TestListAndGetCarryTheKey:
    @pytest.mark.asyncio
    @_each_kind
    async def test_list_items(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, kind: str, wl_factory: WorkloadFactory
    ) -> None:
        wl = wl_factory()
        _workload_collection(mock_apm, kind).list.return_value = ([wl], 1)
        scope = {"machine": {}, **_SAAS_SCOPES}[kind]

        result = await call_tool(admin_server, f"list_{kind}_workloads", mock_ctx, **scope)

        [item] = result["items"]
        assert next(iter(item)) == "key"
        assert item == {"key": workload_key(wl), **wl.to_dict()}

    @pytest.mark.asyncio
    @_each_kind
    async def test_get(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, kind: str, wl_factory: WorkloadFactory
    ) -> None:
        wl = wl_factory(is_retired=True)
        _workload_collection(mock_apm, kind).get.return_value = wl

        result = await call_tool(admin_server, "get_workload", mock_ctx, workload=workload_key(wl))

        assert next(iter(result)) == "key"
        assert result == {"key": workload_key(wl), **wl.to_dict()}


# tool: (arguments beside the key, SDK method that receives the workload or its version,
#        what the result holds beside {"ok": true, "workload": <key>}; None for a read)
_KEY_TOOLS: dict[str, tuple[dict[str, Any], str, dict[str, Any] | None]] = {
    "get_workload": ({}, "get", None),
    "backup_workload": ({}, "backup_now", {}),
    "cancel_workload_backup": ({}, "cancel_backup", {}),
    "list_workload_versions": ({}, "list_versions", None),
    "get_workload_version": ({"version_id": "ver-001"}, "get_version", None),
    "lock_workload_version": ({"version_id": "ver-001"}, "lock_version", {"version_id": "ver-001", "locked": True}),
    "unlock_workload_version": (
        {"version_id": "ver-001"}, "unlock_version", {"version_id": "ver-001", "locked": False},
    ),
    "change_workload_plan": ({"plan_id": "plan-001"}, "change_plan", {"plan_id": "plan-001"}),
    "retire_workload": (
        {"retirement_plan_id": "ret-001", "confirm": True}, "retire", {"retirement_plan_id": "ret-001"},
    ),
    "delete_workload": ({"confirm": True}, "delete", {}),
}


class TestEveryToolThatTakesAKey:
    def _arrange(self, mock_apm: MagicMock, kind: str, wl: AnyWorkload) -> MagicMock:
        collection = _workload_collection(mock_apm, kind)
        collection.get.return_value = wl
        collection.get_version.return_value = make_workload_version()
        collection.list_versions.return_value = ([make_workload_version()], 1)
        mock_apm.activities.backup.list.return_value = ([make_backup_activity(status=BackupActivityStatus.QUEUING)], 1)
        mock_apm.plans.get.return_value = make_protection_plan()
        mock_apm.retirement_plans.get.return_value = make_retirement_plan()
        return collection

    @pytest.mark.asyncio
    async def test_the_table_is_complete(self, admin_server: FastMCP) -> None:
        any_category = {
            tool.name for tool in await admin_server.list_tools()
            if "oneOf" in tool.parameters["properties"].get("workload", {})
        }
        assert any_category == set(_KEY_TOOLS)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("tool", _KEY_TOOLS)
    @_each_kind
    async def test_acts_on_the_fetched_workload_through_its_own_category(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        kind: str, wl_factory: WorkloadFactory, tool: str,
    ) -> None:
        arguments, method, details = _KEY_TOOLS[tool]
        wl = wl_factory()
        collection = self._arrange(mock_apm, kind, wl)

        result = await call_tool(admin_server, tool, mock_ctx, workload=workload_key(wl), **arguments)

        collection.get.assert_called_once()
        getattr(collection, method).assert_called_once()
        if method in ("lock_version", "unlock_version"):
            collection.get_version.assert_called_once_with(wl, "ver-001")
            getattr(collection, method).assert_called_once_with(collection.get_version.return_value)
        elif method != "get":
            assert getattr(collection, method).call_args.args[0] is wl
        for other, _ in _KINDS:
            if other != kind:
                assert _workload_collection(mock_apm, other).mock_calls == []
        if details is not None:
            assert result == {"ok": True, "workload": workload_key(wl), **details}

    @pytest.mark.asyncio
    @pytest.mark.parametrize("tool", _KEY_TOOLS)
    async def test_unknown_workload_is_not_found_and_nothing_is_done(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path, tool: str
    ) -> None:
        arguments, method, details = _KEY_TOOLS[tool]
        wl = make_machine_workload(workload_id="does-not-exist")
        collection = self._arrange(mock_apm, "machine", wl)
        collection.get.side_effect = ResourceNotFoundError("not found", "MachineWorkload", "does-not-exist")

        error = await tool_error(admin_server, tool, mock_ctx, workload=workload_key(wl), **arguments)

        assert (error["error"], error["resource_type"], error["resource_id"]) == (
            "not_found", "MachineWorkload", "does-not-exist",
        )
        if method != "get":
            getattr(collection, method).assert_not_called()
        if details is None:
            assert not audit_log.exists()
        else:
            [entry] = audit_entries(audit_log)
            assert (entry["tool"], entry["outcome"]) == (tool, "error: ResourceNotFoundError")

    @pytest.mark.asyncio
    @_each_kind
    async def test_audit_record_holds_the_whole_key(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path,
        kind: str, wl_factory: WorkloadFactory,
    ) -> None:
        wl = wl_factory()
        self._arrange(mock_apm, kind, wl)

        await call_tool(admin_server, "backup_workload", mock_ctx, workload=workload_key(wl))

        [entry] = audit_entries(audit_log)
        assert entry["params"] == {"workload": workload_key(wl)}


class TestWorkloadKeySchema:
    """What a real client gets for a key that addresses no workload; no request is made."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("change", "argument"), [
        ({"name": "alice@contoso.com"}, "workload.name"),
        ({"tenant_id": None}, "workload.tenant_id"),
        ({"workload_type": None}, "workload.workload_type"),
        ({"workload_id": ""}, "workload.workload_id"),
        ({"category": "drive"}, "workload"),
        ({"category": None}, "workload"),
    ], ids=["unknown-field", "no-tenant", "no-type", "empty-id", "wrong-category", "no-category"])
    @pytest.mark.parametrize("tool", ["get_workload", "list_backup_activities"])
    async def test_malformed_key_is_named(
        self, mock_apm: MagicMock, client_server: Callable[[str], FastMCP],
        tool: str, change: dict[str, str | None], argument: str,
    ) -> None:
        """None stands for a field that is left out."""
        key = {name: value for name, value in {**workload_key(make_m365_workload()), **change}.items() if value is not None}

        error = await client_error(client_server("admin"), tool, {"workload": key})

        assert (error["error"], error["argument"]) == ("invalid_argument", argument)
        assert error["message"].startswith(f"{argument}: ")
        assert mock_apm.mock_calls == []

    @pytest.mark.asyncio
    async def test_a_whole_listed_workload_is_not_a_key(
        self, mock_apm: MagicMock, client_server: Callable[[str], FastMCP]
    ) -> None:
        wl = make_m365_workload()

        error = await client_error(
            client_server("admin"), "get_workload", {"workload": {"key": workload_key(wl), **wl.to_dict()}},
        )

        assert error["error"] == "invalid_argument"
        assert error["argument"].startswith("workload.")
        assert mock_apm.mock_calls == []

    @pytest.mark.asyncio
    async def test_a_json_encoded_key_is_rejected(
        self, mock_apm: MagicMock, client_server: Callable[[str], FastMCP]
    ) -> None:
        key = json.dumps(workload_key(make_machine_workload()))

        error = await client_error(client_server("admin"), "get_workload", {"workload": key})

        assert (error["error"], error["argument"]) == ("invalid_argument", "workload")
        assert mock_apm.mock_calls == []

    @pytest.mark.asyncio
    async def test_a_key_of_another_category_is_rejected_by_a_machine_tool(
        self, mock_apm: MagicMock, client_server: Callable[[str], FastMCP]
    ) -> None:
        error = await client_error(
            client_server("admin"), "get_machine_sandbox_resources", {"workload": workload_key(make_m365_workload())},
        )

        assert (error["error"], error["argument"]) == ("invalid_argument", "workload.category")
        assert mock_apm.mock_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("tool", "workload"), [
    ("get_machine_sandbox_resources", make_machine_workload()),
    ("list_m365_exports", make_m365_workload()),
    ("get_workload", make_machine_workload()),
    ("get_workload", make_gws_workload()),
    ("list_backup_activities", make_m365_workload()),
], ids=["machine-only", "m365-only", "any-machine", "any-gws", "optional"])
async def test_an_unknown_key_field_named_like_a_category_is_named(
    mock_apm: MagicMock, client_server: Callable[[str], FastMCP], tool: str, workload: Any
) -> None:
    for name in ("machine", "m365", "gws"):
        error = await client_error(
            client_server("admin"), tool, {"workload": {**workload_key(workload), name: 1}},
        )
        assert (error["error"], error["argument"]) == ("invalid_argument", f"workload.{name}")
    assert mock_apm.mock_calls == []
