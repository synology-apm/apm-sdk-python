"""Backup and restore activity tools."""
from __future__ import annotations

from typing import Annotated, Any

from fastmcp import Context

from synology_apm.mcp._enums import (
    BackupActivityStatusLiteral,
    GWSWorkloadTypeLiteral,
    M365WorkloadTypeLiteral,
    MachineWorkloadTypeLiteral,
    RestoreActivityStatusLiteral,
)
from synology_apm.mcp._errors import InvalidArgumentError
from synology_apm.mcp._helpers import (
    JSON_LIST_VALIDATOR,
    LIST_RESULT_SUFFIX,
    LimitParam,
    OffsetParam,
    SinceParam,
    ToolResult,
    UntilParam,
    get_result,
    list_result,
    parse_dt_optional,
    to_enum_list,
)
from synology_apm.mcp._models import WorkloadKey
from synology_apm.mcp._registrar import ToolRegistrar
from synology_apm.mcp._security import DESTRUCTIVE_PREVIEW_SUFFIX, audit_params, destructive_tool, run_audited_tool
from synology_apm.mcp._workloads import fetch_workload
from synology_apm.sdk import (
    ActivityWorkloadType,
    APMClient,
    BackupActivity,
    BackupActivityStatus,
    GWSWorkloadType,
    InvalidOperationError,
    M365WorkloadType,
    MachineWorkloadType,
    RestoreActivity,
    RestoreActivityStatus,
    Workload,
)


def _restore_target(activity: RestoreActivity) -> dict[str, Any]:
    """The preview of a restore activity: what it is, and the workload it restores."""
    shown = (
        "activity_id", "status", "restore_type", "restore_destination",
        "workload_name", "workload_id", "workload_namespace",
    )
    details = activity.to_dict()
    return {name: details[name] for name in shown}


# finished_at does not tell a finished activity: an ongoing one, such as a sandbox that is ready,
# can have it set too.
_FINISHED = {
    BackupActivityStatus.SUCCESS, BackupActivityStatus.FAILED,
    BackupActivityStatus.PARTIAL, BackupActivityStatus.CANCELED,
    RestoreActivityStatus.SUCCESS, RestoreActivityStatus.FAILED,
    RestoreActivityStatus.PARTIAL, RestoreActivityStatus.CANCELED,
}


def _require_ongoing(activity: BackupActivity | RestoreActivity) -> None:
    """Raise InvalidOperationError if the activity has finished, so there is nothing to cancel."""
    if activity.status in _FINISHED:
        raise InvalidOperationError(
            f"The activity has already finished with status {activity.status.value}, so it cannot be canceled.",
            resource_type=type(activity).__name__,
            resource_id=activity.activity_id,
        )


async def _get_cancelable_restore(apm: APMClient, activity_id: str) -> RestoreActivity:
    """Resolve a restore activity, or raise InvalidOperationError if it cannot be canceled."""
    activity = await apm.activities.restore.get(activity_id, include_logs=False)
    _require_ongoing(activity)
    if activity.workload_type is ActivityWorkloadType.UNKNOWN:
        raise InvalidOperationError(
            "A restore activity whose workload type is unknown cannot be canceled.",
            resource_type="RestoreActivity",
            resource_id=activity.activity_id,
        )
    return activity


async def _scope(apm: APMClient, key: WorkloadKey | None) -> Workload | None:
    """The single workload a list is restricted to, if any."""
    return (await fetch_workload(apm, key)).workload if key is not None else None


