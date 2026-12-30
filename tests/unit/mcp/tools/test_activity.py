"""Tests for tools/activity.py."""
from __future__ import annotations

import itertools
from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastmcp import FastMCP

from synology_apm.sdk import (
    ActivityWorkloadType,
    APMClient,
    APMError,
    BackupActivityStatus,
    GWSWorkload,
    InvalidOperationError,
    M365Workload,
    MachineWorkload,
    RestoreActivityStatus,
)
from tests.unit.mcp.conftest import (
    assert_destructive_preview_then_execute,
    audit_entries,
    call_tool,
    make_backup_activity,
    make_gws_workload,
    make_m365_workload,
    make_machine_workload,
    make_restore_activity,
    tool_error,
    workload_key,
)
from tests.unit.sandbox_builders import make_sandbox_activity

_FINISHED = {"success", "failed", "partial", "canceled"}


class TestWorkloadFilter:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("kind", ["backup", "restore"])
    @pytest.mark.parametrize(("category", "make"), [
        ("machine", make_machine_workload), ("m365", make_m365_workload), ("gws", make_gws_workload),
    ], ids=["machine", "m365", "gws"])
    async def test_the_workload_is_fetched_by_its_key_and_forwarded(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        kind: str, category: str, make: Callable[[], MachineWorkload | M365Workload | GWSWorkload],
    ) -> None:
        wl = make()
        workloads = getattr(mock_apm, category).workloads
        workloads.get.return_value = wl
        activities = getattr(mock_apm.activities, kind)
        activities.list.return_value = ([], 0)

        await call_tool(admin_server, f"list_{kind}_activities", mock_ctx, workload=workload_key(wl))

        workloads.get.assert_called_once()
        assert workloads.get.call_args.args == (wl.workload_id, wl.namespace)
        assert activities.list.call_args.kwargs["workload"] is wl


class TestListBackupActivities:
    @pytest.mark.asyncio
    async def test_returns_items_and_total(self, mock_apm: MagicMock) -> None:
        from synology_apm.mcp._helpers import list_result

        act = make_backup_activity()
        mock_apm.activities.backup.list.return_value = ([act], 1)

        result = await list_result(
            mock_apm.activities.backup.list(limit=100),
            lambda x: x.to_dict(),
        )
        assert result["total"] == 1
        assert result["items"][0]["activity_id"] == "act-001"
        assert result["items"][0]["status"] == "success"

    @pytest.mark.asyncio
    async def test_empty_list(self, mock_apm: MagicMock) -> None:
        from synology_apm.mcp._helpers import list_result

        mock_apm.activities.backup.list.return_value = ([], 0)

        result = await list_result(mock_apm.activities.backup.list(), lambda x: x.to_dict())
        assert result["total"] == 0
        assert result["items"] == []

    @pytest.mark.asyncio
    async def test_namespaces_forwarded_as_list(self, mock_apm: MagicMock, mock_ctx: MagicMock) -> None:
        from synology_apm.mcp._server import create_server

        mock_apm.activities.backup.list.return_value = ([], 0)

        server = create_server(mode="admin")
        await call_tool(server, "list_backup_activities", mock_ctx, namespaces=["default", "secondary"])

        _, kwargs = mock_apm.activities.backup.list.call_args
        assert kwargs["namespace"] == ["default", "secondary"]
        assert kwargs["workload"] is None

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("filters", "argument"), [
        ({"machine_types": ["vm"], "m365_types": ["exchange"]}, "m365_types"),
        ({"machine_types": ["vm"], "gws_types": ["mail"]}, "gws_types"),
        ({"m365_types": ["exchange"], "gws_types": ["mail"]}, "gws_types"),
    ], ids=["machine-m365", "machine-gws", "m365-gws"])
    async def test_type_filters_are_mutually_exclusive(
        self, mock_ctx: MagicMock, admin_server: FastMCP, filters: dict[str, list[str]], argument: str
    ) -> None:
        error = await tool_error(admin_server, "list_backup_activities", mock_ctx, **filters)

        assert (error["error"], error["argument"]) == ("invalid_argument", argument)
        assert "mutually exclusive" in error["message"]

    @pytest.mark.asyncio
    async def test_gws_types_forwarded(self, mock_apm: MagicMock, mock_ctx: MagicMock) -> None:
        from synology_apm.mcp._server import create_server

        mock_apm.activities.backup.list.return_value = ([], 0)

        server = create_server(mode="admin")
        await call_tool(server, "list_backup_activities", mock_ctx, gws_types=["mail", "shared_drive"])

        _, kwargs = mock_apm.activities.backup.list.call_args
        from synology_apm.sdk import GWSWorkloadType
        assert kwargs["gws_types"] == [GWSWorkloadType.MAIL, GWSWorkloadType.SHARED_DRIVE]


