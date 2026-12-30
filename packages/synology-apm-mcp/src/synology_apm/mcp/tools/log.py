"""Log tools: activity, drive, connection, and system logs (DP servers only)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from fastmcp import Context

from synology_apm.mcp._enums import ActivityLogTypeLiteral, LogLevelLiteral
from synology_apm.mcp._errors import InvalidArgumentError
from synology_apm.mcp._helpers import (
    JSON_LIST_VALIDATOR,
    LIST_RESULT_SUFFIX,
    LIST_RESULT_SUFFIX_UNRELIABLE_TOTAL,
    LimitParam,
    OffsetParam,
    ServerIdParam,
    SinceParam,
    ToolResult,
    UntilParam,
    list_result,
    parse_dt_optional,
    to_enum_list,
)
from synology_apm.mcp._registrar import ToolRegistrar
from synology_apm.sdk import APMActivityLogType, APMClient, BackupServer, BackupServerType, LogLevel


async def _resolve_dp_server(apm: APMClient, server_id: str) -> BackupServer:
    """Resolve a backup server, rejecting NAS servers (logs only available on DP)."""
    server = await apm.backup_servers.get(server_id)
    if server.server_type == BackupServerType.NAS:
        raise InvalidArgumentError(
            "server_id",
            f"Log access is not supported for NAS-type server {server.name!r}. Only DP appliances expose logs via this API.",
        )
    return server


async def _list_dp_server_logs(
    apm: APMClient,
    server_id: str,
    sdk_list_fn: Callable[..., Any],
    *,
    limit: int,
    offset: int,
    **extra_kwargs: Any,
) -> dict[str, Any]:
    """Shared body of the list_*_logs tools."""
    dp_server = await _resolve_dp_server(apm, server_id)
    coro = sdk_list_fn(dp_server, limit=limit, offset=offset, **extra_kwargs)
    return await list_result(coro, lambda x: x.to_dict(), limit=limit, offset=offset)


def register(registrar: ToolRegistrar) -> None:
    @registrar.tool(description=(
        f"List APM activity logs of a backup server (DP appliances only). {LIST_RESULT_SUFFIX_UNRELIABLE_TOTAL}"
    ))
    async def list_activity_logs(
        ctx: Context,
        server_id: ServerIdParam,
        levels: Annotated[list[LogLevelLiteral], JSON_LIST_VALIDATOR] | None = None,
        log_type: ActivityLogTypeLiteral | None = None,
        since: SinceParam = None,
        until: UntilParam = None,
        keyword: str | None = None,
        limit: LimitParam = 25,
        offset: OffsetParam = 0,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await _list_dp_server_logs(
            apm, server_id, apm.logs.list_activity,
            limit=limit, offset=offset,
            levels=to_enum_list(LogLevel, levels),
            log_type=APMActivityLogType(log_type) if log_type else None,
            since=parse_dt_optional(since, "since"),
            until=parse_dt_optional(until, "until"),
            keyword=keyword,
        )

    @registrar.tool(description=(
        f"List drive/disk logs of a backup server (DP appliances only). {LIST_RESULT_SUFFIX}"
    ))
    async def list_drive_logs(
        ctx: Context,
        server_id: ServerIdParam,
        levels: Annotated[list[LogLevelLiteral], JSON_LIST_VALIDATOR] | None = None,
        since: SinceParam = None,
        until: UntilParam = None,
        keyword: str | None = None,
        location: str | None = None,
        limit: LimitParam = 25,
        offset: OffsetParam = 0,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await _list_dp_server_logs(
            apm, server_id, apm.logs.list_drive,
            limit=limit, offset=offset,
            levels=to_enum_list(LogLevel, levels),
            since=parse_dt_optional(since, "since"),
            until=parse_dt_optional(until, "until"),
            keyword=keyword,
            location=location,
        )

    @registrar.tool(description=(
        f"List connection/authentication logs of a backup server (DP appliances only). {LIST_RESULT_SUFFIX}"
    ))
    async def list_connection_logs(
        ctx: Context,
        server_id: ServerIdParam,
        levels: Annotated[list[LogLevelLiteral], JSON_LIST_VALIDATOR] | None = None,
        since: SinceParam = None,
        until: UntilParam = None,
        keyword: str | None = None,
        limit: LimitParam = 25,
        offset: OffsetParam = 0,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await _list_dp_server_logs(
            apm, server_id, apm.logs.list_connection,
            limit=limit, offset=offset,
            levels=to_enum_list(LogLevel, levels),
            since=parse_dt_optional(since, "since"),
            until=parse_dt_optional(until, "until"),
            keyword=keyword,
        )

    @registrar.tool(description=(
        f"List advanced system logs of a backup server (DP appliances only). {LIST_RESULT_SUFFIX}"
    ))
    async def list_system_logs(
        ctx: Context,
        server_id: ServerIdParam,
        levels: Annotated[list[LogLevelLiteral], JSON_LIST_VALIDATOR] | None = None,
        since: SinceParam = None,
        until: UntilParam = None,
        keyword: str | None = None,
        limit: LimitParam = 25,
        offset: OffsetParam = 0,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await _list_dp_server_logs(
            apm, server_id, apm.logs.list_system,
            limit=limit, offset=offset,
            levels=to_enum_list(LogLevel, levels),
            since=parse_dt_optional(since, "since"),
            until=parse_dt_optional(until, "until"),
            keyword=keyword,
        )
