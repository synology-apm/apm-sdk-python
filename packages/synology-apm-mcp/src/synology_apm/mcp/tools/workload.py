"""Workload tools: one list tool per category, and one set of tools for every other operation.

Each of those takes the workload's key, whose category selects the SDK collection (see
``_workloads.py``).
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Annotated, Any

from fastmcp import Context
from pydantic import Field

from synology_apm.mcp._enums import (
    GWSWorkloadTypeLiteral,
    M365WorkloadTypeLiteral,
    MachineWorkloadTypeLiteral,
    VerifyStatusLiteral,
    VersionListStatusLiteral,
    WorkloadStatusLiteral,
)
from synology_apm.mcp._helpers import (
    JSON_LIST_VALIDATOR,
    LIST_RESULT_SUFFIX,
    LimitParam,
    OffsetParam,
    SinceParam,
    ToolResult,
    UntilParam,
    list_result,
    parse_dt_optional,
    resolve_plan_filter,
    to_enum_list,
)
from synology_apm.mcp._models import WorkloadKey
from synology_apm.mcp._registrar import ToolRegistrar
from synology_apm.mcp._security import DESTRUCTIVE_PREVIEW_SUFFIX, audit_params, destructive_tool, run_audited_tool
from synology_apm.mcp._workloads import FetchedWorkload, fetch_workload, workload_to_dict
from synology_apm.sdk import (
    APMClient,
    GWSWorkloadType,
    InvalidOperationError,
    M365WorkloadType,
    MachineWorkloadType,
    ProtectionPlan,
    ResourceNotFoundError,
    RetirementPlan,
    VerifyStatus,
    VersionStatus,
    Workload,
    WorkloadStatus,
)

_ALREADY_RETIRED = "Fails if the workload is already retired."
_LISTED_WORKLOAD = (
    "status and last_backup_at are those of the last backup, whatever its result. Each workload carries key: "
    "pass it unchanged as the workload argument of the other workload tools."
)
_COMMON_FILTERS = (
    "keyword matches the name; namespaces are those of backup servers (see list_backup_servers); is_retired=true "
    "lists the retired workloads instead of the protected ones."
)
_StatusFilter = Annotated[
    Annotated[list[WorkloadStatusLiteral], JSON_LIST_VALIDATOR] | None,
    Field(description="Statuses to list. retired is not one of them: use is_retired=true."),
]
_PlanIdsFilter = Annotated[
    Annotated[list[str], JSON_LIST_VALIDATOR] | None,
    Field(description="The plan_id of plans in list_protection_plans or list_retirement_plans."),
]


def _ok(workload: WorkloadKey, **details: Any) -> dict[str, Any]:
    """The result of an action on a workload: its key as given, and what the action was about."""
    return {"ok": True, "workload": workload.model_dump(mode="json"), **details}


async def _require_ongoing_backup(apm: APMClient, workload: Workload) -> None:
    """Raise InvalidOperationError if no backup of the workload is ongoing: cancelling reports nothing about that."""
    ongoing, _ = await apm.activities.backup.list(workload=workload, limit=1)
    if not ongoing:
        raise InvalidOperationError(
            f"Workload {workload.name!r} has no ongoing backup to cancel. One that was started a moment ago may "
            "not be listed yet: check list_backup_activities, then call again.",
            resource_type="Workload",
            resource_id=workload.workload_id,
        )


def _require_active(workload: Workload) -> None:
    """Raise the InvalidOperationError of the SDK's retire() if the workload is retired, for the preview."""
    if workload.is_retired:
        raise InvalidOperationError(
            f"Workload '{workload.name}' is already retired.",
            resource_type="Workload",
            resource_id=workload.workload_id,
        )


