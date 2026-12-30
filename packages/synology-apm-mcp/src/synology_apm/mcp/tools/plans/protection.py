"""Protection plan tools: list, get and delete for every category; create and update per category."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from fastmcp import Context

from synology_apm.mcp._enums import WorkloadCategoryLiteral
from synology_apm.mcp._errors import InvalidArgumentError
from synology_apm.mcp._helpers import LIST_RESULT_SUFFIX, LimitParam, OffsetParam, ToolResult, get_result, list_result
from synology_apm.mcp._models import (
    BackupCopyDestinationInput,
    BackupCopyPolicyInput,
    GWSPlanChanges,
    GWSPlanInput,
    M365PlanChanges,
    M365PlanInput,
    MachinePlanChanges,
    MachinePlanInput,
    PlanInput,
    Section,
)
from synology_apm.mcp._registrar import ToolRegistrar
from synology_apm.mcp._requests import (
    backup_copy_config,
    check_new_backup_window,
    gws_plan_request,
    m365_plan_request,
    machine_plan_request,
    updated_input,
)
from synology_apm.mcp._security import DESTRUCTIVE_PREVIEW_SUFFIX, audit_params, run_audited_tool
from synology_apm.mcp.tools.plans.common import plan_and_changes, register_delete_plan_tool
from synology_apm.sdk import (
    APMClient,
    BackupCopyConfig,
    BackupServer,
    ProtectionPlan,
    RemoteStorage,
    ResourceNotFoundError,
    VersionCopyStatus,
    WorkloadCategory,
)

_PlanT = TypeVar("_PlanT", bound=PlanInput)
_RequestT = TypeVar("_RequestT")


# ── Backup Copy ───────────────────────────────────────────────────────────────

_SERVER_PAGE = 500


async def _find_destination(
    apm: APMClient, destination: BackupCopyDestinationInput
) -> BackupServer | RemoteStorage:
    """The server or storage a destination names. A server is named by its namespace, which is not its id."""
    if destination.is_remote_storage:
        return await apm.remote_storages.get(destination.identifier)
    offset = 0
    while True:
        servers, total = await apm.backup_servers.list(limit=_SERVER_PAGE, offset=offset)
        server = next((server for server in servers if server.namespace == destination.identifier), None)
        if server is not None:
            return server
        offset += len(servers)
        if not servers or (total is not None and offset >= total):
            raise ResourceNotFoundError(
                f"No backup server has namespace {destination.identifier!r}.",
                resource_type="BackupServer",
                resource_id=destination.identifier,
            )


async def _backup_copy(apm: APMClient, policy: BackupCopyPolicyInput | None) -> BackupCopyConfig | None:
    if policy is None:
        return None
    return backup_copy_config(policy, await _find_destination(apm, policy.destination))


def _has_unreadable_backup_copy(plan: ProtectionPlan) -> bool:
    """Whether the plan has a Backup Copy that it reports as none, because its destination cannot be resolved."""
    status = plan.backup_copy_status
    return plan.backup_copy_policy is None and status is not None and status.status is not VersionCopyStatus.NOT_ENABLED


def _check_unreadable_backup_copy(current: ProtectionPlan, updated: PlanInput, discard: bool) -> None:
    """An update that would drop a Backup Copy it cannot read needs the caller's word, and only such an update."""
    dropped = _has_unreadable_backup_copy(current) and updated.backup_copy_policy is None
    if discard and not dropped:
        raise InvalidArgumentError(
            "discard_unreadable_backup_copy",
            "discard_unreadable_backup_copy has no effect: it applies only when the plan's Backup Copy destination "
            "cannot be read and no backup_copy_policy is given.",
        )
    if dropped and not discard:
        raise InvalidArgumentError(
            "plan.backup_copy_policy",
            "This plan has a Backup Copy whose destination cannot be read, so the update cannot keep it. Give "
            "backup_copy_policy with a destination to replace it, or pass discard_unreadable_backup_copy=true to "
            "turn Backup Copy off.",
        )


# ── Create and update ─────────────────────────────────────────────────────────


async def _create(
    apm: APMClient,
    plan: _PlanT,
    to_request: Callable[[_PlanT, BackupCopyConfig | None], _RequestT],
    create: Callable[[_RequestT], Awaitable[ProtectionPlan]],
) -> dict[str, Any]:
    request = to_request(plan, await _backup_copy(apm, plan.backup_copy_policy))
    return (await create(request)).to_dict()


async def _update(
    apm: APMClient,
    plan_id: str,
    changes: Section,
    discard_unreadable_backup_copy: bool,
    *,
    category: WorkloadCategory,
    model: type[_PlanT],
    to_request: Callable[[_PlanT, BackupCopyConfig | None], _RequestT],
    update: Callable[[str, _RequestT], Awaitable[ProtectionPlan]],
) -> dict[str, Any]:
    current, given = await plan_and_changes(apm.plans.get, plan_id, changes)
    if current.category is not category:
        actual = current.category.value
        raise InvalidArgumentError(
            "plan_id", f"Plan {current.name!r} is a {actual} plan: use update_{actual}_protection_plan.",
        )
    state = current.to_dict()
    check_new_backup_window(given, state)
    updated = updated_input("plan", state, given, model)
    _check_unreadable_backup_copy(current, updated, discard_unreadable_backup_copy)
    request = to_request(updated, await _backup_copy(apm, updated.backup_copy_policy))
    return (await update(plan_id, request)).to_dict()


