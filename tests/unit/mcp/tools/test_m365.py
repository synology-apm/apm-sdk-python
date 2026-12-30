"""Tests for tools/m365.py: tenant lookup, mailbox exports, auto-backup rules, collaboration settings."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastmcp import FastMCP

from synology_apm.sdk import (
    ConnectionTimeoutError,
    LocationInfo,
    M365CollabServiceSetting,
    M365ExportStartResult,
    M365ExportStatus,
    M365Workload,
    M365WorkloadType,
    ResourceNotFoundError,
    ResourceNotReadyError,
    VersionLocation,
    WorkloadVersion,
)
from tests.unit.factories import make_m365_auto_backup_rule, make_m365_rule_list, make_m365_tenant_info
from tests.unit.mcp.conftest import (
    assert_destructive_preview_then_execute,
    audit_entries,
    call_tool,
    make_export_activity,
    make_m365_workload,
    make_protection_plan,
    make_workload_version,
    tool_error,
    workload_key,
)


def _make_start_result(
    workload: M365Workload, version: WorkloadVersion, *, ready_to_download: bool = True
) -> M365ExportStartResult:
    server = LocationInfo(
        is_remote_storage=False, identifier="srv-001", name="apm-server-01", endpoint="192.0.2.1", vault=None,
    )
    return M365ExportStartResult(
        execution_id="exec-001", ready_to_download=ready_to_download, export_name="mailbox.pst",
        location=VersionLocation(namespace="default", location_info=server, location_id="loc-002", connection_id=None),
        workload=workload, version=version,
    )


class TestListSaasApplications:
    @pytest.mark.asyncio
    async def test_returns_items_and_total(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        tenant = make_m365_tenant_info()
        mock_apm.saas.list.return_value = ([tenant], 1)

        result = await call_tool(admin_server, "list_saas_applications", mock_ctx)

        assert result["total"] == 1
        assert result["items"][0]["name"] == "Contoso"
        _, kwargs = mock_apm.saas.list.call_args
        assert kwargs["limit"] == 100
        assert kwargs["offset"] == 0

    @pytest.mark.asyncio
    async def test_passes_keyword_filter(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        mock_apm.saas.list.return_value = ([], 0)

        await call_tool(admin_server, "list_saas_applications", mock_ctx, keyword="contoso")

        _, kwargs = mock_apm.saas.list.call_args
        assert kwargs["keyword"] == "contoso"


class TestGetM365Tenant:
    @pytest.mark.asyncio
    async def test_returns_tenant_dict(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        tenant = make_m365_tenant_info()
        mock_apm.saas.get_m365_tenant.return_value = tenant

        result = await call_tool(admin_server, "get_m365_tenant", mock_ctx, tenant_id="tenant-001")

        assert result["tenant_id"] == "tenant-001"
        assert result["name"] == "Contoso"
        mock_apm.saas.get_m365_tenant.assert_called_once_with("tenant-001")


class TestListM365Workloads:
    @pytest.mark.asyncio
    async def test_returns_items_and_total(self, mock_apm: MagicMock) -> None:
        from synology_apm.mcp._helpers import list_result

        wl = make_m365_workload()
        mock_apm.m365.workloads.list.return_value = ([wl], 1)

        result = await list_result(
            mock_apm.m365.workloads.list(tenant_id="tenant-001", workload_type=M365WorkloadType.EXCHANGE, limit=100),
            lambda x: x.to_dict(),
        )
        assert result["total"] == 1
        assert result["items"][0]["name"] == "alice@contoso.com"
        assert result["items"][0]["workload_type"] == "exchange"

    @pytest.mark.asyncio
    async def test_plan_ids_resolves_and_forwards_plan_filter(self, mock_apm: MagicMock, mock_ctx: MagicMock) -> None:
        from synology_apm.mcp._server import create_server

        plan = make_protection_plan(plan_id="plan-001")
        mock_apm.plans.get.return_value = plan
        mock_apm.m365.workloads.list.return_value = ([], 0)

        server = create_server(mode="admin")
        await call_tool(server, "list_m365_workloads", mock_ctx, tenant_id="tenant-001", workload_type="exchange", plan_ids=["plan-001"])

        mock_apm.plans.get.assert_called_once_with("plan-001")
        _, kwargs = mock_apm.m365.workloads.list.call_args
        assert kwargs["plan"] == [plan]

    @pytest.mark.asyncio
    async def test_plan_ids_omitted_forwards_none(self, mock_apm: MagicMock, mock_ctx: MagicMock) -> None:
        from synology_apm.mcp._server import create_server

        mock_apm.m365.workloads.list.return_value = ([], 0)

        server = create_server(mode="admin")
        await call_tool(server, "list_m365_workloads", mock_ctx, tenant_id="tenant-001", workload_type="exchange")

        mock_apm.plans.get.assert_not_called()
        _, kwargs = mock_apm.m365.workloads.list.call_args
        assert kwargs["plan"] is None

    @pytest.mark.asyncio
    async def test_namespaces_forwarded_to_sdk_as_list(self, mock_apm: MagicMock, mock_ctx: MagicMock) -> None:
        from synology_apm.mcp._server import create_server

        mock_apm.m365.workloads.list.return_value = ([], 0)

        server = create_server(mode="admin")
        await call_tool(
            server, "list_m365_workloads", mock_ctx, tenant_id="tenant-001", workload_type="exchange", namespaces=["ns-001", "ns-002"]
        )

        _, kwargs = mock_apm.m365.workloads.list.call_args
        assert kwargs["namespace"] == ["ns-001", "ns-002"]

    @pytest.mark.asyncio
    async def test_status_forwarded_to_sdk_as_enum_list(self, mock_apm: MagicMock, mock_ctx: MagicMock) -> None:
        from synology_apm.mcp._server import create_server
        from synology_apm.sdk import WorkloadStatus

        mock_apm.m365.workloads.list.return_value = ([], 0)

        server = create_server(mode="admin")
        await call_tool(server, "list_m365_workloads", mock_ctx, tenant_id="tenant-001", workload_type="exchange", status=["failed", "partial"])

        _, kwargs = mock_apm.m365.workloads.list.call_args
        assert kwargs["status"] == [WorkloadStatus.FAILED, WorkloadStatus.PARTIAL]

    @pytest.mark.asyncio
    async def test_status_omitted_forwards_none(self, mock_apm: MagicMock, mock_ctx: MagicMock) -> None:
        from synology_apm.mcp._server import create_server

        mock_apm.m365.workloads.list.return_value = ([], 0)

        server = create_server(mode="admin")
        await call_tool(server, "list_m365_workloads", mock_ctx, tenant_id="tenant-001", workload_type="exchange")

        _, kwargs = mock_apm.m365.workloads.list.call_args
        assert kwargs["status"] is None


class TestUpdateM365CollabSettings:
    @staticmethod
    def _sent(mock_apm: MagicMock) -> dict[str, M365CollabServiceSetting | None]:
        (_,), settings = mock_apm.m365.auto_backup_rules.update_collab_settings.call_args
        sent: dict[str, M365CollabServiceSetting | None] = settings
        return sent

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("given", "changed"), [
        ({"mysite": {"plan_id": "plan-009", "namespace": "default"}},
         {"mysite": M365CollabServiceSetting("plan-009", "default")}),
        ({"teams": {"plan_id": "plan-009"}}, {"teams": M365CollabServiceSetting("plan-009", "ns-server-002")}),
        ({"teams": {"namespace": "default", "enabled": True}},
         {"teams": M365CollabServiceSetting("plan-004", "default")}),
        ({"teams": {"plan_id": ""}}, {"teams": None}),
        ({"teams": {"plan_id": "", "namespace": "", "enabled": False}, "sharepoint": {"plan_id": ""}},
         {"teams": None, "sharepoint": None}),
        ({"teams": {"plan_id": "", "namespace": "ns-server-002", "enabled": True}}, {"teams": None}),
        ({"mysite": {"plan_id": "plan-009", "namespace": "default", "enabled": False}},
         {"mysite": M365CollabServiceSetting("plan-009", "default")}),
    ], ids=["turn-on", "plan", "namespace", "turn-off", "turn-off-two", "edited-turn-off", "edited-turn-on"])
    async def test_only_the_given_services_change(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        given: dict[str, Any], changed: dict[str, M365CollabServiceSetting | None],
    ) -> None:
        mock_apm.m365.auto_backup_rules.list.return_value = make_m365_rule_list()

        result = await call_tool(
            admin_server, "update_m365_collab_settings", mock_ctx, tenant_id="tenant-001", collab_settings=given,
        )

        assert result == {"ok": True, "tenant_id": "tenant-001"}
        assert self._sent(mock_apm) == {
            "group_exchange": M365CollabServiceSetting("plan-002", "default"),
            "mysite": None,
            "sharepoint": M365CollabServiceSetting("plan-003", "default"),
            "teams": M365CollabServiceSetting("plan-004", "ns-server-002"),
            **changed,
        }

    @pytest.mark.asyncio
    @pytest.mark.parametrize("mysite", [
        M365CollabServiceSetting("", ""), M365CollabServiceSetting("", "default"),
    ], ids=["off", "off-with-a-namespace"])
    async def test_the_listed_settings_can_be_sent_back(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, mysite: M365CollabServiceSetting
    ) -> None:
        current = make_m365_rule_list(mysite=mysite)
        mock_apm.m365.auto_backup_rules.list.return_value = current

        await call_tool(
            admin_server, "update_m365_collab_settings", mock_ctx,
            tenant_id="tenant-001", collab_settings=current.to_dict()["collab_settings"],
        )

        assert self._sent(mock_apm) == {
            "group_exchange": current.group_exchange, "mysite": None,
            "sharepoint": current.sharepoint, "teams": current.teams,
        }

    @pytest.mark.asyncio
    async def test_a_service_reported_on_without_a_namespace_does_not_block_an_update(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        incomplete = M365CollabServiceSetting("plan-003", "")
        current = make_m365_rule_list(sharepoint=incomplete)
        mock_apm.m365.auto_backup_rules.list.return_value = current
        edited = current.to_dict()["collab_settings"]
        edited["teams"]["plan_id"] = ""

        await call_tool(
            admin_server, "update_m365_collab_settings", mock_ctx, tenant_id="tenant-001", collab_settings=edited,
        )

        assert self._sent(mock_apm) == {
            "group_exchange": current.group_exchange, "mysite": None, "sharepoint": incomplete, "teams": None,
        }

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("given", "argument", "message"), [
        ({"mysite": {"plan_id": "plan-001"}}, "collab_settings.mysite.namespace",
         "namespace is required with plan_id."),
        ({"mysite": {"namespace": "default"}}, "collab_settings.mysite.namespace",
         "collab_settings.mysite.namespace has no effect while plan_id is empty: the service is off."),
        ({"teams": {"plan_id": "", "namespace": "default"}}, "collab_settings.teams.namespace",
         "collab_settings.teams.namespace has no effect while plan_id is empty: the service is off."),
        ({"mysite": {"plan_id": "", "enabled": True}}, "collab_settings.mysite.enabled",
         "enabled is read-only and follows plan_id: give plan_id and namespace to turn the service on, or "
         'plan_id "" to turn it off.'),
        ({"teams": {"plan_id": "plan-009", "enabled": False}}, "collab_settings.teams.enabled",
         "enabled is read-only and follows plan_id: give plan_id and namespace to turn the service on, or "
         'plan_id "" to turn it off.'),
    ], ids=["no-namespace", "off", "turned-off", "enabled-without-plan", "disabled-with-plan"])
    async def test_settings_that_disagree_are_rejected(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        given: dict[str, Any], argument: str, message: str,
    ) -> None:
        mock_apm.m365.auto_backup_rules.list.return_value = make_m365_rule_list()

        error = await tool_error(
            admin_server, "update_m365_collab_settings", mock_ctx, tenant_id="tenant-001", collab_settings=given,
        )

        assert error == {"error": "invalid_argument", "argument": argument, "message": message}
        mock_apm.m365.auto_backup_rules.update_collab_settings.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given", [{}, {"teams": {}}, {"teams": {"enabled": False}}])
    async def test_no_field_to_change_is_rejected(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, given: dict[str, Any]
    ) -> None:
        mock_apm.m365.auto_backup_rules.list.return_value = make_m365_rule_list()

        error = await tool_error(
            admin_server, "update_m365_collab_settings", mock_ctx, tenant_id="tenant-001", collab_settings=given,
        )

        assert (error["argument"], error["message"]) == ("collab_settings", "No field to change was given.")
        mock_apm.m365.auto_backup_rules.update_collab_settings.assert_not_called()

    @pytest.mark.asyncio
    async def test_audit_log_records_the_plans_and_namespaces(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path
    ) -> None:
        mock_apm.m365.auto_backup_rules.list.return_value = make_m365_rule_list()
        settings = {"teams": {"plan_id": "plan-009", "namespace": "default"}}

        await call_tool(
            admin_server, "update_m365_collab_settings", mock_ctx, tenant_id="tenant-001", collab_settings=settings,
        )

        (entry,) = audit_entries(audit_log)
        assert entry["params"] == {"tenant_id": "tenant-001", "collab_settings": settings}


class TestUpdateM365AutoBackupRule:
    @pytest.mark.asyncio
    async def test_forwards_explicitly_supplied_fields(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        """An empty group-id list clears that list."""
        current = make_m365_rule_list()
        mock_apm.m365.auto_backup_rules.list.return_value = current

        result = await call_tool(
            admin_server, "update_m365_auto_backup_rule", mock_ctx, tenant_id="tenant-001", rule_uid="rule-001",
            rule={"plan_id": "plan-002", "exchange_group_ids": ["group-8", "group-9"], "onedrive_group_ids": []},
        )

        assert result == {"ok": True, "uid": "rule-001"}
        mock_apm.m365.auto_backup_rules.update.assert_called_once_with(
            current.rules[0], plan_id="plan-002", exchange_group_ids=["group-8", "group-9"], onedrive_group_ids=[], chat_group_ids=None,
        )

    @pytest.mark.asyncio
    async def test_omitted_fields_pass_none_for_keep_current(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        current = make_m365_rule_list()
        mock_apm.m365.auto_backup_rules.list.return_value = current

        await call_tool(
            admin_server, "update_m365_auto_backup_rule", mock_ctx, tenant_id="tenant-001", rule_uid="rule-001",
            rule={"plan_id": "plan-002"},
        )

        mock_apm.m365.auto_backup_rules.update.assert_called_once_with(
            current.rules[0], plan_id="plan-002", exchange_group_ids=None, onedrive_group_ids=None, chat_group_ids=None,
        )

    @pytest.mark.asyncio
    async def test_the_listed_rule_can_be_sent_back(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        current = make_m365_rule_list()
        mock_apm.m365.auto_backup_rules.list.return_value = current
        rule = current.rules[0].to_dict()

        await call_tool(
            admin_server, "update_m365_auto_backup_rule", mock_ctx, tenant_id="tenant-001", rule_uid="rule-001", rule=rule,
        )

        expected = {name: value for name, value in rule.items() if name not in ("uid", "tenant_id", "namespace")}
        mock_apm.m365.auto_backup_rules.update.assert_called_once_with(current.rules[0], **expected)

    @pytest.mark.asyncio
    async def test_rule_not_found(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        mock_apm.m365.auto_backup_rules.list.return_value = make_m365_rule_list(rules=())

        error = await tool_error(
            admin_server, "update_m365_auto_backup_rule", mock_ctx, tenant_id="tenant-001", rule_uid="missing",
            rule={"plan_id": "plan-002"},
        )

        assert error == {
            "error": "not_found", "message": "Auto-backup rule 'missing' not found.",
            "resource_type": "M365AutoBackupRule", "resource_id": "missing",
        }
        mock_apm.m365.auto_backup_rules.update.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("rule", [
        {}, {"uid": "rule-001"}, {"namespace": "default"},
    ], ids=["empty", "read-only", "fixed"])
    async def test_no_field_to_change_is_rejected_before_any_request(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, rule: dict[str, str]
    ) -> None:
        error = await tool_error(
            admin_server, "update_m365_auto_backup_rule", mock_ctx, tenant_id="tenant-001", rule_uid="rule-001", rule=rule,
        )

        assert error == {"error": "invalid_argument", "argument": "rule", "message": "No field to change was given."}
        assert mock_apm.mock_calls == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("field", "value", "message"), [
        ("uid", "rule-002", "rule.uid is 'rule-002', but this call addresses 'rule-001'."),
        ("tenant_id", "tenant-002", "rule.tenant_id is 'tenant-002', but this call addresses 'tenant-001'."),
        ("namespace", "ns-server-002", "rule.namespace is fixed when the rule is created and cannot be changed."),
    ])
    async def test_change_that_cannot_be_made_is_rejected(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, field: str, value: str, message: str
    ) -> None:
        mock_apm.m365.auto_backup_rules.list.return_value = make_m365_rule_list()

        error = await tool_error(
            admin_server, "update_m365_auto_backup_rule", mock_ctx, tenant_id="tenant-001", rule_uid="rule-001",
            rule={"plan_id": "plan-002", field: value},
        )

        assert error == {"error": "invalid_argument", "argument": f"rule.{field}", "message": message}
        mock_apm.m365.auto_backup_rules.update.assert_not_called()


_START_ARGUMENTS = {"export_name": "mailbox.pst", "location_id": "loc-002"}


@pytest.mark.parametrize(("workload_type", "used", "other"), [
    (M365WorkloadType.EXCHANGE, "exchange_export", "group_export"),
    (M365WorkloadType.GROUP, "group_export", "exchange_export"),
], ids=["exchange", "group"])
class TestM365Exports:
    """The workload's type selects the SDK's export operations; those of the other type stay unused."""

    @staticmethod
    def _arrange(mock_apm: MagicMock, workload_type: M365WorkloadType, used: str) -> tuple[M365Workload, MagicMock]:
        wl = make_m365_workload(workload_type=workload_type)
        mock_apm.m365.workloads.get.return_value = wl
        exports = getattr(mock_apm.m365, used)
        exports.list.return_value = ([make_export_activity(activity_id="exp-001")], 1)
        return wl, exports

    @pytest.mark.asyncio
    async def test_list(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        workload_type: M365WorkloadType, used: str, other: str,
    ) -> None:
        wl, exports = self._arrange(mock_apm, workload_type, used)

        result = await call_tool(admin_server, "list_m365_exports", mock_ctx, workload=workload_key(wl))

        assert result["total"] == 1
        assert result["items"][0]["activity_id"] == "exp-001"
        exports.list.assert_called_once_with(wl, limit=100, offset=0)
        assert getattr(mock_apm.m365, other).mock_calls == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("arguments", [{}, _START_ARGUMENTS], ids=["defaults", "all"])
    async def test_start(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path,
        workload_type: M365WorkloadType, used: str, other: str, arguments: dict[str, str],
    ) -> None:
        wl, exports = self._arrange(mock_apm, workload_type, used)
        version = make_workload_version()
        mock_apm.m365.workloads.get_version.return_value = version
        started = _make_start_result(wl, version)
        exports.start.return_value = started
        exports.get_activity_by_result.return_value = make_export_activity(activity_id="exp-002")

        result = await call_tool(
            admin_server, "start_m365_export", mock_ctx, workload=workload_key(wl), version_id="ver-001", **arguments,
        )

        assert result == {**started.to_dict(), "activity_id": "exp-002"}
        exports.get_activity_by_result.assert_called_once_with(started)
        mock_apm.m365.workloads.get_version.assert_called_once_with(wl, "ver-001")
        exchange_only = {"archive_mailbox": False} if workload_type is M365WorkloadType.EXCHANGE else {}
        exports.start.assert_called_once_with(
            wl, version, **{"export_name": None, "location_id": None, **arguments}, **exchange_only,
        )
        assert getattr(mock_apm.m365, other).mock_calls == []
        [entry] = audit_entries(audit_log)
        assert entry["params"] == {
            "workload": workload_key(wl), "version_id": "ver-001", **arguments,
        }

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("ready", "lookups", "activity_id", "waits"), [
        (False, [None, None, make_export_activity(activity_id="exp-002")], "exp-002", 2),
        (False, [None] * 16, None, 15),
        (False, [None, ConnectionTimeoutError("timed out")], None, 1),
        (True, [None], None, 0),
    ], ids=["listed-later", "never-listed", "lookup-fails", "ready-at-once"])
    async def test_start_waits_for_its_activity_to_be_listed(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path,
        monkeypatch: pytest.MonkeyPatch, workload_type: M365WorkloadType, used: str, other: str,
        ready: bool, lookups: list[Any], activity_id: str | None, waits: int,
    ) -> None:
        """The export runs by then, so the call does not fail when the activity is not found."""
        sleep = AsyncMock()
        monkeypatch.setattr("synology_apm.mcp.tools.m365._sleep", sleep)
        wl, exports = self._arrange(mock_apm, workload_type, used)
        version = make_workload_version()
        mock_apm.m365.workloads.get_version.return_value = version
        started = _make_start_result(wl, version, ready_to_download=ready)
        exports.start.return_value = started
        exports.get_activity_by_result.side_effect = lookups

        result = await call_tool(
            admin_server, "start_m365_export", mock_ctx, workload=workload_key(wl), version_id="ver-001",
        )

        assert result == {**started.to_dict(), "activity_id": activity_id}
        assert [call.args for call in sleep.await_args_list] == [(3,)] * waits
        exports.start.assert_called_once()
        [entry] = audit_entries(audit_log)
        assert entry["outcome"] == "ok"

    @pytest.mark.asyncio
    async def test_start_does_not_wait_for_a_lookup_that_hangs(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, monkeypatch: pytest.MonkeyPatch,
        workload_type: M365WorkloadType, used: str, other: str,
    ) -> None:
        monkeypatch.setattr("synology_apm.mcp.tools.m365._LOOKUP_WINDOW_SECONDS", 0.01)
        wl, exports = self._arrange(mock_apm, workload_type, used)
        version = make_workload_version()
        mock_apm.m365.workloads.get_version.return_value = version
        exports.start.return_value = _make_start_result(wl, version, ready_to_download=False)

        async def hang(_: M365ExportStartResult) -> None:
            await asyncio.Event().wait()

        exports.get_activity_by_result.side_effect = hang

        result = await call_tool(
            admin_server, "start_m365_export", mock_ctx, workload=workload_key(wl), version_id="ver-001",
        )

        assert result["activity_id"] is None

    @pytest.mark.asyncio
    async def test_start_cancelled_while_waiting_for_its_activity_is_recorded(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path,
        monkeypatch: pytest.MonkeyPatch, workload_type: M365WorkloadType, used: str, other: str,
    ) -> None:
        """The export runs by then, so the record is what shows it."""
        waiting = asyncio.Event()

        async def wait(_: float) -> None:
            waiting.set()
            await asyncio.Event().wait()

        monkeypatch.setattr("synology_apm.mcp.tools.m365._sleep", wait)
        wl, exports = self._arrange(mock_apm, workload_type, used)
        version = make_workload_version()
        mock_apm.m365.workloads.get_version.return_value = version
        exports.start.return_value = _make_start_result(wl, version, ready_to_download=False)
        exports.get_activity_by_result.return_value = None

        call = asyncio.create_task(call_tool(
            admin_server, "start_m365_export", mock_ctx, workload=workload_key(wl), version_id="ver-001",
        ))
        await waiting.wait()
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call
        await asyncio.get_running_loop().shutdown_default_executor()

        [entry] = audit_entries(audit_log)
        assert (entry["tool"], entry["outcome"]) == ("start_m365_export", "error: CancelledError")

    @pytest.mark.asyncio
    async def test_start_from_a_version_without_mailbox_folders(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path,
        workload_type: M365WorkloadType, used: str, other: str,
    ) -> None:
        wl, exports = self._arrange(mock_apm, workload_type, used)
        mock_apm.m365.workloads.get_version.return_value = make_workload_version()
        exports.start.side_effect = ResourceNotFoundError("No mailbox folders found.", "MailboxFolder", "ver-001")

        error = await tool_error(
            admin_server, "start_m365_export", mock_ctx, workload=workload_key(wl), version_id="ver-001",
        )

        assert error == {
            "error": "invalid_operation",
            "message": "The backup version 'ver-001' holds no mailbox folders, so there is nothing to export.",
            "resource_type": "WorkloadVersion", "resource_id": "ver-001",
        }
        [entry] = audit_entries(audit_log)
        assert entry["outcome"] == "error: InvalidOperationError"

    @pytest.mark.asyncio
    async def test_start_passes_on_every_other_not_found_error(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        workload_type: M365WorkloadType, used: str, other: str,
    ) -> None:
        wl, exports = self._arrange(mock_apm, workload_type, used)
        mock_apm.m365.workloads.get_version.return_value = make_workload_version()
        exports.start.side_effect = ResourceNotFoundError("not found", "VersionLocation", "loc-missing")

        error = await tool_error(
            admin_server, "start_m365_export", mock_ctx, workload=workload_key(wl), version_id="ver-001",
            location_id="loc-missing",
        )

        assert (error["error"], error["resource_type"], error["resource_id"]) == (
            "not_found", "VersionLocation", "loc-missing",
        )

    @pytest.mark.asyncio
    async def test_cancel(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        workload_type: M365WorkloadType, used: str, other: str,
    ) -> None:
        wl, exports = self._arrange(mock_apm, workload_type, used)
        activity = make_export_activity(activity_id="exp-001", status=M365ExportStatus.PREPARING)
        exports.list.return_value = ([activity], 1)

        result = await call_tool(
            admin_server, "cancel_m365_export", mock_ctx, workload=workload_key(wl), activity_id="exp-001",
        )

        assert result == {"ok": True, "activity_id": "exp-001"}
        exports.cancel.assert_called_once_with(activity)
        assert getattr(mock_apm.m365, other).mock_calls == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", [
        value for value in M365ExportStatus if value not in (M365ExportStatus.PREPARING, M365ExportStatus.UNKNOWN)
    ], ids=lambda value: value.value)
    async def test_cancel_of_a_finished_export_is_refused(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path,
        workload_type: M365WorkloadType, used: str, other: str, status: M365ExportStatus,
    ) -> None:
        wl, exports = self._arrange(mock_apm, workload_type, used)
        exports.list.return_value = ([make_export_activity(activity_id="exp-001", status=status)], 1)

        error = await tool_error(
            admin_server, "cancel_m365_export", mock_ctx, workload=workload_key(wl), activity_id="exp-001",
        )

        assert error == {
            "error": "invalid_operation",
            "message": f"The export has already finished with status {status.value}, so it cannot be canceled.",
            "resource_type": "M365ExportActivity", "resource_id": "exp-001",
        }
        exports.cancel.assert_not_called()
        [entry] = audit_entries(audit_log)
        assert entry["outcome"] == "error: InvalidOperationError"

    @pytest.mark.asyncio
    async def test_get_download_url(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        workload_type: M365WorkloadType, used: str, other: str, audit_log: Path,
    ) -> None:
        wl, exports = self._arrange(mock_apm, workload_type, used)
        [activity], _ = exports.list.return_value
        exports.get_download_url_by_activity.return_value = "https://example.com/mailbox.pst"

        result = await call_tool(
            admin_server, "get_m365_export_download_url", mock_ctx, workload=workload_key(wl), activity_id="exp-001",
        )

        assert result == {"url": "https://example.com/mailbox.pst", "activity_id": "exp-001"}
        exports.get_download_url_by_activity.assert_called_once_with(activity)
        assert getattr(mock_apm.m365, other).mock_calls == []
        assert "mailbox.pst" not in audit_log.read_text()
        [entry] = audit_entries(audit_log)
        assert (entry["tool"], entry["outcome"]) == ("get_m365_export_download_url", "ok")
        assert entry["params"] == {"workload": workload_key(wl), "activity_id": "exp-001"}

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", [
        M365ExportStatus.CANCELED, M365ExportStatus.FAILED, M365ExportStatus.EXPIRED,
    ], ids=lambda value: value.value)
    async def test_get_download_url_of_an_export_without_a_file_is_refused(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path,
        workload_type: M365WorkloadType, used: str, other: str, status: M365ExportStatus,
    ) -> None:
        wl, exports = self._arrange(mock_apm, workload_type, used)
        exports.list.return_value = ([make_export_activity(activity_id="exp-001", status=status)], 1)

        error = await tool_error(
            admin_server, "get_m365_export_download_url", mock_ctx, workload=workload_key(wl), activity_id="exp-001",
        )

        assert error == {
            "error": "invalid_operation",
            "message": f"The export ended with status {status.value}, so it has no file to download.",
            "resource_type": "M365ExportActivity", "resource_id": "exp-001",
        }
        exports.get_download_url_by_activity.assert_not_called()
        [entry] = audit_entries(audit_log)
        assert entry["outcome"] == "error: InvalidOperationError"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", [
        M365ExportStatus.PREPARING, M365ExportStatus.DOWNLOADED, M365ExportStatus.WARNING, M365ExportStatus.UNKNOWN,
    ], ids=lambda value: value.value)
    async def test_get_download_url_leaves_every_other_status_to_the_sdk(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        workload_type: M365WorkloadType, used: str, other: str, status: M365ExportStatus,
    ) -> None:
        wl, exports = self._arrange(mock_apm, workload_type, used)
        activity = make_export_activity(activity_id="exp-001", status=status)
        exports.list.return_value = ([activity], 1)
        exports.get_download_url_by_activity.side_effect = ResourceNotReadyError("not ready")

        error = await tool_error(
            admin_server, "get_m365_export_download_url", mock_ctx, workload=workload_key(wl), activity_id="exp-001",
        )

        assert error["error"] == "resource_not_ready"
        exports.get_download_url_by_activity.assert_called_once_with(activity)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("tool", ["cancel_m365_export", "get_m365_export_download_url"])
    async def test_unknown_activity(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        workload_type: M365WorkloadType, used: str, other: str, tool: str, audit_log: Path,
    ) -> None:
        wl, exports = self._arrange(mock_apm, workload_type, used)

        error = await tool_error(
            admin_server, tool, mock_ctx, workload=workload_key(wl), activity_id="exp-missing",
        )

        assert (error["error"], error["resource_type"], error["resource_id"]) == (
            "not_found", "M365ExportActivity", "exp-missing",
        )
        [entry] = audit_entries(audit_log)
        assert (entry["tool"], entry["outcome"]) == (tool, "error: ResourceNotFoundError")
        exports.cancel.assert_not_called()


@pytest.mark.asyncio
async def test_archive_export_from_a_version_without_archive_folders(
    mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
) -> None:
    wl = make_m365_workload()
    mock_apm.m365.workloads.get.return_value = wl
    mock_apm.m365.workloads.get_version.return_value = make_workload_version()
    mock_apm.m365.exchange_export.start.side_effect = ResourceNotFoundError("not found", "MailboxFolder", "ver-001")

    error = await tool_error(
        admin_server, "start_m365_export", mock_ctx, workload=workload_key(wl), version_id="ver-001",
        archive_mailbox=True,
    )

    assert error == {
        "error": "invalid_operation",
        "message": "The backup version 'ver-001' holds no archive mailbox folders: the mailbox has no archive, or the "
                   "archive is empty.",
        "resource_type": "WorkloadVersion", "resource_id": "ver-001",
    }


class TestM365ExportArguments:
    @pytest.mark.asyncio
    async def test_archive_mailbox_of_an_exchange_workload(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        wl = make_m365_workload()
        version = make_workload_version()
        mock_apm.m365.workloads.get.return_value = wl
        mock_apm.m365.workloads.get_version.return_value = version
        mock_apm.m365.exchange_export.start.return_value = _make_start_result(wl, version)
        mock_apm.m365.exchange_export.get_activity_by_result.return_value = make_export_activity()

        await call_tool(
            admin_server, "start_m365_export", mock_ctx,
            workload=workload_key(wl), version_id="ver-001", archive_mailbox=True,
        )

        assert mock_apm.m365.exchange_export.start.call_args.kwargs["archive_mailbox"] is True

    @pytest.mark.asyncio
    async def test_archive_mailbox_of_a_group_is_rejected_before_any_request(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path
    ) -> None:
        wl = make_m365_workload(workload_type=M365WorkloadType.GROUP)

        error = await tool_error(
            admin_server, "start_m365_export", mock_ctx,
            workload=workload_key(wl), version_id="ver-001", archive_mailbox=True,
        )

        assert error == {
            "error": "invalid_argument", "argument": "archive_mailbox",
            "message": "archive_mailbox applies to exchange workloads only: a group mailbox has no archive.",
        }
        assert mock_apm.mock_calls == []
        [entry] = audit_entries(audit_log)
        assert entry["outcome"] == "error: InvalidArgumentError"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("tool", "arguments"), [
        ("list_m365_exports", {}),
        ("start_m365_export", {"version_id": "ver-001"}),
        ("cancel_m365_export", {"activity_id": "exp-001"}),
        ("get_m365_export_download_url", {"activity_id": "exp-001"}),
    ])
    @pytest.mark.parametrize("workload_type", [
        value for value in M365WorkloadType if value not in (M365WorkloadType.EXCHANGE, M365WorkloadType.GROUP)
    ], ids=lambda value: value.value)
    async def test_workload_without_a_mailbox_is_rejected_before_any_request(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        workload_type: M365WorkloadType, tool: str, arguments: dict[str, str],
    ) -> None:
        wl = make_m365_workload(workload_type=workload_type)

        error = await tool_error(admin_server, tool, mock_ctx, workload=workload_key(wl), **arguments)

        assert error == {
            "error": "invalid_argument", "argument": "workload.workload_type",
            "message": f"Mailbox export applies to exchange and group workloads, not {workload_type.value}.",
        }
        assert mock_apm.mock_calls == []


class TestListM365AutoBackupRules:
    @pytest.mark.asyncio
    async def test_returns_rules_and_collab_settings(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        mock_apm.m365.auto_backup_rules.list.return_value = make_m365_rule_list()

        result = await call_tool(admin_server, "list_m365_auto_backup_rules", mock_ctx, tenant_id="tenant-001")

        assert result["rules"][0]["uid"] == "rule-001"
        assert result["collab_settings"]["teams"]["plan_id"] == "plan-004"
        mock_apm.m365.auto_backup_rules.list.assert_called_once_with("tenant-001")


class TestCreateM365AutoBackupRule:
    @pytest.mark.asyncio
    async def test_creates_rule_with_group_ids(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        result = await call_tool(
            admin_server, "create_m365_auto_backup_rule", mock_ctx, tenant_id="tenant-001",
            rule={"namespace": "default", "plan_id": "plan-001", "exchange_group_ids": ["group-1"], "onedrive_group_ids": []},
        )

        assert result == {"ok": True, "tenant_id": "tenant-001", "plan_id": "plan-001"}
        mock_apm.m365.auto_backup_rules.create.assert_called_once_with(
            "tenant-001", namespace="default", plan_id="plan-001", exchange_group_ids=["group-1"], onedrive_group_ids=[], chat_group_ids=[],
        )

    @pytest.mark.asyncio
    async def test_a_listed_rule_can_be_added_again(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        rule = make_m365_auto_backup_rule().to_dict()

        await call_tool(admin_server, "create_m365_auto_backup_rule", mock_ctx, tenant_id="tenant-001", rule=rule)

        expected = {name: value for name, value in rule.items() if name not in ("uid", "tenant_id")}
        mock_apm.m365.auto_backup_rules.create.assert_called_once_with("tenant-001", **expected)

    @pytest.mark.asyncio
    async def test_a_rule_of_another_tenant_is_rejected_before_any_request(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        error = await tool_error(
            admin_server, "create_m365_auto_backup_rule", mock_ctx, tenant_id="tenant-001",
            rule={"namespace": "default", "plan_id": "plan-001", "tenant_id": "tenant-002"},
        )

        assert error == {
            "error": "invalid_argument", "argument": "rule.tenant_id",
            "message": "rule.tenant_id is 'tenant-002', but this call addresses 'tenant-001'.",
        }
        assert mock_apm.mock_calls == []


class TestDeleteM365AutoBackupRule:
    @pytest.mark.asyncio
    async def test_unknown_rule_fails_at_the_preview(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        mock_apm.m365.auto_backup_rules.list.return_value = make_m365_rule_list()

        error = await tool_error(
            admin_server, "delete_m365_auto_backup_rule", mock_ctx, tenant_id="tenant-001", rule_uid="missing",
        )

        assert error == {
            "error": "not_found", "message": "Auto-backup rule 'missing' not found.",
            "resource_type": "M365AutoBackupRule", "resource_id": "missing",
        }

    @pytest.mark.asyncio
    async def test_preview_then_execute(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        rule = make_m365_auto_backup_rule()
        mock_apm.m365.auto_backup_rules.list.return_value = make_m365_rule_list(rules=(rule,))
        mock_apm.m365.auto_backup_rules.delete.return_value = None

        await assert_destructive_preview_then_execute(
            admin_server,
            mock_ctx,
            "delete_m365_auto_backup_rule",
            {"rule_uid": "rule-001", "tenant_id": "tenant-001"},
            mock_apm.m365.auto_backup_rules.delete,
            expected_target={"uid": "rule-001", "tenant_id": "tenant-001", "plan_id": "plan-001"},
        )

        mock_apm.m365.auto_backup_rules.delete.assert_called_once_with(rule)


class TestAutoBackupRuleAudit:
    @pytest.mark.asyncio
    async def test_every_rule_tool_records_the_tenant(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path
    ) -> None:
        mock_apm.m365.auto_backup_rules.list.return_value = make_m365_rule_list()
        owner = {"tenant_id": "tenant-001"}
        address = {**owner, "rule_uid": "rule-001"}
        rule = {"namespace": "default", "plan_id": "plan-002"}
        groups = {"exchange_group_ids": ["group-9"]}

        await call_tool(admin_server, "create_m365_auto_backup_rule", mock_ctx, **owner, rule={**rule, **groups})
        await call_tool(admin_server, "update_m365_auto_backup_rule", mock_ctx, **address, rule=groups)
        await call_tool(admin_server, "delete_m365_auto_backup_rule", mock_ctx, confirm=True, **address)

        assert [entry["params"] for entry in audit_entries(audit_log)] == [
            {**owner, "rule": rule}, {**address, "rule": {}}, {**address, "confirm": True},
        ]
