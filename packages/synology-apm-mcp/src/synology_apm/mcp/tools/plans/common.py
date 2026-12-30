"""What the tools of every plan family share: the first steps of an update, and deletion."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from fastmcp import Context

from synology_apm.mcp._helpers import ToolResult
from synology_apm.mcp._models import Section
from synology_apm.mcp._registrar import ToolRegistrar
from synology_apm.mcp._requests import check_self_id, given_fields
from synology_apm.mcp._security import audit_params, destructive_tool
from synology_apm.sdk import APMClient

_PlanT = TypeVar("_PlanT")


async def plan_and_changes(
    get: Callable[[str], Awaitable[_PlanT]], plan_id: str, changes: Section
) -> tuple[_PlanT, dict[str, Any]]:
    """The first steps of every plan update: the current plan, and what the caller gave to change in it.

    Lay the second over the first with ``updated_input()``, after the family's own checks.
    """
    given = given_fields("plan", changes)
    current = await get(plan_id)
    check_self_id("plan", given, "plan_id", plan_id)
    return current, given


def register_delete_plan_tool(
    registrar: ToolRegistrar,
    *,
    name: str,
    description: str,
    warning: str,
    collection_fn: Callable[[APMClient], Any],
    usage_field: str = "workload_count",
) -> None:
    """Register a delete_*_plan tool: resolve by plan_id, then preview-or-execute.

    usage_field is the plan's count of what is assigned to it, which the preview shows.
    """

    async def _delete(ctx: Context, plan_id: str, confirm: bool = False) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _execute(plan: Any) -> dict[str, Any]:
            await collection_fn(apm).delete(plan)
            return {"ok": True, "plan_id": plan_id}

        return await destructive_tool(
            confirm=confirm,
            action=name,
            warning=warning,
            resolve_coro=collection_fn(apm).get(plan_id),
            preview_target_fn=lambda p: {
                "name": p.name, "plan_id": p.plan_id, usage_field: getattr(p, usage_field),
            },
            execute_fn=_execute,
            params=audit_params(plan_id=plan_id, confirm=confirm),
        )

    registrar.tool("admin", name=name, destructive=True, description=description)(_delete)
