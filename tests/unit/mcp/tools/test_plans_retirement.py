"""Tests for tools/plans/retirement.py (create/update; list/get/delete are in test_plans_protection.py)."""
from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastmcp import FastMCP

from synology_apm.sdk import RetirementPlanCreateRequest, RetirementRetentionPolicy
from tests.unit.factories import make_retirement_plan
from tests.unit.mcp.conftest import audit_entries, call_tool, tool_error

_CURRENT = make_retirement_plan(description="Kept for audits", run_schedule_by_controller_time=True)
_UNCHANGED: dict[str, Any] = {
    "name": "Compliance Retention", "retention_days": 365, "description": "Kept for audits",
    "keep_latest_version": True, "run_schedule_by_controller_time": True,
}


class TestCreateRetirementPlan:
    @pytest.mark.asyncio
    async def test_only_the_name_is_required(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path
    ) -> None:
        created = make_retirement_plan()
        mock_apm.retirement_plans.create.return_value = created

        result = await call_tool(
            admin_server, "create_retirement_plan", mock_ctx, plan={"name": "Compliance Retention"},
        )

        assert result == created.to_dict()
        mock_apm.retirement_plans.create.assert_called_once_with(RetirementPlanCreateRequest(
            name="Compliance Retention", retention_days=None, description="", keep_latest_version=True,
            run_schedule_by_controller_time=False,
        ))
        [entry] = audit_entries(audit_log)
        assert entry["params"] == {"plan": {"name": "Compliance Retention"}}

    @pytest.mark.asyncio
    async def test_run_schedule_by_controller_time_reaches_request(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        mock_apm.retirement_plans.create.return_value = make_retirement_plan()

        await call_tool(
            admin_server, "create_retirement_plan", mock_ctx,
            plan={"name": "Retention Plan", "run_schedule_by_controller_time": True},
        )

        (request,), _ = mock_apm.retirement_plans.create.call_args
        assert request.run_schedule_by_controller_time is True


class TestUpdateRetirementPlan:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(("plan", "changed"), [
        ({"name": "Renamed"}, {"name": "Renamed"}),
        ({"description": ""}, {"description": ""}),
        ({"plan_id": None, "name": "Renamed"}, {"name": "Renamed"}),
        ({"retention": {"days": 90}}, {"retention_days": 90}),
        ({"retention": {"days": None}}, {"retention_days": None}),
        ({"retention": {"keep_latest_version": False}}, {"keep_latest_version": False}),
        ({"run_schedule_by_controller_time": False}, {"run_schedule_by_controller_time": False}),
        (_CURRENT.to_dict(), {}),
        ({**_CURRENT.to_dict(), "name": "Renamed", "workload_count": 99}, {"name": "Renamed"}),
    ], ids=["name", "description", "null-id", "days", "keep-all", "keep-latest", "clock", "get-result", "edited-get-result"])
    async def test_only_the_given_fields_change(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        plan: dict[str, Any], changed: dict[str, Any],
    ) -> None:
        updated = make_retirement_plan(name="As stored")
        mock_apm.retirement_plans.get.return_value = _CURRENT
        mock_apm.retirement_plans.update.return_value = updated

        result = await call_tool(admin_server, "update_retirement_plan", mock_ctx, plan_id="ret-001", plan=plan)

        assert result == updated.to_dict()
        mock_apm.retirement_plans.get.assert_called_once_with("ret-001")
        mock_apm.retirement_plans.update.assert_called_once_with(
            "ret-001", RetirementPlanCreateRequest(**{**_UNCHANGED, **changed}),
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("plan", [{}, {"plan_id": "ret-001", "workload_count": 3}], ids=["empty", "read-only"])
    async def test_no_field_to_change_is_rejected_before_any_request(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path, plan: dict[str, Any]
    ) -> None:
        error = await tool_error(admin_server, "update_retirement_plan", mock_ctx, plan_id="ret-001", plan=plan)

        assert error == {"error": "invalid_argument", "argument": "plan", "message": "No field to change was given."}
        assert mock_apm.mock_calls == []
        [entry] = audit_entries(audit_log)
        assert entry["outcome"] == "error: InvalidArgumentError"

    @pytest.mark.asyncio
    async def test_an_empty_section_changes_something_only_over_a_missing_one(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        mock_apm.retirement_plans.get.side_effect = [_CURRENT, make_retirement_plan(retention=None)]
        mock_apm.retirement_plans.update.return_value = _CURRENT
        arguments: dict[str, Any] = {"plan_id": "ret-001", "plan": {"retention": {}}}

        error = await tool_error(admin_server, "update_retirement_plan", mock_ctx, **arguments)
        mock_apm.retirement_plans.update.assert_not_called()
        await call_tool(admin_server, "update_retirement_plan", mock_ctx, **arguments)

        assert error == {"error": "invalid_argument", "argument": "plan", "message": "No field to change was given."}
        _, request = mock_apm.retirement_plans.update.call_args.args
        assert (request.retention_days, request.keep_latest_version) == (None, True)

    @pytest.mark.asyncio
    async def test_the_object_of_another_plan_is_rejected(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        mock_apm.retirement_plans.get.return_value = _CURRENT

        error = await tool_error(
            admin_server, "update_retirement_plan", mock_ctx,
            plan_id="ret-001", plan={"plan_id": "ret-002", "name": "Renamed"},
        )

        assert error == {
            "error": "invalid_argument", "argument": "plan.plan_id",
            "message": "plan.plan_id is 'ret-002', but this call addresses 'ret-001'.",
        }
        mock_apm.retirement_plans.update.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_current_value_that_cannot_be_sent_back_must_be_given(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        mock_apm.retirement_plans.get.return_value = make_retirement_plan(retention=None)

        error = await tool_error(
            admin_server, "update_retirement_plan", mock_ctx, plan_id="ret-001", plan={"name": "Renamed"},
        )

        assert (error["error"], error["argument"]) == ("invalid_argument", "plan.retention")
        assert error["message"].startswith("plan.retention: ")
        assert error["message"].endswith(
            " This is the current value, which cannot be sent back: give this field."
        )
        mock_apm.retirement_plans.update.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_section_given_over_a_missing_one_takes_the_create_defaults(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        mock_apm.retirement_plans.get.return_value = make_retirement_plan(retention=None)
        mock_apm.retirement_plans.update.return_value = make_retirement_plan(
            retention=RetirementRetentionPolicy(days=90, keep_latest_version=True),
        )

        await call_tool(
            admin_server, "update_retirement_plan", mock_ctx, plan_id="ret-001", plan={"retention": {"days": 90}},
        )

        _, request = mock_apm.retirement_plans.update.call_args.args
        assert (request.retention_days, request.keep_latest_version) == (90, True)
