"""Tests for tools/machine.py."""
from __future__ import annotations

import dataclasses
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastmcp import FastMCP

from synology_apm.sdk import (
    FileServerAddRequest,
    FileServerConfig,
    FileServerPathSelector,
    FileServerType,
    FileServerUpdateRequest,
    MachineWorkload,
    MachineWorkloadType,
)
from tests.unit.factories import make_file_server_config, make_retirement_plan
from tests.unit.mcp.conftest import (
    audit_entries,
    call_tool,
    client_error,
    make_machine_workload,
    make_protection_plan,
    make_workload_version,
    tool_error,
    workload_key,
)


class TestListMachineWorkloads:
    @pytest.mark.asyncio
    async def test_returns_items_and_total(self, mock_apm: MagicMock) -> None:
        from synology_apm.mcp._helpers import list_result

        wl = make_machine_workload()
        mock_apm.machine.workloads.list.return_value = ([wl], 1)

        result = await list_result(
            mock_apm.machine.workloads.list(limit=100),
            lambda x: x.to_dict(),
        )
        assert result["total"] == 1
        assert result["items"][0]["name"] == "vm-web-01"
        # The HypervisorType value, not the raw API string.
        assert result["items"][0]["inventory_type"] == "vsphere_esxi"

    @pytest.mark.asyncio
    async def test_plan_ids_resolves_protection_plan_and_forwards_filter(self, mock_apm: MagicMock, mock_ctx: MagicMock) -> None:
        from synology_apm.mcp._server import create_server

        plan = make_protection_plan(plan_id="plan-001")
        mock_apm.plans.get.return_value = plan
        mock_apm.machine.workloads.list.return_value = ([], 0)

        server = create_server(mode="admin")
        await call_tool(server, "list_machine_workloads", mock_ctx, plan_ids=["plan-001"])

        mock_apm.plans.get.assert_called_once_with("plan-001")
        _, kwargs = mock_apm.machine.workloads.list.call_args
        assert kwargs["plan"] == [plan]

    @pytest.mark.asyncio
    async def test_plan_ids_falls_back_to_retirement_plan_when_not_a_protection_plan(self, mock_apm: MagicMock, mock_ctx: MagicMock) -> None:
        from synology_apm.mcp._server import create_server
        from synology_apm.sdk import ResourceNotFoundError

        ret_plan = make_retirement_plan(plan_id="ret-001")
        mock_apm.plans.get.side_effect = ResourceNotFoundError(
            "not found", resource_type="ProtectionPlan", resource_id="ret-001"
        )
        mock_apm.retirement_plans.get.return_value = ret_plan
        mock_apm.machine.workloads.list.return_value = ([], 0)

        server = create_server(mode="admin")
        await call_tool(server, "list_machine_workloads", mock_ctx, plan_ids=["ret-001"])

        mock_apm.retirement_plans.get.assert_called_once_with("ret-001")
        _, kwargs = mock_apm.machine.workloads.list.call_args
        assert kwargs["plan"] == [ret_plan]

    @pytest.mark.asyncio
    async def test_hypervisor_id_forwarded_to_sdk(self, mock_apm: MagicMock, mock_ctx: MagicMock) -> None:
        from synology_apm.mcp._server import create_server

        mock_apm.machine.workloads.list.return_value = ([], 0)

        server = create_server(mode="admin")
        await call_tool(server, "list_machine_workloads", mock_ctx, hypervisor_id="hyp-001")

        _, kwargs = mock_apm.machine.workloads.list.call_args
        assert kwargs["hypervisor_id"] == "hyp-001"

    @pytest.mark.asyncio
    async def test_namespaces_forwarded_to_sdk_as_list(self, mock_apm: MagicMock, mock_ctx: MagicMock) -> None:
        from synology_apm.mcp._server import create_server

        mock_apm.machine.workloads.list.return_value = ([], 0)

        server = create_server(mode="admin")
        await call_tool(server, "list_machine_workloads", mock_ctx, namespaces=["ns-001", "ns-002"])

        _, kwargs = mock_apm.machine.workloads.list.call_args
        assert kwargs["namespace"] == ["ns-001", "ns-002"]

    @pytest.mark.asyncio
    async def test_plan_ids_and_hypervisor_id_default_to_none(self, mock_apm: MagicMock, mock_ctx: MagicMock) -> None:
        from synology_apm.mcp._server import create_server

        mock_apm.machine.workloads.list.return_value = ([], 0)

        server = create_server(mode="admin")
        await call_tool(server, "list_machine_workloads", mock_ctx)

        mock_apm.plans.get.assert_not_called()
        _, kwargs = mock_apm.machine.workloads.list.call_args
        assert kwargs["plan"] is None
        assert kwargs["hypervisor_id"] is None

    @pytest.mark.asyncio
    async def test_status_forwarded_to_sdk_as_enum_list(self, mock_apm: MagicMock, mock_ctx: MagicMock) -> None:
        from synology_apm.mcp._server import create_server
        from synology_apm.sdk import WorkloadStatus

        mock_apm.machine.workloads.list.return_value = ([], 0)

        server = create_server(mode="admin")
        await call_tool(server, "list_machine_workloads", mock_ctx, status=["failed", "partial"])

        _, kwargs = mock_apm.machine.workloads.list.call_args
        assert kwargs["status"] == [WorkloadStatus.FAILED, WorkloadStatus.PARTIAL]

    @pytest.mark.asyncio
    async def test_verify_status_forwarded_to_sdk_as_enum_list(self, mock_apm: MagicMock, mock_ctx: MagicMock) -> None:
        from synology_apm.mcp._server import create_server
        from synology_apm.sdk import VerifyStatus

        mock_apm.machine.workloads.list.return_value = ([], 0)

        server = create_server(mode="admin")
        await call_tool(server, "list_machine_workloads", mock_ctx, verify_status=["not_enabled"])

        _, kwargs = mock_apm.machine.workloads.list.call_args
        assert kwargs["verify_status"] == [VerifyStatus.NOT_ENABLED]

    @pytest.mark.asyncio
    async def test_status_and_verify_status_default_to_none(self, mock_apm: MagicMock, mock_ctx: MagicMock) -> None:
        from synology_apm.mcp._server import create_server

        mock_apm.machine.workloads.list.return_value = ([], 0)

        server = create_server(mode="admin")
        await call_tool(server, "list_machine_workloads", mock_ctx)

        _, kwargs = mock_apm.machine.workloads.list.call_args
        assert kwargs["status"] is None
        assert kwargs["verify_status"] is None


