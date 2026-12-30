"""Every failure of a tool call reaches the client as the standard error dict."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastmcp import FastMCP

from synology_apm.sdk import ConnectionTimeoutError, ResourceNotFoundError
from tests.unit.factories import make_gws_rule_list, make_m365_rule_list
from tests.unit.mcp.conftest import client_error, tool_error

_SCOPES: dict[str, dict[str, str]] = {
    "machine": {},
    "m365": {"tenant_id": "tenant-001", "workload_type": "exchange"},
    "gws": {"domain": "gwsdemo.example.com", "workload_type": "mail"},
}


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", _SCOPES)
async def test_unknown_plan_id_in_a_workload_list(
    mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, kind: str
) -> None:
    missing = ResourceNotFoundError("not found", "RetirementPlan", "plan-missing")
    mock_apm.plans.get.side_effect = missing
    mock_apm.retirement_plans.get.side_effect = missing

    error = await tool_error(
        admin_server, f"list_{kind}_workloads", mock_ctx, plan_ids=["plan-missing"], **_SCOPES[kind]
    )

    assert (error["error"], error["resource_id"]) == ("not_found", "plan-missing")


_DOMAIN = {"domain": "x.example.com"}
_TEAMS_OFF = {"tenant_id": "tenant-x", "collab_settings": {"teams": {"plan_id": ""}}}
_DRIVES_OFF = {**_DOMAIN, "shared_drive_setting": {"plan_id": ""}}
_ONE_FLAG = {**_DOMAIN, "include_archived_accounts": True}
# (tool, arguments, SDK method that fails)
_OWNER_UPDATES: list[tuple[str, dict[str, Any], str]] = [
    ("update_m365_collab_settings", _TEAMS_OFF, "list"),
    ("update_m365_collab_settings", _TEAMS_OFF, "update_collab_settings"),
    ("update_gws_collab_settings", {**_DOMAIN, "shared_drive_setting": None}, "update_collab_settings"),
    ("update_gws_collab_settings", _DRIVES_OFF, "list"),
    ("update_gws_collab_settings", _DRIVES_OFF, "update_collab_settings"),
    ("update_gws_protected_account_types", _ONE_FLAG, "list"),
    ("update_gws_protected_account_types", _ONE_FLAG, "update_protected_account_types"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(("tool", "arguments", "failing"), _OWNER_UPDATES)
@pytest.mark.parametrize(("lookup_result", "resource"), [
    (ResourceNotFoundError("tenant or domain not found", "Owner", "x"), ("Owner", "x")),
    (None, ("unknown", "")),
    (ConnectionTimeoutError("timed out"), ("unknown", "")),
], ids=["unknown-owner", "known-owner", "lookup-fails"])
async def test_not_found_in_an_update_of_tenant_or_domain_settings_names_an_unknown_owner(
    mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
    tool: str, arguments: dict[str, Any], failing: str, lookup_result: Exception | None, resource: tuple[str, str],
) -> None:
    mock_apm.m365.auto_backup_rules.list.return_value = make_m365_rule_list()
    mock_apm.gws.auto_backup_rules.list.return_value = make_gws_rule_list()
    kind, lookup = ("m365", "get_m365_tenant") if "m365" in tool else ("gws", "get_gws_domain")
    rules = getattr(mock_apm, kind).auto_backup_rules
    getattr(rules, failing).side_effect = ResourceNotFoundError("Resource not found", "unknown", "")
    getattr(mock_apm.saas, lookup).side_effect = lookup_result

    error = await tool_error(admin_server, tool, mock_ctx, **arguments)

    assert (error["error"], error["resource_type"], error["resource_id"]) == ("not_found", *resource)


@pytest.mark.asyncio
@pytest.mark.parametrize("argument", ["since", "until"])
@pytest.mark.parametrize(("tool", "arguments"), [
    ("list_backup_activities", {}),
    ("list_restore_activities", {}),
    ("list_activity_logs", {"server_id": "srv-001"}),
    ("list_drive_logs", {"server_id": "srv-001"}),
    ("list_connection_logs", {"server_id": "srv-001"}),
    ("list_system_logs", {"server_id": "srv-001"}),
    ("list_workload_versions", {"workload": {"category": "machine", "workload_id": "wl-001", "namespace": "default"}}),
])
async def test_unparsable_time_names_the_argument(
    mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
    tool: str, arguments: dict[str, Any], argument: str,
) -> None:
    error = await tool_error(admin_server, tool, mock_ctx, **arguments, **{argument: "yesterday"})

    assert (error["error"], error["argument"]) == ("invalid_argument", argument)
    assert "'yesterday'" in error["message"]
    mock_apm.backup_servers.get.assert_not_called()
    mock_apm.machine.workloads.get.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(("tool", "arguments", "argument"), [
    ("get_backup_activity", {}, "activity_id"),
    ("get_backup_activity", {"activity_id": "act-001", "verbose": True}, "verbose"),
    ("list_backup_activities", {"status": ["success", "exploded"]}, "status[1]"),
    (
        "start_machine_sandbox",
        {
            "workload": {"category": "machine", "workload_id": "wl-001", "namespace": "default"},
            "settings": {"disks": [{"controller": "nvme"}]},
        },
        "settings.disks[0].controller",
    ),
], ids=["missing", "unknown", "list-entry", "nested"])
async def test_argument_outside_the_schema_is_named(
    client_server: Callable[[str], FastMCP], tool: str, arguments: dict[str, Any], argument: str
) -> None:
    error = await client_error(client_server("admin"), tool, arguments)

    assert (error["error"], error["argument"]) == ("invalid_argument", argument)
    assert error["message"].startswith(f"{argument}: ")


@pytest.mark.asyncio
async def test_rejected_arguments_are_not_repeated_in_the_error(client_server: Callable[[str], FastMCP]) -> None:
    error = await client_error(
        client_server("admin"), "add_remote_storage", {"storage": {"storage_type": "amazon_s3", "secret_key": ["storage-secret-01"]}},
    )

    assert error["argument"] == "storage.secret_key"
    assert "storage-secret-01" not in str(error)


@pytest.mark.asyncio
@pytest.mark.parametrize(("argument", "value"), [("limit", 0), ("limit", -1), ("offset", -1)])
async def test_page_out_of_bounds_is_rejected_before_any_request(
    mock_apm: MagicMock, client_server: Callable[[str], FastMCP], argument: str, value: int
) -> None:
    error = await client_error(client_server("readonly"), "list_backup_servers", {argument: value})

    assert (error["error"], error["argument"]) == ("invalid_argument", argument)
    mock_apm.backup_servers.list.assert_not_called()


@pytest.mark.asyncio
async def test_every_paginated_tool_declares_the_page_bounds(admin_server: FastMCP) -> None:
    lower_bounds = {
        (tool.name, name): tool.parameters["properties"][name].get("minimum")
        for tool in await admin_server.list_tools()
        for name in ("limit", "offset")
        if name in tool.parameters["properties"]
    }

    assert ("list_machine_workloads", "limit") in lower_bounds
    assert lower_bounds == {key: 1 if key[1] == "limit" else 0 for key in lower_bounds}
