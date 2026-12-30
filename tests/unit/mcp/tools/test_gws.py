"""Tests for tools/gws.py: domain lookup + auto-backup rules + collaboration settings."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastmcp import FastMCP

from synology_apm.sdk import GWSSharedDriveSetting
from tests.unit.factories import make_gws_auto_backup_rule, make_gws_domain_info, make_gws_rule_list
from tests.unit.mcp.conftest import (
    assert_destructive_preview_then_execute,
    audit_entries,
    call_tool,
    client_error,
    make_gws_workload,
    tool_error,
)

_DOMAIN_ID = "gwsdemo.example.com"


class TestGetGwsDomain:
    @pytest.mark.asyncio
    async def test_returns_tenant_dict(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        tenant = make_gws_domain_info(domain=_DOMAIN_ID, name=_DOMAIN_ID)
        mock_apm.saas.get_gws_domain.return_value = tenant

        result = await call_tool(admin_server, "get_gws_domain", mock_ctx, domain=_DOMAIN_ID)

        assert result["domain"] == _DOMAIN_ID
        assert result["category"] == "gws"
        mock_apm.saas.get_gws_domain.assert_called_once_with(_DOMAIN_ID)


class TestListGwsWorkloads:
    @pytest.mark.asyncio
    async def test_returns_items_and_total(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        wl = make_gws_workload()
        mock_apm.gws.workloads.list.return_value = ([wl], 1)

        result = await call_tool(admin_server, "list_gws_workloads", mock_ctx, domain=_DOMAIN_ID, workload_type="mail")

        assert result["total"] == 1
        assert result["items"][0]["name"] == wl.name

    @pytest.mark.asyncio
    async def test_namespaces_forwarded_to_sdk_as_list(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        mock_apm.gws.workloads.list.return_value = ([], 0)

        await call_tool(admin_server, "list_gws_workloads", mock_ctx, domain=_DOMAIN_ID, workload_type="mail", namespaces=["ns-001", "ns-002"])

        _, kwargs = mock_apm.gws.workloads.list.call_args
        assert kwargs["namespace"] == ["ns-001", "ns-002"]

    @pytest.mark.asyncio
    async def test_namespaces_omitted_forwards_none(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        mock_apm.gws.workloads.list.return_value = ([], 0)

        await call_tool(admin_server, "list_gws_workloads", mock_ctx, domain=_DOMAIN_ID, workload_type="mail")

        _, kwargs = mock_apm.gws.workloads.list.call_args
        assert kwargs["namespace"] is None


class TestListGwsAutoBackupRules:
    @pytest.mark.asyncio
    async def test_returns_rules_and_shared_drive_setting(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        mock_apm.gws.auto_backup_rules.list.return_value = make_gws_rule_list()

        result = await call_tool(admin_server, "list_gws_auto_backup_rules", mock_ctx, domain=_DOMAIN_ID)

        assert result["rules"][0]["uid"] == "rule-001"
        assert result["shared_drive_setting"]["plan_id"] == "plan-002"
        mock_apm.gws.auto_backup_rules.list.assert_called_once_with(_DOMAIN_ID)


class TestCreateGwsAutoBackupRule:
    @pytest.mark.asyncio
    async def test_creates_rule_with_group_ids(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        result = await call_tool(
            admin_server, "create_gws_auto_backup_rule", mock_ctx, domain=_DOMAIN_ID,
            rule={"namespace": "default", "plan_id": "plan-001", "mail_group_ids": ["group-1"], "calendar_group_ids": []},
        )

        assert result == {"ok": True, "domain": _DOMAIN_ID, "plan_id": "plan-001"}
        mock_apm.gws.auto_backup_rules.create.assert_called_once_with(
            _DOMAIN_ID, namespace="default", plan_id="plan-001", mail_group_ids=["group-1"], calendar_group_ids=[], contact_group_ids=[], drive_group_ids=[],
        )

    @pytest.mark.asyncio
    async def test_a_listed_rule_can_be_added_again(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        rule = make_gws_auto_backup_rule().to_dict()

        await call_tool(admin_server, "create_gws_auto_backup_rule", mock_ctx, domain=_DOMAIN_ID, rule=rule)

        expected = {name: value for name, value in rule.items() if name not in ("uid", "domain")}
        mock_apm.gws.auto_backup_rules.create.assert_called_once_with(_DOMAIN_ID, **expected)

    @pytest.mark.asyncio
    async def test_a_rule_of_another_domain_is_rejected_before_any_request(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        error = await tool_error(
            admin_server, "create_gws_auto_backup_rule", mock_ctx, domain=_DOMAIN_ID,
            rule={"namespace": "default", "plan_id": "plan-001", "domain": "other.example.com"},
        )

        assert error == {
            "error": "invalid_argument", "argument": "rule.domain",
            "message": f"rule.domain is 'other.example.com', but this call addresses {_DOMAIN_ID!r}.",
        }
        assert mock_apm.mock_calls == []


class TestAutoBackupRuleAudit:
    @pytest.mark.asyncio
    async def test_every_rule_tool_records_the_domain(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path
    ) -> None:
        mock_apm.gws.auto_backup_rules.list.return_value = make_gws_rule_list()
        owner = {"domain": _DOMAIN_ID}
        address = {**owner, "rule_uid": "rule-001"}
        rule = {"namespace": "default", "plan_id": "plan-002"}
        groups = {"mail_group_ids": ["group-9"]}

        await call_tool(admin_server, "create_gws_auto_backup_rule", mock_ctx, **owner, rule={**rule, **groups})
        await call_tool(admin_server, "update_gws_auto_backup_rule", mock_ctx, **address, rule=groups)
        await call_tool(admin_server, "delete_gws_auto_backup_rule", mock_ctx, confirm=True, **address)

        assert [entry["params"] for entry in audit_entries(audit_log)] == [
            {**owner, "rule": rule}, {**address, "rule": {}}, {**address, "confirm": True},
        ]


class TestUpdateGwsAutoBackupRule:
    @pytest.mark.asyncio
    async def test_forwards_explicitly_supplied_fields(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        """An empty group-id list clears that list."""
        current = make_gws_rule_list()
        mock_apm.gws.auto_backup_rules.list.return_value = current

        result = await call_tool(
            admin_server, "update_gws_auto_backup_rule", mock_ctx, domain=_DOMAIN_ID, rule_uid="rule-001",
            rule={"plan_id": "plan-002", "mail_group_ids": ["group-8", "group-9"], "calendar_group_ids": []},
        )

        assert result == {"ok": True, "uid": "rule-001"}
        mock_apm.gws.auto_backup_rules.update.assert_called_once_with(
            current.rules[0], plan_id="plan-002", mail_group_ids=["group-8", "group-9"], calendar_group_ids=[], contact_group_ids=None, drive_group_ids=None,
        )

    @pytest.mark.asyncio
    async def test_omitted_fields_pass_none_for_keep_current(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        current = make_gws_rule_list()
        mock_apm.gws.auto_backup_rules.list.return_value = current

        await call_tool(
            admin_server, "update_gws_auto_backup_rule", mock_ctx, domain=_DOMAIN_ID, rule_uid="rule-001",
            rule={"plan_id": "plan-002"},
        )

        mock_apm.gws.auto_backup_rules.update.assert_called_once_with(
            current.rules[0], plan_id="plan-002", mail_group_ids=None, calendar_group_ids=None, contact_group_ids=None, drive_group_ids=None,
        )

    @pytest.mark.asyncio
    async def test_the_listed_rule_can_be_sent_back(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        current = make_gws_rule_list()
        mock_apm.gws.auto_backup_rules.list.return_value = current
        rule = current.rules[0].to_dict()

        await call_tool(
            admin_server, "update_gws_auto_backup_rule", mock_ctx, domain=_DOMAIN_ID, rule_uid="rule-001", rule=rule,
        )

        expected = {name: value for name, value in rule.items() if name not in ("uid", "domain", "namespace")}
        mock_apm.gws.auto_backup_rules.update.assert_called_once_with(current.rules[0], **expected)

    @pytest.mark.asyncio
    async def test_rule_not_found(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        mock_apm.gws.auto_backup_rules.list.return_value = make_gws_rule_list(rules=())

        error = await tool_error(
            admin_server, "update_gws_auto_backup_rule", mock_ctx, domain=_DOMAIN_ID, rule_uid="missing",
            rule={"plan_id": "plan-002"},
        )

        assert error == {
            "error": "not_found", "message": "Auto-backup rule 'missing' not found.",
            "resource_type": "GWSAutoBackupRule", "resource_id": "missing",
        }
        mock_apm.gws.auto_backup_rules.update.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("rule", [
        {}, {"uid": "rule-001"}, {"namespace": "default"},
    ], ids=["empty", "read-only", "fixed"])
    async def test_no_field_to_change_is_rejected_before_any_request(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, rule: dict[str, str]
    ) -> None:
        error = await tool_error(
            admin_server, "update_gws_auto_backup_rule", mock_ctx, domain=_DOMAIN_ID, rule_uid="rule-001", rule=rule,
        )

        assert error == {"error": "invalid_argument", "argument": "rule", "message": "No field to change was given."}
        assert mock_apm.mock_calls == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("field", "value", "message"), [
        ("uid", "rule-002", "rule.uid is 'rule-002', but this call addresses 'rule-001'."),
        ("domain", "other.example.com", "rule.domain is 'other.example.com', but this call addresses 'gwsdemo.example.com'."),
        ("namespace", "ns-server-002", "rule.namespace is fixed when the rule is created and cannot be changed."),
    ])
    async def test_change_that_cannot_be_made_is_rejected(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, field: str, value: str, message: str
    ) -> None:
        mock_apm.gws.auto_backup_rules.list.return_value = make_gws_rule_list()

        error = await tool_error(
            admin_server, "update_gws_auto_backup_rule", mock_ctx, domain=_DOMAIN_ID, rule_uid="rule-001",
            rule={"plan_id": "plan-002", field: value},
        )

        assert error == {"error": "invalid_argument", "argument": f"rule.{field}", "message": message}
        mock_apm.gws.auto_backup_rules.update.assert_not_called()


class TestUpdateGwsCollabSettings:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(("given", "sent"), [
        ({"plan_id": "plan-009"}, GWSSharedDriveSetting("plan-009", "default", "backup-user-001")),
        ({"namespace": "ns-server-002"}, GWSSharedDriveSetting("plan-002", "ns-server-002", "backup-user-001")),
        ({"backup_user_id": ""}, GWSSharedDriveSetting("plan-002", "default", "")),
        (
            {"plan_id": "plan-009", "namespace": "ns-server-002", "backup_user_id": "user-9", "enabled": True},
            GWSSharedDriveSetting("plan-009", "ns-server-002", "user-9"),
        ),
        ({"plan_id": ""}, None),
        ({**make_gws_rule_list().to_dict()["shared_drive_setting"], "plan_id": ""}, None),
        (make_gws_rule_list().to_dict()["shared_drive_setting"], make_gws_rule_list().shared_drive_setting),
    ], ids=["plan", "namespace", "user", "all", "turn-off", "edited-turn-off", "listed-setting"])
    async def test_an_omitted_field_keeps_its_value(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        given: dict[str, Any], sent: GWSSharedDriveSetting | None,
    ) -> None:
        mock_apm.gws.auto_backup_rules.list.return_value = make_gws_rule_list()

        result = await call_tool(
            admin_server, "update_gws_collab_settings", mock_ctx, domain=_DOMAIN_ID, shared_drive_setting=given,
        )

        assert result == {"ok": True, "domain": _DOMAIN_ID}
        mock_apm.gws.auto_backup_rules.update_collab_settings.assert_called_once_with(_DOMAIN_ID, shared_drive=sent)

    @pytest.mark.asyncio
    async def test_null_turns_the_service_off_without_reading(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        await call_tool(
            admin_server, "update_gws_collab_settings", mock_ctx, domain=_DOMAIN_ID, shared_drive_setting=None,
        )

        mock_apm.gws.auto_backup_rules.list.assert_not_called()
        mock_apm.gws.auto_backup_rules.update_collab_settings.assert_called_once_with(_DOMAIN_ID, shared_drive=None)

    @pytest.mark.asyncio
    async def test_leaving_out_the_setting_is_an_error_and_turns_nothing_off(
        self, mock_apm: MagicMock, client_server: Callable[[str], FastMCP]
    ) -> None:
        error = await client_error(client_server("admin"), "update_gws_collab_settings", {"domain": _DOMAIN_ID})

        assert (error["error"], error["argument"]) == ("invalid_argument", "shared_drive_setting")
        assert mock_apm.mock_calls == []

    @pytest.mark.asyncio
    async def test_a_setting_that_was_never_configured_can_be_turned_on(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        mock_apm.gws.auto_backup_rules.list.return_value = make_gws_rule_list(shared_drive_setting=None)

        await call_tool(
            admin_server, "update_gws_collab_settings", mock_ctx,
            domain=_DOMAIN_ID, shared_drive_setting={"plan_id": "plan-009", "namespace": "default"},
        )

        mock_apm.gws.auto_backup_rules.update_collab_settings.assert_called_once_with(
            _DOMAIN_ID, shared_drive=GWSSharedDriveSetting("plan-009", "default", ""),
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("given", "argument", "message"), [
        ({"namespace": ""}, "shared_drive_setting.namespace", "namespace is required with plan_id."),
        ({"plan_id": "", "namespace": "ns-server-002"}, "shared_drive_setting.namespace",
         "shared_drive_setting.namespace has no effect while plan_id is empty: the service is off."),
        ({"plan_id": "", "backup_user_id": "user-9"}, "shared_drive_setting.backup_user_id",
         "shared_drive_setting.backup_user_id has no effect while plan_id is empty: the service is off."),
        ({"plan_id": "plan-009", "enabled": False}, "shared_drive_setting.enabled",
         "enabled is read-only and follows plan_id: give plan_id and namespace to turn the service on, or "
         'plan_id "" to turn it off.'),
        ({"enabled": False}, "shared_drive_setting", "No field to change was given."),
        ({}, "shared_drive_setting", "No field to change was given."),
    ], ids=["no-namespace", "namespace-off", "user-off", "disabled-with-plan", "read-only", "empty"])
    async def test_a_setting_that_disagrees_is_rejected(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        given: dict[str, Any], argument: str, message: str,
    ) -> None:
        mock_apm.gws.auto_backup_rules.list.return_value = make_gws_rule_list()

        error = await tool_error(
            admin_server, "update_gws_collab_settings", mock_ctx, domain=_DOMAIN_ID, shared_drive_setting=given,
        )

        assert error == {"error": "invalid_argument", "argument": argument, "message": message}
        mock_apm.gws.auto_backup_rules.update_collab_settings.assert_not_called()


class TestUpdateGwsProtectedAccountTypes:
    @pytest.mark.asyncio
    async def test_forwards_both_flags(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        result = await call_tool(
            admin_server, "update_gws_protected_account_types", mock_ctx,
            domain=_DOMAIN_ID, include_unlicensed_accounts=True, include_archived_accounts=False,
        )

        assert result["ok"] is True
        assert result["include_unlicensed_accounts"] is True
        assert result["include_archived_accounts"] is False
        mock_apm.gws.auto_backup_rules.update_protected_account_types.assert_called_once_with(
            _DOMAIN_ID, include_unlicensed_accounts=True, include_archived_accounts=False,
        )
        mock_apm.gws.auto_backup_rules.list.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("given", "unlicensed", "archived"), [
        ({"include_unlicensed_accounts": True}, True, True),
        ({"include_archived_accounts": False}, False, False),
    ], ids=["unlicensed", "archived"])
    async def test_a_flag_that_is_not_given_keeps_its_value(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path,
        given: dict[str, bool], unlicensed: bool, archived: bool,
    ) -> None:
        """The domain protects archived accounts and not unlicensed ones."""
        mock_apm.gws.auto_backup_rules.list.return_value = make_gws_rule_list()

        result = await call_tool(
            admin_server, "update_gws_protected_account_types", mock_ctx, domain=_DOMAIN_ID, **given,
        )

        flags = {"include_unlicensed_accounts": unlicensed, "include_archived_accounts": archived}
        assert result == {"ok": True, "domain": _DOMAIN_ID, **flags}
        mock_apm.gws.auto_backup_rules.update_protected_account_types.assert_called_once_with(_DOMAIN_ID, **flags)
        (entry,) = audit_entries(audit_log)
        assert entry["params"] == {"domain": _DOMAIN_ID, **given}

    @pytest.mark.asyncio
    async def test_no_flag_is_rejected_before_any_request(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        error = await tool_error(
            admin_server, "update_gws_protected_account_types", mock_ctx, domain=_DOMAIN_ID,
        )

        assert error == {
            "error": "invalid_argument", "argument": "include_unlicensed_accounts",
            "message": "Give include_unlicensed_accounts, include_archived_accounts or both.",
        }
        assert mock_apm.mock_calls == []


class TestDeleteGwsAutoBackupRule:
    @pytest.mark.asyncio
    async def test_unknown_rule_fails_at_the_preview(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        mock_apm.gws.auto_backup_rules.list.return_value = make_gws_rule_list()

        error = await tool_error(
            admin_server, "delete_gws_auto_backup_rule", mock_ctx, domain=_DOMAIN_ID, rule_uid="missing",
        )

        assert error == {
            "error": "not_found", "message": "Auto-backup rule 'missing' not found.",
            "resource_type": "GWSAutoBackupRule", "resource_id": "missing",
        }

    @pytest.mark.asyncio
    async def test_preview_then_execute(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        rule = make_gws_auto_backup_rule()
        mock_apm.gws.auto_backup_rules.list.return_value = make_gws_rule_list(rules=(rule,))
        mock_apm.gws.auto_backup_rules.delete.return_value = None

        await assert_destructive_preview_then_execute(
            admin_server,
            mock_ctx,
            "delete_gws_auto_backup_rule",
            {"rule_uid": "rule-001", "domain": _DOMAIN_ID},
            mock_apm.gws.auto_backup_rules.delete,
            expected_target={"uid": "rule-001", "domain": _DOMAIN_ID, "plan_id": "plan-001"},
        )

        mock_apm.gws.auto_backup_rules.delete.assert_called_once_with(rule)