async def _plan_for(apm: APMClient, workload: Workload, plan_id: str) -> ProtectionPlan | RetirementPlan:
    """The plan, of the kind the workload takes: a retirement plan if it is retired, else a protection plan.

    Raises InvalidOperationError if the id is that of a plan of the other kind.
    """
    own, other = (apm.retirement_plans, apm.plans) if workload.is_retired else (apm.plans, apm.retirement_plans)
    try:
        return await own.get(plan_id)
    except ResourceNotFoundError as exc:
        try:
            wrong = await other.get(plan_id)
        except Exception:  # noqa: BLE001 -- this lookup only explains the error at hand, which is raised instead
            raise exc from None
        raise InvalidOperationError(
            f"Workload '{workload.name}' is retired and takes a retirement plan; '{wrong.name}' is a protection plan."
            if workload.is_retired else
            f"Workload '{workload.name}' is not retired and takes a protection plan; '{wrong.name}' is a retirement "
            "plan. Use retire_workload to retire it.",
            resource_type="Workload",
            resource_id=workload.workload_id,
        ) from exc


def _preview_target(workload: Workload) -> dict[str, Any]:
    details = workload.to_dict()
    return {name: details[name] for name in ("name", "category", "workload_type", "workload_id", "namespace")}


async def _owner_checked(result: ToolResult, offset: int, lookup: Callable[[], Awaitable[object]]) -> ToolResult:
    """Return the listing as it is, after looking its tenant or domain up if the first page is empty.

    The list of an unknown tenant or domain is empty like that of one without workloads; the lookup
    raises for the unknown one. A lookup that fails otherwise says nothing about it and is ignored.
    """
    if offset == 0 and not result["items"]:
        try:
            await lookup()
        except ResourceNotFoundError:
            raise
        except Exception:  # noqa: BLE001 -- the list itself was read, so it is returned
            return result
    return result