def register(registrar: ToolRegistrar) -> None:
    @registrar.tool(description=(
        "List the ongoing backup activities, or with history=true the completed ones instead, newest first. "
        "since and until compare with the start time, keyword with the workload and plan names. namespaces are "
        "those of backup servers (see list_backup_servers); workload limits the list to one workload. "
        f"machine_types, m365_types and gws_types are mutually exclusive: pass only one. {LIST_RESULT_SUFFIX}"
    ))
    async def list_backup_activities(
        ctx: Context,
        status: Annotated[list[BackupActivityStatusLiteral], JSON_LIST_VALIDATOR] | None = None,
        machine_types: Annotated[list[MachineWorkloadTypeLiteral], JSON_LIST_VALIDATOR] | None = None,
        m365_types: Annotated[list[M365WorkloadTypeLiteral], JSON_LIST_VALIDATOR] | None = None,
        gws_types: Annotated[list[GWSWorkloadTypeLiteral], JSON_LIST_VALIDATOR] | None = None,
        namespaces: Annotated[list[str], JSON_LIST_VALIDATOR] | None = None,
        workload: WorkloadKey | None = None,
        since: SinceParam = None,
        until: UntilParam = None,
        keyword: str | None = None,
        history: bool = False,
        limit: LimitParam = 100,
        offset: OffsetParam = 0,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        type_filters = {"machine_types": machine_types, "m365_types": m365_types, "gws_types": gws_types}
        given = [name for name, value in type_filters.items() if value]
        if len(given) > 1:
            raise InvalidArgumentError(
                given[1], "machine_types, m365_types, and gws_types are mutually exclusive — pass only one."
            )

        status_filter = to_enum_list(BackupActivityStatus, status)
        machine_filter = to_enum_list(MachineWorkloadType, machine_types)
        m365_filter = to_enum_list(M365WorkloadType, m365_types)
        gws_filter = to_enum_list(GWSWorkloadType, gws_types)
        namespace_filter = namespaces if namespaces else None
        since_at, until_at = parse_dt_optional(since, "since"), parse_dt_optional(until, "until")
        scope = await _scope(apm, workload)

        return await list_result(
            apm.activities.backup.list(
                status=status_filter,
                machine_types=machine_filter,
                m365_types=m365_filter,
                gws_types=gws_filter,
                namespace=namespace_filter,
                workload=scope,
                since=since_at,
                until=until_at,
                keyword=keyword,
                history=history,
                limit=limit,
                offset=offset,
            ),
            lambda x: x.to_dict(),
            offset=offset,
        )

    @registrar.tool(description="Get a single backup activity by activity_id, including log entries. Use list_backup_activities to find the ID.")
    async def get_backup_activity(ctx: Context, activity_id: str) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await get_result(apm.activities.backup.get(activity_id), lambda x: x.to_dict())

    @registrar.tool(description=(
        "List the ongoing restore activities, or with history=true the completed ones instead, newest first. "
        "since and until compare with the start time, keyword with the workload and plan names; workload limits "
        "the list to one workload. The status ready_for_migrate also matches sandbox_ready, and sandbox_ready "
        f"can only be combined with ready_for_migrate. {LIST_RESULT_SUFFIX}"
    ))
    async def list_restore_activities(
        ctx: Context,
        status: Annotated[list[RestoreActivityStatusLiteral], JSON_LIST_VALIDATOR] | None = None,
        workload: WorkloadKey | None = None,
        since: SinceParam = None,
        until: UntilParam = None,
        keyword: str | None = None,
        history: bool = False,
        limit: LimitParam = 100,
        offset: OffsetParam = 0,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        if status and "sandbox_ready" in status and "ready_for_migrate" not in status and len(set(status)) > 1:
            raise InvalidArgumentError(
                "status",
                "sandbox_ready can only be combined with ready_for_migrate in one status filter. "
                "List the other statuses with a separate call.",
            )
        status_filter = to_enum_list(RestoreActivityStatus, status)
        since_at, until_at = parse_dt_optional(since, "since"), parse_dt_optional(until, "until")
        scope = await _scope(apm, workload)

        return await list_result(
            apm.activities.restore.list(
                status=status_filter,
                workload=scope,
                since=since_at,
                until=until_at,
                keyword=keyword,
                history=history,
                limit=limit,
                offset=offset,
            ),
            lambda x: x.to_dict(),
            offset=offset,
        )

    @registrar.tool(description=(
        "Get a single restore activity by activity_id, including log entries. Use list_restore_activities "
        "to find the ID. Pass include_logs=false when only its status is needed (for example while polling); "
        "log_entries is then null. For an instant sandbox, finished_at and duration_seconds give when it became ready."
    ))
    async def get_restore_activity(ctx: Context, activity_id: str, include_logs: bool = True) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await get_result(apm.activities.restore.get(activity_id, include_logs=include_logs), lambda x: x.to_dict())

    @registrar.tool("operator", description="Cancel a running backup activity by activity_id. Fails if it has already finished.")
    async def cancel_backup_activity(ctx: Context, activity_id: str) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _cancel() -> dict[str, Any]:
            activity = await apm.activities.backup.get(activity_id, include_logs=False)
            _require_ongoing(activity)
            await apm.activities.backup.cancel(activity)
            return {"ok": True, "activity_id": activity_id}

        return await run_audited_tool(_cancel(), "cancel_backup_activity", audit_params(activity_id=activity_id))

    @registrar.tool("operator", destructive=True, description=(
        "Cancel a running restore activity by activity_id. Fails if it has already finished. For a sandbox, this stops and deletes its VM. "
        f"{DESTRUCTIVE_PREVIEW_SUFFIX}"
    ))
    async def cancel_restore_activity(ctx: Context, activity_id: str, confirm: bool = False) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _cancel(activity: RestoreActivity) -> dict[str, Any]:
            await apm.activities.restore.cancel(activity)
            return {"ok": True, "activity_id": activity_id}

        return await destructive_tool(
            confirm=confirm,
            action="cancel_restore_activity",
            warning=(
                "This stops the restore. An ongoing sandbox (restore_type instant_sandbox) is stopped and its "
                "VM is deleted. Pass confirm=true to proceed."
            ),
            resolve_coro=_get_cancelable_restore(apm, activity_id),
            preview_target_fn=_restore_target,
            execute_fn=_cancel,
            params=audit_params(activity_id=activity_id, confirm=confirm),
        )