def _create_desc(label: str, more_defaults: str = "") -> str:
    return (
        f"Create a {label} protection plan (fails if the name is taken). plan has the shape get_protection_plan "
        "returns; only name is required. Omitted fields take the defaults in the schema: keep 30 days, daily at "
        f"02:00, no Backup Copy{more_defaults}."
    )


def _update_desc(label: str) -> str:
    return (
        f"Update a {label} protection plan by ID. plan holds only what changes, in the shape get_protection_plan "
        "returns: an omitted field keeps its current value, a given one replaces it (a list whole). "
        "null is a value where the schema allows it (backup_copy_policy: null "
        "turns Backup Copy off). A result of get_protection_plan, or an item of list_protection_plans, can be "
        "edited and sent back. If the plan has a Backup Copy whose destination cannot be read, the update "
        "is refused unless plan gives a new backup_copy_policy or discard_unreadable_backup_copy is true."
    )


def register(registrar: ToolRegistrar) -> None:
    @registrar.tool(description=f"List protection plans. keyword matches the name. {LIST_RESULT_SUFFIX}")
    async def list_protection_plans(
        ctx: Context,
        category: WorkloadCategoryLiteral | None = None,
        keyword: str | None = None,
        limit: LimitParam = 100,
        offset: OffsetParam = 0,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        cat = WorkloadCategory(category) if category else None
        return await list_result(
            apm.plans.list(category=cat, keyword=keyword, limit=limit, offset=offset),
            lambda x: x.to_dict(),
            offset=offset,
        )

    @registrar.tool(description="Get a single protection plan by ID. Use list_protection_plans (optionally with keyword) to find the ID.")
    async def get_protection_plan(
        ctx: Context,
        plan_id: str,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await get_result(apm.plans.get(plan_id), lambda x: x.to_dict())

    register_delete_plan_tool(
        registrar,
        name="delete_protection_plan",
        description=f"Delete a protection plan by ID. {DESTRUCTIVE_PREVIEW_SUFFIX}",
        warning=(
            "This permanently deletes the protection plan. "
            "A plan still assigned to workloads, or used as a server template, cannot be deleted. "
            "Pass confirm=true to proceed."
        ),
        collection_fn=lambda apm: apm.plans,
    )

    @registrar.tool("admin", description=_create_desc(
        "machine", ", default device settings, database backup off, no backup window, default tasks",
    ))
    async def create_machine_protection_plan(ctx: Context, plan: MachinePlanInput) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await run_audited_tool(
            _create(apm, plan, machine_plan_request, apm.machine.plans.create),
            "create_machine_protection_plan",
            audit_params(plan=plan),
        )

    @registrar.tool("admin", idempotent=True, description=_update_desc("machine"))
    async def update_machine_protection_plan(
        ctx: Context, plan_id: str, plan: MachinePlanChanges, discard_unreadable_backup_copy: bool = False,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await run_audited_tool(
            _update(
                apm, plan_id, plan, discard_unreadable_backup_copy,
                category=WorkloadCategory.MACHINE, model=MachinePlanInput,
                to_request=machine_plan_request, update=apm.machine.plans.update,
            ),
            "update_machine_protection_plan",
            audit_params(plan_id=plan_id, plan=plan),
        )

    @registrar.tool("admin", description=_create_desc("Microsoft 365"))
    async def create_m365_protection_plan(ctx: Context, plan: M365PlanInput) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await run_audited_tool(
            _create(apm, plan, m365_plan_request, apm.m365.plans.create),
            "create_m365_protection_plan",
            audit_params(plan=plan),
        )

    @registrar.tool("admin", idempotent=True, description=_update_desc("Microsoft 365"))
    async def update_m365_protection_plan(
        ctx: Context, plan_id: str, plan: M365PlanChanges, discard_unreadable_backup_copy: bool = False,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await run_audited_tool(
            _update(
                apm, plan_id, plan, discard_unreadable_backup_copy,
                category=WorkloadCategory.M365, model=M365PlanInput,
                to_request=m365_plan_request, update=apm.m365.plans.update,
            ),
            "update_m365_protection_plan",
            audit_params(plan_id=plan_id, plan=plan),
        )

    @registrar.tool("admin", description=_create_desc("Google Workspace"))
    async def create_gws_protection_plan(ctx: Context, plan: GWSPlanInput) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await run_audited_tool(
            _create(apm, plan, gws_plan_request, apm.gws.plans.create),
            "create_gws_protection_plan",
            audit_params(plan=plan),
        )

    @registrar.tool("admin", idempotent=True, description=_update_desc("Google Workspace"))
    async def update_gws_protection_plan(
        ctx: Context, plan_id: str, plan: GWSPlanChanges, discard_unreadable_backup_copy: bool = False,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await run_audited_tool(
            _update(
                apm, plan_id, plan, discard_unreadable_backup_copy,
                category=WorkloadCategory.GWS, model=GWSPlanInput,
                to_request=gws_plan_request, update=apm.gws.plans.update,
            ),
            "update_gws_protection_plan",
            audit_params(plan_id=plan_id, plan=plan),
        )
