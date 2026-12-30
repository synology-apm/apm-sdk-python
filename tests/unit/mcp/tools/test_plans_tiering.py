"""Tests for tools/plans/tiering.py (create/update; list/get/delete are in test_plans_protection.py)."""
from __future__ import annotations

from datetime import time
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastmcp import FastMCP

from synology_apm.sdk import ResourceNotFoundError, TieringPlanCreateRequest
from tests.unit.factories import make_location, make_remote_storage
from tests.unit.mcp.conftest import audit_entries, call_tool, make_tiering_plan, tool_error

_CURRENT = make_tiering_plan(
    description="Move old versions", destination=make_location(), run_schedule_by_controller_time=True,
)
_STORAGE = make_remote_storage()
_UNCHANGED: dict[str, Any] = {
    "name": "30-Day Tiering", "tiering_after_days": 30, "destination": _STORAGE, "daily_check_time": time(2, 0),
    "description": "Move old versions", "run_schedule_by_controller_time": True,
}


class TestCreateTieringPlan:
    @pytest.mark.asyncio
    async def test_required_fields_and_defaults(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path
    ) -> None:
        created = make_tiering_plan()
        mock_apm.remote_storages.get.return_value = _STORAGE
        mock_apm.tiering_plans.create.return_value = created
        plan = {"name": "Tiering Plan", "tiering_after_days": 30, "destination": {"identifier": "stor-001"}}

        result = await call_tool(admin_server, "create_tiering_plan", mock_ctx, plan=plan)

        assert result == created.to_dict()
        mock_apm.remote_storages.get.assert_called_once_with("stor-001")
        mock_apm.tiering_plans.create.assert_called_once_with(TieringPlanCreateRequest(
            name="Tiering Plan", tiering_after_days=30, destination=_STORAGE, daily_check_time=time(20, 0),
            description="", run_schedule_by_controller_time=False,
        ))
        [entry] = audit_entries(audit_log)
        assert entry["params"] == {"plan": {"name": "Tiering Plan", "destination": {"identifier": "stor-001"}}}

    @pytest.mark.asyncio
    async def test_run_schedule_by_controller_time_reaches_request(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        mock_apm.remote_storages.get.return_value = _STORAGE
        mock_apm.tiering_plans.create.return_value = make_tiering_plan()

        await call_tool(admin_server, "create_tiering_plan", mock_ctx, plan={
            "name": "Tiering Plan", "tiering_after_days": 30, "destination": {"identifier": "stor-001"},
            "run_schedule_by_controller_time": True, "daily_check_time": "22:05",
        })

        (request,), _ = mock_apm.tiering_plans.create.call_args
        assert request.run_schedule_by_controller_time is True
        assert request.daily_check_time == time(22, 5)

    @pytest.mark.asyncio
    async def test_unknown_storage_creates_nothing(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        mock_apm.remote_storages.get.side_effect = ResourceNotFoundError("not found", "RemoteStorage", "stor-missing")

        error = await tool_error(admin_server, "create_tiering_plan", mock_ctx, plan={
            "name": "Tiering Plan", "tiering_after_days": 30, "destination": {"identifier": "stor-missing"},
        })

        assert (error["error"], error["resource_id"]) == ("not_found", "stor-missing")
        mock_apm.tiering_plans.create.assert_not_called()


class TestUpdateTieringPlan:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(("plan", "changed"), [
        ({"name": "Renamed"}, {"name": "Renamed"}),
        ({"description": ""}, {"description": ""}),
        ({"plan_id": None, "name": "Renamed"}, {"name": "Renamed"}),
        ({"tiering_after_days": 45}, {"tiering_after_days": 45}),
        ({"daily_check_time": "21:30"}, {"daily_check_time": time(21, 30)}),
        ({"run_schedule_by_controller_time": False}, {"run_schedule_by_controller_time": False}),
        (_CURRENT.to_dict(), {}),
        ({**_CURRENT.to_dict(), "tiering_after_days": 45, "server_count": 99}, {"tiering_after_days": 45}),
    ], ids=["name", "description", "null-id", "days", "time", "clock", "get-result", "edited-get-result"])
    async def test_only_the_given_fields_change(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        plan: dict[str, Any], changed: dict[str, Any],
    ) -> None:
        updated = make_tiering_plan(name="As stored")
        mock_apm.tiering_plans.get.return_value = _CURRENT
        mock_apm.remote_storages.get.return_value = _STORAGE
        mock_apm.tiering_plans.update.return_value = updated

        result = await call_tool(admin_server, "update_tiering_plan", mock_ctx, plan_id="tier-001", plan=plan)

        assert result == updated.to_dict()
        mock_apm.tiering_plans.get.assert_called_once_with("tier-001")
        mock_apm.remote_storages.get.assert_called_once_with("stor-001")
        mock_apm.tiering_plans.update.assert_called_once_with(
            "tier-001", TieringPlanCreateRequest(**{**_UNCHANGED, **changed}),
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("current", [_CURRENT, make_tiering_plan(destination=None)], ids=["set", "unreadable"])
    async def test_a_given_destination_replaces_the_current_one(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, current: Any
    ) -> None:
        other = make_remote_storage(storage_id="stor-002", name="Vault-02")
        mock_apm.tiering_plans.get.return_value = current
        mock_apm.remote_storages.get.return_value = other
        mock_apm.tiering_plans.update.return_value = make_tiering_plan()

        await call_tool(
            admin_server, "update_tiering_plan", mock_ctx,
            plan_id="tier-001", plan={"destination": {"identifier": "stor-002"}},
        )

        mock_apm.remote_storages.get.assert_called_once_with("stor-002")
        _, request = mock_apm.tiering_plans.update.call_args.args
        assert request.destination is other
        assert (request.name, request.tiering_after_days) == (current.name, current.tiering_after_days)

    @pytest.mark.asyncio
    async def test_a_destination_that_cannot_be_read_must_be_given(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        mock_apm.tiering_plans.get.return_value = make_tiering_plan(destination=None)

        error = await tool_error(
            admin_server, "update_tiering_plan", mock_ctx, plan_id="tier-001", plan={"name": "Renamed"},
        )

        assert error == {
            "error": "invalid_argument", "argument": "plan.destination",
            "message": "The plan's current destination cannot be read, so it cannot be kept: give destination.",
        }
        mock_apm.tiering_plans.update.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("plan", [{}, {"plan_id": "tier-001", "server_count": 3}], ids=["empty", "read-only"])
    async def test_no_field_to_change_is_rejected_before_any_request(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, plan: dict[str, Any]
    ) -> None:
        error = await tool_error(admin_server, "update_tiering_plan", mock_ctx, plan_id="tier-001", plan=plan)

        assert error == {"error": "invalid_argument", "argument": "plan", "message": "No field to change was given."}
        assert mock_apm.mock_calls == []

    @pytest.mark.asyncio
    async def test_the_object_of_another_plan_is_rejected(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        mock_apm.tiering_plans.get.return_value = _CURRENT

        error = await tool_error(
            admin_server, "update_tiering_plan", mock_ctx,
            plan_id="tier-001", plan={"plan_id": "tier-002", "name": "Renamed"},
        )

        assert (error["error"], error["argument"]) == ("invalid_argument", "plan.plan_id")
        mock_apm.tiering_plans.update.assert_not_called()
