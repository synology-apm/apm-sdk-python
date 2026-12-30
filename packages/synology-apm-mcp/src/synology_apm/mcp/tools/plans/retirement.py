"""Retirement plan list/get/create/update/delete tools."""
from __future__ import annotations

from typing import Any

from fastmcp import Context

from synology_apm.mcp._helpers import LIST_RESULT_SUFFIX, LimitParam, OffsetParam, ToolResult, get_result, list_result
from synology_apm.mcp._models import RetirementPlanChanges, RetirementPlanInput
from synology_apm.mcp._registrar import ToolRegistrar
from synology_apm.mcp._requests import retirement_plan_request, updated_input
from synology_apm.mcp._security import DESTRUCTIVE_PREVIEW_SUFFIX, audit_params, run_audited_tool
from synology_apm.mcp.tools.plans.common import plan_and_changes, register_delete_plan_tool
from synology_apm.sdk import APMClient


def register(registrar: ToolRegistrar) -> None:
    @registrar.tool(description=f"List retirement plans. keyword matches the name. {LIST_RESULT_SUFFIX}")
    async def list_retirement_plans(
        ctx: Context,
        keyword: str | None = None,
        limit: LimitParam = 100,
        offset: OffsetParam = 0,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await list_result(
            apm.retirement_plans.list(keyword=keyword, limit=limit, offset=offset),
            lambda x: x.to_dict(),
            offset=offset,
        )

    @registrar.tool(description="Get a single retirement plan by ID. Use list_retirement_plans (optionally with keyword) to find the ID.")
    async def get_retirement_plan(
        ctx: Context,
        plan_id: str,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await get_result(apm.retirement_plans.get(plan_id), lambda x: x.to_dict())

    @registrar.tool("admin", description=(
        "Create a retirement plan. plan has the shape get_retirement_plan returns; only name is required."
    ))
    async def create_retirement_plan(ctx: Context, plan: RetirementPlanInput) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _create() -> dict[str, Any]:
            return (await apm.retirement_plans.create(retirement_plan_request(plan))).to_dict()

        return await run_audited_tool(_create(), "create_retirement_plan", audit_params(plan=plan))

    @registrar.tool("admin", idempotent=True, description=(
        "Update a retirement plan by ID. plan holds only what changes: an omitted field keeps its current value."
    ))
    async def update_retirement_plan(ctx: Context, plan_id: str, plan: RetirementPlanChanges) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _update() -> dict[str, Any]:
            current, given = await plan_and_changes(apm.retirement_plans.get, plan_id, plan)
            request = retirement_plan_request(updated_input("plan", current.to_dict(), given, RetirementPlanInput))
            return (await apm.retirement_plans.update(plan_id, request)).to_dict()

        return await run_audited_tool(_update(), "update_retirement_plan", audit_params(plan_id=plan_id, plan=plan))

    register_delete_plan_tool(
        registrar,
        name="delete_retirement_plan",
        description=f"Delete a retirement plan by ID. {DESTRUCTIVE_PREVIEW_SUFFIX}",
        warning="This permanently deletes the retirement plan. Pass confirm=true to proceed.",
        collection_fn=lambda apm: apm.retirement_plans,
    )