class TestGetBackupActivity:
    @pytest.mark.asyncio
    async def test_returns_activity_dict(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        from tests.unit.mcp.conftest import call_tool

        act = make_backup_activity()
        mock_apm.activities.backup.get.return_value = act

        result = await call_tool(admin_server, "get_backup_activity", mock_ctx, activity_id="act-001")
        assert result["activity_id"] == "act-001"
        assert result["workload_name"] == "vm-web-01"
        mock_apm.activities.backup.get.assert_called_once_with("act-001")


class TestCancelBackupActivity:
    @pytest.mark.asyncio
    async def test_calls_cancel_and_returns_ok(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        from tests.unit.mcp.conftest import call_tool

        act = make_backup_activity(status=BackupActivityStatus.BACKING_UP, finished_at=None)
        mock_apm.activities.backup.get.return_value = act
        mock_apm.activities.backup.cancel.return_value = None

        result = await call_tool(admin_server, "cancel_backup_activity", mock_ctx, activity_id="act-001")
        assert result["ok"] is True
        mock_apm.activities.backup.get.assert_called_once_with("act-001", include_logs=False)
        mock_apm.activities.backup.cancel.assert_called_once_with(act)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", BackupActivityStatus, ids=lambda status: status.value)
    async def test_only_a_finished_activity_is_refused(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, status: BackupActivityStatus
    ) -> None:
        """finished_at does not tell: APM also reports one for an ongoing activity."""
        mock_apm.activities.backup.get.return_value = make_backup_activity(status=status)

        if status.value not in _FINISHED:
            await call_tool(admin_server, "cancel_backup_activity", mock_ctx, activity_id="act-001")
            mock_apm.activities.backup.cancel.assert_called_once()
            return
        error = await tool_error(admin_server, "cancel_backup_activity", mock_ctx, activity_id="act-001")

        assert (error["error"], error["resource_type"], error["resource_id"]) == (
            "invalid_operation", "BackupActivity", "act-001",
        )
        assert status.value in error["message"]
        mock_apm.activities.backup.cancel.assert_not_called()


class TestListRestoreActivities:
    @pytest.mark.asyncio
    async def test_returns_items_and_total(self, mock_apm: MagicMock) -> None:
        from synology_apm.mcp._helpers import list_result

        act = make_restore_activity()
        mock_apm.activities.restore.list.return_value = ([act], 1)

        result = await list_result(
            mock_apm.activities.restore.list(limit=100),
            lambda x: x.to_dict(),
        )
        assert result["total"] == 1
        assert result["items"][0]["activity_id"] == "rst-001"
        assert result["items"][0]["status"] == "success"

    @pytest.mark.asyncio
    async def test_workload_scoping_omitted_forwards_none(self, mock_apm: MagicMock, mock_ctx: MagicMock) -> None:
        from synology_apm.mcp._server import create_server

        mock_apm.activities.restore.list.return_value = ([], 0)

        server = create_server(mode="admin")
        await call_tool(server, "list_restore_activities", mock_ctx)

        mock_apm.machine.workloads.get.assert_not_called()
        _, kwargs = mock_apm.activities.restore.list.call_args
        assert kwargs["workload"] is None


class TestGetRestoreActivity:
    @pytest.mark.asyncio
    async def test_returns_activity_dict(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        from tests.unit.mcp.conftest import call_tool

        act = make_restore_activity()
        mock_apm.activities.restore.get.return_value = act

        result = await call_tool(admin_server, "get_restore_activity", mock_ctx, activity_id="rst-001")
        assert result["activity_id"] == "rst-001"
        assert result["workload_name"] == "vm-web-01"
        mock_apm.activities.restore.get.assert_called_once_with("rst-001", include_logs=True)

    @pytest.mark.asyncio
    async def test_include_logs_false_is_forwarded(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
    ) -> None:
        from tests.unit.mcp.conftest import call_tool

        mock_apm.activities.restore.get.return_value = make_restore_activity()

        result = await call_tool(
            admin_server, "get_restore_activity", mock_ctx, activity_id="rst-001", include_logs=False,
        )

        mock_apm.activities.restore.get.assert_called_once_with("rst-001", include_logs=False)
        assert result["activity_id"] == "rst-001"


class TestListRestoreActivitiesSandboxReady:
    @pytest.mark.asyncio
    async def test_sandbox_ready_status_forwarded(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
    ) -> None:
        from synology_apm.sdk import RestoreActivityStatus

        mock_apm.activities.restore.list.return_value = ([], 0)
        await call_tool(admin_server, "list_restore_activities", mock_ctx, status=["sandbox_ready"])
        _, kwargs = mock_apm.activities.restore.list.call_args
        assert kwargs["status"] == [RestoreActivityStatus.SANDBOX_READY]

    @pytest.mark.asyncio
    async def test_rejects_the_status_combinations_the_sdk_rejects_in_its_own_terms(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
    ) -> None:
        mock_apm.activities.restore.list.return_value = ([], 0)
        sdk = APMClient("apm.corp.com", "admin", "secret").activities.restore  # not connected
        rejected = 0
        for size in (1, 2, 3):
            for combination in itertools.combinations(RestoreActivityStatus, size):
                status = [member.value for member in combination]
                try:
                    await sdk.list(status=list(combination))
                except APMError:
                    await call_tool(admin_server, "list_restore_activities", mock_ctx, status=status)
                    continue
                except ValueError:
                    rejected += 1
                mock_apm.reset_mock()
                error = await tool_error(
                    admin_server, "list_restore_activities", mock_ctx, status=status,
                    workload=workload_key(make_machine_workload()),
                )
                assert (error["error"], error["argument"]) == ("invalid_argument", "status")
                assert "ready_for_migrate" in error["message"]
                assert "restore_types" not in error["message"]
                mock_apm.machine.workloads.get.assert_not_called()
                mock_apm.activities.restore.list.assert_not_called()

        assert rejected > 0


class TestCancelRestoreActivity:
    @pytest.mark.asyncio
    async def test_preview_then_execute(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path
    ) -> None:
        sandbox = make_sandbox_activity()
        mock_apm.activities.restore.get.return_value = sandbox

        await assert_destructive_preview_then_execute(
            admin_server, mock_ctx, "cancel_restore_activity", {"activity_id": "rst-uid-001"},
            mock_apm.activities.restore.cancel,
            expected_target={
                "activity_id": "rst-uid-001", "status": "sandbox_ready",
                "restore_type": "instant_sandbox", "restore_destination": "drill-01",
                "workload_name": "prod-server-01", "workload_id": sandbox.workload_id,
                "workload_namespace": sandbox.workload_namespace,
            },
        )

        mock_apm.activities.restore.cancel.assert_called_once_with(sandbox)
        mock_apm.activities.restore.get.assert_called_with("rst-uid-001", include_logs=False)
        assert audit_entries(audit_log)[0]["params"] == {"activity_id": "rst-uid-001", "confirm": True}

    @pytest.mark.asyncio
    async def test_is_marked_destructive_and_warns_about_the_sandbox(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        mock_apm.activities.restore.get.return_value = make_sandbox_activity()

        preview = await call_tool(admin_server, "cancel_restore_activity", mock_ctx, activity_id="rst-uid-001")
        tool = await admin_server.get_tool("cancel_restore_activity")

        assert "sandbox" in preview["warning"]
        assert "deleted" in preview["warning"]
        assert tool is not None
        assert tool.annotations is not None
        assert tool.annotations.destructive_hint is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize("confirm", [False, True], ids=["preview", "confirm"])
    @pytest.mark.parametrize("status", RestoreActivityStatus, ids=lambda status: status.value)
    async def test_only_a_finished_activity_is_refused(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        status: RestoreActivityStatus, confirm: bool,
    ) -> None:
        """finished_at does not tell: APM also reports one for a sandbox that is ready."""
        mock_apm.activities.restore.get.return_value = make_restore_activity(status=status)
        arguments = {"activity_id": "rst-001", "confirm": confirm}

        if status.value not in _FINISHED:
            await call_tool(admin_server, "cancel_restore_activity", mock_ctx, **arguments)
            assert mock_apm.activities.restore.cancel.call_count == int(confirm)
            return
        error = await tool_error(admin_server, "cancel_restore_activity", mock_ctx, **arguments)

        assert (error["error"], error["resource_type"], error["resource_id"]) == (
            "invalid_operation", "RestoreActivity", "rst-001",
        )
        assert status.value in error["message"]
        mock_apm.activities.restore.cancel.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("workload_type", ActivityWorkloadType, ids=lambda kind: kind.value)
    async def test_preview_refuses_the_workload_types_the_sdk_cannot_cancel(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, workload_type: ActivityWorkloadType
    ) -> None:
        activity = make_sandbox_activity(workload_type=workload_type)
        mock_apm.activities.restore.get.return_value = activity
        # A client that is not connected refuses the activity before it finds that out.
        with pytest.raises(APMError) as exc_info:
            await APMClient("apm.corp.com", "admin", "secret").activities.restore.cancel(activity)

        if not isinstance(exc_info.value, InvalidOperationError):
            preview = await call_tool(admin_server, "cancel_restore_activity", mock_ctx, activity_id="rst-uid-001")
            assert preview["preview"] is True
            return
        errors = [
            await tool_error(admin_server, "cancel_restore_activity", mock_ctx, activity_id="rst-uid-001", confirm=confirm)
            for confirm in (False, True)
        ]
        assert errors[0] == errors[1]
        assert (errors[0]["error"], errors[0]["resource_type"], errors[0]["resource_id"]) == (
            "invalid_operation", exc_info.value.resource_type, exc_info.value.resource_id,
        )
        mock_apm.activities.restore.cancel.assert_not_called()


class TestLimitValidation:
    @pytest.mark.asyncio
    async def test_large_limit_is_accepted_and_forwarded(self, mock_apm: MagicMock, mock_ctx: MagicMock) -> None:
        """A large limit is not rejected (no upper bound) and is forwarded to the SDK
        call unchanged -- exercised through the real tool body via call_tool(), since
        real dispatch through admin_server would need a live APM connection to reach
        the tool body once validation passes."""
        from synology_apm.mcp._server import create_server

        mock_apm.activities.backup.list.return_value = ([], 0)

        server = create_server(mode="admin")
        await call_tool(server, "list_backup_activities", mock_ctx, limit=10_000)

        _, kwargs = mock_apm.activities.backup.list.call_args
        assert kwargs["limit"] == 10_000