def register(registrar: ToolRegistrar) -> None:
    # ── list ──────────────────────────────────────────────────────────────────

    @registrar.tool(description=(
        f"List machine workloads. {_COMMON_FILTERS} hypervisor_id applies to VM workloads only. verify_status "
        "applies to PS and VM workloads only, and PC and file server workloads can still be listed with it: "
        f"combine it with workload_types. {_LISTED_WORKLOAD} {LIST_RESULT_SUFFIX}"
    ))
    async def list_machine_workloads(
        ctx: Context,
        workload_types: Annotated[list[MachineWorkloadTypeLiteral], JSON_LIST_VALIDATOR] | None = None,
        namespaces: Annotated[list[str], JSON_LIST_VALIDATOR] | None = None,
        is_retired: bool = False,
        keyword: str | None = None,
        plan_ids: _PlanIdsFilter = None,
        hypervisor_id: str | None = None,
        status: _StatusFilter = None,
        verify_status: Annotated[list[VerifyStatusLiteral], JSON_LIST_VALIDATOR] | None = None,
        limit: LimitParam = 100,
        offset: OffsetParam = 0,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        plans = await resolve_plan_filter(apm, plan_ids)
        return await list_result(
            apm.machine.workloads.list(
                workload_types=to_enum_list(MachineWorkloadType, workload_types),
                namespace=namespaces,
                plan=plans,
                is_retired=is_retired,
                keyword=keyword,
                hypervisor_id=hypervisor_id,
                status=to_enum_list(WorkloadStatus, status),
                verify_status=to_enum_list(VerifyStatus, verify_status),
                limit=limit,
                offset=offset,
            ),
            workload_to_dict,
            offset=offset,
        )

    @registrar.tool(description=(
        "List the M365 workloads of one workload_type of a tenant; call once per type for a full inventory. "
        f"{_COMMON_FILTERS} {_LISTED_WORKLOAD} {LIST_RESULT_SUFFIX}"
    ))
    async def list_m365_workloads(
        ctx: Context,
        tenant_id: str,
        workload_type: M365WorkloadTypeLiteral,
        namespaces: Annotated[list[str], JSON_LIST_VALIDATOR] | None = None,
        is_retired: bool = False,
        keyword: str | None = None,
        plan_ids: _PlanIdsFilter = None,
        status: _StatusFilter = None,
        limit: LimitParam = 100,
        offset: OffsetParam = 0,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        plans = await resolve_plan_filter(apm, plan_ids)
        result = await list_result(
            apm.m365.workloads.list(
                tenant_id,
                workload_type=M365WorkloadType(workload_type),
                namespace=namespaces,
                plan=plans,
                is_retired=is_retired,
                keyword=keyword,
                status=to_enum_list(WorkloadStatus, status),
                limit=limit,
                offset=offset,
            ),
            workload_to_dict,
            offset=offset,
        )
        return await _owner_checked(result, offset, lambda: apm.saas.get_m365_tenant(tenant_id))

    @registrar.tool(description=(
        "List the GWS (Google Workspace) workloads of one workload_type of a domain; call once per type for a "
        f"full inventory. {_COMMON_FILTERS} {_LISTED_WORKLOAD} {LIST_RESULT_SUFFIX}"
    ))
    async def list_gws_workloads(
        ctx: Context,
        domain: str,
        workload_type: GWSWorkloadTypeLiteral,
        namespaces: Annotated[list[str], JSON_LIST_VALIDATOR] | None = None,
        is_retired: bool = False,
        keyword: str | None = None,
        plan_ids: _PlanIdsFilter = None,
        status: _StatusFilter = None,
        limit: LimitParam = 100,
        offset: OffsetParam = 0,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        plans = await resolve_plan_filter(apm, plan_ids)
        result = await list_result(
            apm.gws.workloads.list(
                domain,
                workload_type=GWSWorkloadType(workload_type),
                namespace=namespaces,
                plan=plans,
                is_retired=is_retired,
                keyword=keyword,
                status=to_enum_list(WorkloadStatus, status),
                limit=limit,
                offset=offset,
            ),
            workload_to_dict,
            offset=offset,
        )
        return await _owner_checked(result, offset, lambda: apm.saas.get_gws_domain(domain))

    # ── get ───────────────────────────────────────────────────────────────────

    @registrar.tool(description="Get a single workload by its key.")
    async def get_workload(ctx: Context, workload: WorkloadKey) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return workload_to_dict((await fetch_workload(apm, workload)).workload)

    # ── backup / cancel ───────────────────────────────────────────────────────

    @registrar.tool("operator", description=(
        f"Trigger an immediate backup of a workload. {_ALREADY_RETIRED}"
    ))
    async def backup_workload(ctx: Context, workload: WorkloadKey) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _backup() -> dict[str, Any]:
            collection, current = await fetch_workload(apm, workload)
            await collection.backup_now(current)
            return _ok(workload)

        return await run_audited_tool(_backup(), "backup_workload", audit_params(workload=workload))

    @registrar.tool("operator", description=(
        "Cancel the ongoing backup of a workload. Fails if the workload has none, which includes every retired "
        "workload."
    ))
    async def cancel_workload_backup(ctx: Context, workload: WorkloadKey) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _cancel() -> dict[str, Any]:
            collection, current = await fetch_workload(apm, workload)
            await _require_ongoing_backup(apm, current)
            await collection.cancel_backup(current)
            return _ok(workload)

        return await run_audited_tool(_cancel(), "cancel_workload_backup", audit_params(workload=workload))

    # ── versions ──────────────────────────────────────────────────────────────

    @registrar.tool(description=(
        "List the backup versions of a workload, newest first. In-progress versions are never returned. "
        f"{LIST_RESULT_SUFFIX}"
    ))
    async def list_workload_versions(
        ctx: Context,
        workload: WorkloadKey,
        since: SinceParam = None,
        until: UntilParam = None,
        status: Annotated[list[VersionListStatusLiteral], JSON_LIST_VALIDATOR] | None = None,
        limit: LimitParam = 20,
        offset: OffsetParam = 0,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        since_at, until_at = parse_dt_optional(since, "since"), parse_dt_optional(until, "until")
        collection, current = await fetch_workload(apm, workload)
        return await list_result(
            collection.list_versions(
                current,
                since=since_at,
                until=until_at,
                statuses=to_enum_list(VersionStatus, status),
                limit=limit,
                offset=offset,
            ),
            lambda x: x.to_dict(),
            offset=offset,
        )

    @registrar.tool(description=(
        "Get a backup version of a workload by version_id. Without version_id it returns the newest version of any "
        "status, a canceled or failed backup's included."
    ))
    async def get_workload_version(
        ctx: Context, workload: WorkloadKey, version_id: str | None = None,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        collection, current = await fetch_workload(apm, workload)
        if version_id:
            version = await collection.get_version(current, version_id)
        else:
            version = await collection.get_latest_version(current)
        return version.to_dict()

    @registrar.tool("admin", description=(
        "Lock a workload's backup version to prevent automatic deletion."
    ))
    async def lock_workload_version(ctx: Context, workload: WorkloadKey, version_id: str) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _lock() -> dict[str, Any]:
            collection, current = await fetch_workload(apm, workload)
            await collection.lock_version(await collection.get_version(current, version_id))
            return _ok(workload, version_id=version_id, locked=True)

        return await run_audited_tool(
            _lock(), "lock_workload_version", audit_params(workload=workload, version_id=version_id),
        )

    @registrar.tool("admin", description=(
        "Unlock a workload's backup version to allow automatic deletion."
    ))
    async def unlock_workload_version(ctx: Context, workload: WorkloadKey, version_id: str) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _unlock() -> dict[str, Any]:
            collection, current = await fetch_workload(apm, workload)
            await collection.unlock_version(await collection.get_version(current, version_id))
            return _ok(workload, version_id=version_id, locked=False)

        return await run_audited_tool(
            _unlock(), "unlock_workload_version", audit_params(workload=workload, version_id=version_id),
        )

    # ── plan, retire, delete ──────────────────────────────────────────────────

    @registrar.tool("admin", description=(
        "Reassign a workload to a plan by ID: a protection plan of the workload's own category if the workload "
        "is active, or a retirement plan if it is already retired."
    ))
    async def change_workload_plan(ctx: Context, workload: WorkloadKey, plan_id: str) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _change() -> dict[str, Any]:
            collection, current = await fetch_workload(apm, workload)
            plan = await _plan_for(apm, current, plan_id)
            await collection.change_plan(current, plan)
            return _ok(workload, plan_id=plan_id)

        return await run_audited_tool(
            _change(), "change_workload_plan", audit_params(workload=workload, plan_id=plan_id),
        )

    @registrar.tool("admin", destructive=True, description=(
        f"Move a workload to a retirement plan. {_ALREADY_RETIRED} This is irreversible. "
        f"{DESTRUCTIVE_PREVIEW_SUFFIX}"
    ))
    async def retire_workload(
        ctx: Context,
        workload: WorkloadKey,
        retirement_plan_id: Annotated[str, Field(description="The plan_id of a plan in list_retirement_plans.")],
        confirm: bool = False,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _resolve() -> tuple[FetchedWorkload, RetirementPlan]:
            fetched, plan = await fetch_workload(apm, workload), await apm.retirement_plans.get(retirement_plan_id)
            _require_active(fetched.workload)
            return fetched, plan

        async def _retire(target: tuple[FetchedWorkload, RetirementPlan]) -> dict[str, Any]:
            (collection, current), plan = target
            await collection.retire(current, plan)
            return _ok(workload, retirement_plan_id=retirement_plan_id)

        return await destructive_tool(
            confirm=confirm,
            action="retire_workload",
            warning="This moves the workload to a retirement plan and stops active protection. This is irreversible. Pass confirm=true to proceed.",
            resolve_coro=_resolve(),
            preview_target_fn=lambda target: {
                **_preview_target(target[0].workload),
                "retirement_plan_name": target[1].name,
                "retirement_plan_id": target[1].plan_id,
            },
            execute_fn=_retire,
            params=audit_params(workload=workload, retirement_plan_id=retirement_plan_id, confirm=confirm),
        )

    @registrar.tool("admin", destructive=True, description=(
        "Permanently delete a workload and all its backup data. Deletion continues after the call returns: the "
        f"workload is still listed, with status deleting, until it is gone. {DESTRUCTIVE_PREVIEW_SUFFIX}"
    ))
    async def delete_workload(ctx: Context, workload: WorkloadKey, confirm: bool = False) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _delete(target: FetchedWorkload) -> dict[str, Any]:
            collection, current = target
            await collection.delete(current)
            return _ok(workload)

        return await destructive_tool(
            confirm=confirm,
            action="delete_workload",
            warning="This permanently removes the workload and all its backup data. Pass confirm=true to proceed.",
            resolve_coro=fetch_workload(apm, workload),
            preview_target_fn=lambda target: _preview_target(target.workload),
            execute_fn=_delete,
            params=audit_params(workload=workload, confirm=confirm),
        )