class TestGetMachineVerificationVideoUrl:
    @pytest.mark.asyncio
    async def test_returns_url_for_resolved_version(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        wl = make_machine_workload()
        version = make_workload_version()
        mock_apm.machine.workloads.get.return_value = wl
        mock_apm.machine.workloads.get_version.return_value = version
        mock_apm.machine.workloads.get_verification_video_url.return_value = "https://example.com/video.mp4"

        result = await call_tool(
            admin_server, "get_machine_verification_video_url", mock_ctx,
            workload=workload_key(wl), version_id="ver-001",
        )

        assert result == {
            "url": "https://example.com/video.mp4", "workload_id": wl.workload_id, "version_id": "ver-001",
        }
        mock_apm.machine.workloads.get_version.assert_called_once_with(wl, "ver-001")
        mock_apm.machine.workloads.get_verification_video_url.assert_called_once_with(wl, version)


class TestUpdateMachineFileServer:
    @staticmethod
    def _current(mock_apm: MagicMock, fs_config: FileServerConfig | None) -> MachineWorkload:
        workload = make_machine_workload(name="nas-01", workload_type=MachineWorkloadType.FS, fs_config=fs_config)
        mock_apm.machine.workloads.get.return_value = workload
        return workload

    @staticmethod
    def _unchanged(**changes: Any) -> FileServerUpdateRequest:
        """The request that repeats the current settings, with these changes."""
        config = make_file_server_config()
        request = FileServerUpdateRequest(
            host_ip=config.host_ip, login_user=config.login_user, login_password=None, host_port=config.host_port,
            enable_vss=config.enable_vss, connection_timeout_seconds=config.connection_timeout_seconds,
            selectors=config.selectors,
        )
        return dataclasses.replace(request, **changes)

    @pytest.mark.asyncio
    async def test_a_blank_password_is_rejected(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        workload = self._current(mock_apm, make_file_server_config())

        error = await tool_error(
            admin_server, "update_machine_file_server", mock_ctx,
            workload=workload_key(workload), fs_config={"login_password": " \t"},
        )

        assert error == {
            "error": "invalid_argument", "argument": "fs_config.login_password",
            "message": "login_password cannot be blank. Omit it to keep the stored password.",
        }
        mock_apm.machine.workloads.update_file_server.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("given", "changed"), [
        ({"host_ip": "192.0.2.51"}, {"host_ip": "192.0.2.51"}),
        ({"login_user": "backup"}, {"login_user": "backup"}),
        ({"login_password": "new-password"}, {"login_password": "new-password"}),
        ({"enable_vss": False}, {"enable_vss": False}),
        (
            {"selectors": [{"path": "share1"}, {"path": "share3", "excluded_paths": ["old", "tmp"]}]},
            {"selectors": (FileServerPathSelector("share1"), FileServerPathSelector("share3", ("old", "tmp")))},
        ),
        (make_file_server_config().to_dict(), {}),
        ({**make_file_server_config().to_dict(), "host_port": 445}, {"host_port": 445}),
    ], ids=["host", "user", "password", "vss", "scope", "get-result", "edited-get-result"])
    async def test_only_the_given_fields_change(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        given: dict[str, Any], changed: dict[str, Any],
    ) -> None:
        """An omitted field, the backup scope and the stored password included, keeps its current value."""
        workload = self._current(mock_apm, make_file_server_config())

        result = await call_tool(
            admin_server, "update_machine_file_server", mock_ctx, workload=workload_key(workload), fs_config=given,
        )

        assert result == {"ok": True, "workload": workload_key(workload)}
        mock_apm.machine.workloads.update_file_server.assert_called_once_with(workload, self._unchanged(**changed))

    @pytest.mark.asyncio
    async def test_audit_log_records_workload_and_host_ip(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path
    ) -> None:
        workload = self._current(mock_apm, make_file_server_config())

        await call_tool(
            admin_server, "update_machine_file_server", mock_ctx, workload=workload_key(workload),
            fs_config={"host_ip": "192.0.2.51", "login_password": "hidden"},
        )

        (entry,) = audit_entries(audit_log)
        assert (entry["tool"], entry["outcome"]) == ("update_machine_file_server", "ok")
        assert entry["params"] == {"workload": workload_key(workload), "fs_config": {"host_ip": "192.0.2.51"}}
        assert "hidden" not in audit_log.read_text()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given", [{}, {"server_type": "smb"}], ids=["empty", "fixed"])
    async def test_no_field_to_change_is_rejected_before_any_request(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, given: dict[str, str]
    ) -> None:
        error = await tool_error(
            admin_server, "update_machine_file_server", mock_ctx,
            workload=workload_key(make_machine_workload()), fs_config=given,
        )

        assert error == {
            "error": "invalid_argument", "argument": "fs_config", "message": "No field to change was given.",
        }
        assert mock_apm.mock_calls == []

    @pytest.mark.asyncio
    async def test_the_server_type_cannot_change(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        workload = self._current(mock_apm, make_file_server_config())

        error = await tool_error(
            admin_server, "update_machine_file_server", mock_ctx, workload=workload_key(workload),
            fs_config={"server_type": "nas", "host_ip": "192.0.2.51"},
        )

        assert error == {
            "error": "invalid_argument", "argument": "fs_config.server_type",
            "message": "fs_config.server_type is fixed when the file server is created and cannot be changed.",
        }
        mock_apm.machine.workloads.update_file_server.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_file_server_of_an_unrecognised_type_can_be_updated(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        config = make_file_server_config(server_type=FileServerType.UNKNOWN)
        workload = self._current(mock_apm, config)

        await call_tool(
            admin_server, "update_machine_file_server", mock_ctx, workload=workload_key(workload),
            fs_config={**config.to_dict(), "host_ip": "192.0.2.51"},
        )

        mock_apm.machine.workloads.update_file_server.assert_called_once_with(
            workload, self._unchanged(host_ip="192.0.2.51"),
        )

    @pytest.mark.asyncio
    async def test_a_workload_that_is_not_a_file_server_is_rejected(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        workload = self._current(mock_apm, None)

        error = await tool_error(
            admin_server, "update_machine_file_server", mock_ctx,
            workload=workload_key(workload), fs_config={"host_ip": "192.0.2.51"},
        )

        assert (error["error"], error["message"]) == ("invalid_operation", "Workload 'nas-01' is not a file server.")
        assert (error["resource_type"], error["resource_id"]) == ("MachineWorkload", workload.workload_id)
        mock_apm.machine.workloads.update_file_server.assert_not_called()


_NEW_FILE_SERVER = {
    "host_ip": "192.0.2.1", "server_type": "smb", "login_user": "admin", "login_password": "secret",
}


class TestAddMachineFileServer:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(("given", "selectors"), [
        ({}, (FileServerPathSelector(path=""),)),
        (
            {"selectors": [{"path": "share1"}, {"path": "share2", "excluded_paths": ["tmp"]}]},
            (FileServerPathSelector(path="share1"), FileServerPathSelector(path="share2", excluded_paths=("tmp",))),
        ),
    ], ids=["default", "two-paths"])
    async def test_adds_the_file_server_with_its_scope(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        given: dict[str, Any], selectors: tuple[FileServerPathSelector, ...],
    ) -> None:
        result = await call_tool(
            admin_server, "add_machine_file_server", mock_ctx, namespace="default", plan_id="plan-001",
            fs_config={**_NEW_FILE_SERVER, **given}, trigger_backup=True,
        )

        assert result == {"ok": True}
        mock_apm.machine.workloads.add_file_server.assert_called_once_with(FileServerAddRequest(
            namespace="default", plan_id="plan-001", host_ip="192.0.2.1", server_type=FileServerType.SMB,
            login_user="admin", login_password="secret", trigger_backup=True, selectors=selectors,
        ))

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("given", "argument", "message"), [
        ({"server_type": "unknown"}, "fs_config.server_type",
         "unknown is reported for a type this server does not recognise. Choose one of: smb, nas, nutanix, netapp."),
        ({"login_password": ""}, "fs_config.login_password",
         "login_password is required when a file server is added."),
        ({"login_password": " \t"}, "fs_config.login_password",
         "login_password is required when a file server is added."),
    ], ids=["unknown-type", "no-password", "blank-password"])
    async def test_a_file_server_that_cannot_be_added_is_rejected_before_any_request(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        given: dict[str, str], argument: str, message: str,
    ) -> None:
        error = await tool_error(
            admin_server, "add_machine_file_server", mock_ctx, namespace="default", plan_id="plan-001",
            fs_config={**_NEW_FILE_SERVER, **given},
        )

        assert error == {"error": "invalid_argument", "argument": argument, "message": message}
        assert mock_apm.mock_calls == []

    @pytest.mark.asyncio
    async def test_audit_log_identifies_the_file_server_without_its_password(
        self, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path
    ) -> None:
        await call_tool(
            admin_server, "add_machine_file_server", mock_ctx, namespace="default", plan_id="plan-001",
            fs_config={**_NEW_FILE_SERVER, "login_password": "hidden"},
        )

        (entry,) = audit_entries(audit_log)
        assert entry["params"] == {
            "namespace": "default", "plan_id": "plan-001", "fs_config": {"host_ip": "192.0.2.1"},
        }
        assert "hidden" not in audit_log.read_text()


@pytest.mark.asyncio
@pytest.mark.parametrize(("tool", "address"), [
    ("add_machine_file_server", {"namespace": "default", "plan_id": "plan-001"}),
    ("update_machine_file_server", {"workload": workload_key(make_machine_workload())}),
], ids=["add", "update"])
@pytest.mark.parametrize(("given", "argument"), [
    ({"path": "/data"}, "fs_config.path"),
    ({"selectors": []}, "fs_config.selectors"),
    ({"selectors": [{"excluded_paths": ["tmp"]}]}, "fs_config.selectors[0].path"),
    ({"host_port": 0}, "fs_config.host_port"),
    ({"connection_timeout_seconds": 0}, "fs_config.connection_timeout_seconds"),
], ids=["path", "no-selectors", "selector-without-path", "port", "timeout"])
async def test_file_server_settings_outside_the_schema_are_named(
    mock_apm: MagicMock, client_server: Callable[[str], FastMCP],
    tool: str, address: dict[str, Any], given: dict[str, Any], argument: str,
) -> None:
    error = await client_error(client_server("admin"), tool, {**address, "fs_config": {**_NEW_FILE_SERVER, **given}})

    assert (error["error"], error["argument"]) == ("invalid_argument", argument)
    assert mock_apm.mock_calls == []
