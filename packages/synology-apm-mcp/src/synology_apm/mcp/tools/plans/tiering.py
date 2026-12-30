"""Tiering plan list/get/create/update/delete tools."""
from __future__ import annotations

from typing import Any

from fastmcp import Context

from synology_apm.mcp._errors import InvalidArgumentError
from synology_apm.mcp._helpers import LIST_RESULT_SUFFIX, LimitParam, OffsetParam, ToolResult, get_result, list_result
from synology_apm.mcp._models import TieringPlanChanges, TieringPlanInput
from synology_apm.mcp._registrar import ToolRegistrar
from synology_apm.mcp._requests import tiering_plan_request, updated_input
from synology_apm.mcp._security import DESTRUCTIVE_PREVIEW_SUFFIX, audit_params, run_audited_tool
from synology_apm.mcp.tools.plans.common import plan_and_changes, register_delete_plan_tool
from synology_apm.sdk import APMClient


def register(registrar: ToolRegistrar) -> None:
    @registrar.tool(description=f"List tiering plans. keyword matches the name. {LIST_RESULT_SUFFIX}")
    async def list_tiering_plans(
        ctx: Context,
        keyword: str | None = None,
        limit: LimitParam = 100,
        offset: OffsetParam = 0,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await list_result(
            apm.tiering_plans.list(keyword=keyword, limit=limit, offset=offset),
            lambda x: x.to_dict(),
            offset=offset,
        )

    @registrar.tool(description="Get a single tiering plan by ID. Use list_tiering_plans (optionally with keyword) to find the ID.")
    async def get_tiering_plan(
        ctx: Context,
        plan_id: str,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await get_result(apm.tiering_plans.get(plan_id), lambda x: x.to_dict())

    @registrar.tool("admin", description=(
        "Create a tiering plan. plan has the shape get_tiering_plan returns; name, tiering_after_days and "
        "destination.identifier are required."
    ))
    async def create_tiering_plan(ctx: Context, plan: TieringPlanInput) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _create() -> dict[str, Any]:
            destination = await apm.remote_storages.get(plan.destination.identifier)
            return (await apm.tiering_plans.create(tiering_plan_request(plan, destination))).to_dict()

        return await run_audited_tool(_create(), "create_tiering_plan", audit_params(plan=plan))

    @registrar.tool("admin", idempotent=True, description=(
        "Update a tiering plan by ID. plan holds only what changes: an omitted field keeps its current value. "
        "If the plan's current destination cannot be read, destination must be given."
    ))
    async def update_tiering_plan(ctx: Context, plan_id: str, plan: TieringPlanChanges) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _update() -> dict[str, Any]:
            current, given = await plan_and_changes(apm.tiering_plans.get, plan_id, plan)
            if current.destination is None and "destination" not in given:
                raise InvalidArgumentError(
                    "plan.destination",
                    "The plan's current destination cannot be read, so it cannot be kept: give destination.",
                )
            updated = updated_input("plan", current.to_dict(), given, TieringPlanInput)
            destination = await apm.remote_storages.get(updated.destination.identifier)
            request = tiering_plan_request(updated, destination)
            return (await apm.tiering_plans.update(plan_id, request)).to_dict()

        return await run_audited_tool(_update(), "update_tiering_plan", audit_params(plan_id=plan_id, plan=plan))

    register_delete_plan_tool(
        registrar,
        name="delete_tiering_plan",
        description=f"Delete a tiering plan by ID. {DESTRUCTIVE_PREVIEW_SUFFIX}",
        warning="This permanently deletes the tiering plan. Pass confirm=true to proceed.",
        collection_fn=lambda apm: apm.tiering_plans,
        usage_field="server_count",
    )
