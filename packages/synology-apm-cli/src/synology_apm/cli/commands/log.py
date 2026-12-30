"""synology-apm-cli log — server-scoped log commands."""
from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime
from typing import Any

import typer

from synology_apm.cli._async import run_async
from synology_apm.cli._columns import (
    ACTIVITY_LOG_COLUMNS,
    DRIVE_LOG_COLUMNS,
    USER_EVENT_LOG_COLUMNS,
    activity_log_to_csv_row,
    drive_log_to_csv_row,
    user_event_log_to_csv_row,
)
from synology_apm.cli._console import esc
from synology_apm.cli._display import (
    print_list_footer,
)
from synology_apm.cli._helpers import apm_session
from synology_apm.cli._options import (
    LIMIT_OPTION,
    LIST_OUTPUT_OPTION,
    OFFSET_OPTION,
    PAGE_ALL_OPTION,
    SEARCH_OPTION,
    SERVER_ID_OPTION,
    SERVER_NAME_ARGUMENT,
    SINCE_OPTION,
    UNTIL_OPTION,
    VERBOSE_OPTION,
)
from synology_apm.cli._render import Column, build_table
from synology_apm.cli._serializers import activity_log_to_dict, log_to_dict
from synology_apm.cli._validate import (
    APM_ACTIVITY_LOG_TYPE_ARGS,
    LOG_LEVEL_ARGS,
    parse_enum_list,
    parse_enum_scalar,
    parse_time_range,
    resolve_by_name_or_id,
    validate_name_or_id_args,
)
from synology_apm.cli.errors import EXIT_ERROR, err_console
from synology_apm.cli.output import ListOutputFormat, console, dispatch_paginated_list
from synology_apm.sdk import (
    APMClient,
    BackupServer,
    BackupServerType,
    LogLevel,
)

app = typer.Typer()

_LEVEL_OPTION = typer.Option(
    None, "--level",
    help="Severity filter, repeatable: info / warning / error",
)


def _parse_level(level: list[str] | None) -> list[LogLevel] | None:
    return parse_enum_list(level, LOG_LEVEL_ARGS, "level")


def _list_help(summary: str, subcommand: str) -> str:
    """Build a `log <subcommand> list --help` text: summary plus the Search/Direct mode
    example shared by every log list command."""
    return (
        f"{summary}\n\n"
        f"\b\nSearch mode (server name or hostname):\n"
        f"  synology-apm-cli log {subcommand} list \"apm-server-01\"\n\n"
        f"\b\nDirect mode (server ID from synology-apm-cli infra server list --verbose):\n"
        f"  synology-apm-cli log {subcommand} list --id <server-id>"
    )

_activity_app   = typer.Typer(name="activity",   help="Activity logs.",           no_args_is_help=True)
_drive_app      = typer.Typer(name="drive",      help="Drive information logs.",  no_args_is_help=True)
_conn_app       = typer.Typer(name="connection", help="Connection logs.",         no_args_is_help=True)
_system_app     = typer.Typer(name="system",     help="Advanced system logs.",    no_args_is_help=True)

app.add_typer(_activity_app,   name="activity")
app.add_typer(_drive_app,      name="drive")
app.add_typer(_conn_app,       name="connection")
app.add_typer(_system_app,     name="system")


# ── Argument validation ───────────────────────────────────────────────────────

async def _resolve_server(apm: APMClient, name: str | None, server_id: str | None) -> BackupServer:
    """Resolve server search or direct ID to a BackupServer, and enforce DP-only requirement."""
    server = await resolve_by_name_or_id(name, server_id, apm.backup_servers.get, apm.backup_servers.get_by_name)
    if server.server_type != BackupServerType.DP:
        err_console.print(
            f"[red]✗[/red] '{esc(server.name)}' is a NAS server — "
            "log commands only work on DP (ActiveProtect Appliance) servers."
        )
        raise typer.Exit(code=EXIT_ERROR)
    return server


# ── Shared list runner ────────────────────────────────────────────────────────

async def _run_log_list(
    ctx: typer.Context,
    *,
    name: str | None,
    server_id: str | None,
    since: str | None,
    until: str | None,
    limit: int,
    offset: int,
    page_all: bool,
    output: ListOutputFormat,
    verbose: bool,
    spinner: str,
    list_fn: Callable[
        [APMClient, BackupServer, datetime | None, datetime | None, int, int],
        Awaitable[tuple[Sequence[Any], int | None]],
    ],
    to_dict: Callable[[Any], dict[str, Any]],
    to_csv_row: Callable[[Any], dict[str, Any]],
    columns: Sequence[Column[Any]],
) -> None:
    """Shared body for the four `log <kind> list` commands.

    Validates the server argument, opens the session, pages via list_fn, and
    renders either the dispatched output format or the given table layout.
    Only DP (ActiveProtect Appliance) servers are supported; a NAS server exits 1.
    verbose adds the resolved server's raw ID and namespace as trailing columns.
    """
    validate_name_or_id_args(ctx, name, server_id, exclusive_msg="<server> cannot be used with --id")
    since_dt, until_dt = parse_time_range(since, until)

    async with apm_session(ctx, spinner=spinner) as apm:
        server = await _resolve_server(apm, name, server_id)
        result = await dispatch_paginated_list(
            lambda off, lim: list_fn(apm, server, since_dt, until_dt, off, lim),
            limit=limit, offset=offset, page_all=page_all, output=output,
            to_dict=to_dict, to_csv_row=to_csv_row,
        )

    if result is None:
        return

    logs, total = result

    server_columns: tuple[Column[Any], ...] = (
        Column(
            "Server ID", lambda _: server.backup_server_id, {"min_width": 36, "no_wrap": True}, verbose_only=True,
        ),
        Column("Namespace", lambda _: server.namespace, {"min_width": 36, "no_wrap": True}, verbose_only=True),
    )
    console.print(build_table([*columns, *server_columns], logs, verbose=verbose, expand=True))
    print_list_footer(console, len(logs), total, offset)


# ═══════════════════════════════════════════════════════════════════════════════
# synology-apm-cli log activity list
# ═══════════════════════════════════════════════════════════════════════════════

@_activity_app.command("list", help=_list_help("List activity logs for a backup server.", "activity"))
@run_async
async def activity_list(
    ctx: typer.Context,
    name: str | None = SERVER_NAME_ARGUMENT,
    server_id: str | None = SERVER_ID_OPTION,
    level: list[str] | None = _LEVEL_OPTION,
    log_type: str | None = typer.Option(
        None, "--type",
        help="Log type filter: protection / system / data_access",
    ),
    since: str | None = SINCE_OPTION,
    until: str | None = UNTIL_OPTION,
    search: str | None = SEARCH_OPTION,
    offset: int = OFFSET_OPTION,
    limit: int = LIMIT_OPTION,
    page_all: bool = PAGE_ALL_OPTION,
    output: ListOutputFormat = LIST_OUTPUT_OPTION,
    verbose: bool = VERBOSE_OPTION,
) -> None:
    level_enums = _parse_level(level)
    log_type_enum = parse_enum_scalar(log_type, APM_ACTIVITY_LOG_TYPE_ARGS, "type")

    await _run_log_list(
        ctx, name=name, server_id=server_id, since=since, until=until,
        limit=limit, offset=offset, page_all=page_all, output=output, verbose=verbose,
        spinner="Fetching activity logs...",
        list_fn=lambda apm, server, s, u, off, lim: apm.logs.list_activity(
            server, levels=level_enums, log_type=log_type_enum,
            since=s, until=u, keyword=search, limit=lim, offset=off,
        ),
        to_dict=activity_log_to_dict,
        to_csv_row=activity_log_to_csv_row,
        columns=ACTIVITY_LOG_COLUMNS,
    )


# ═══════════════════════════════════════════════════════════════════════════════
# synology-apm-cli log drive list
# ═══════════════════════════════════════════════════════════════════════════════

@_drive_app.command("list", help=_list_help("List drive information logs for a backup server.", "drive"))
@run_async
async def drive_list(
    ctx: typer.Context,
    name: str | None = SERVER_NAME_ARGUMENT,
    server_id: str | None = SERVER_ID_OPTION,
    level: list[str] | None = _LEVEL_OPTION,
    since: str | None = SINCE_OPTION,
    until: str | None = UNTIL_OPTION,
    search: str | None = SEARCH_OPTION,
    location: str | None = typer.Option(None, "--location", help="Drive location filter"),
    offset: int = OFFSET_OPTION,
    limit: int = LIMIT_OPTION,
    page_all: bool = PAGE_ALL_OPTION,
    output: ListOutputFormat = LIST_OUTPUT_OPTION,
    verbose: bool = VERBOSE_OPTION,
) -> None:
    level_enums = _parse_level(level)

    await _run_log_list(
        ctx, name=name, server_id=server_id, since=since, until=until,
        limit=limit, offset=offset, page_all=page_all, output=output, verbose=verbose,
        spinner="Fetching drive logs...",
        list_fn=lambda apm, server, s, u, off, lim: apm.logs.list_drive(
            server, levels=level_enums, since=s, until=u,
            keyword=search, location=location, limit=lim, offset=off,
        ),
        to_dict=log_to_dict,
        to_csv_row=drive_log_to_csv_row,
        columns=DRIVE_LOG_COLUMNS,
    )


# ═══════════════════════════════════════════════════════════════════════════════
# synology-apm-cli log connection list
# ═══════════════════════════════════════════════════════════════════════════════

@_conn_app.command("list", help=_list_help("List connection logs for a backup server.", "connection"))
@run_async
async def connection_list(
    ctx: typer.Context,
    name: str | None = SERVER_NAME_ARGUMENT,
    server_id: str | None = SERVER_ID_OPTION,
    level: list[str] | None = _LEVEL_OPTION,
    since: str | None = SINCE_OPTION,
    until: str | None = UNTIL_OPTION,
    search: str | None = SEARCH_OPTION,
    offset: int = OFFSET_OPTION,
    limit: int = LIMIT_OPTION,
    page_all: bool = PAGE_ALL_OPTION,
    output: ListOutputFormat = LIST_OUTPUT_OPTION,
    verbose: bool = VERBOSE_OPTION,
) -> None:
    level_enums = _parse_level(level)
    await _run_log_list(
        ctx, name=name, server_id=server_id, since=since, until=until,
        limit=limit, offset=offset, page_all=page_all, output=output, verbose=verbose,
        spinner="Fetching connection logs...",
        list_fn=lambda apm, server, s, u, off, lim: apm.logs.list_connection(
            server, levels=level_enums, since=s, until=u,
            keyword=search, limit=lim, offset=off,
        ),
        to_dict=log_to_dict,
        to_csv_row=user_event_log_to_csv_row,
        columns=USER_EVENT_LOG_COLUMNS,
    )


# ═══════════════════════════════════════════════════════════════════════════════
# synology-apm-cli log system list
# ═══════════════════════════════════════════════════════════════════════════════

@_system_app.command("list", help=_list_help("List advanced system logs for a backup server.", "system"))
@run_async
async def system_list(
    ctx: typer.Context,
    name: str | None = SERVER_NAME_ARGUMENT,
    server_id: str | None = SERVER_ID_OPTION,
    level: list[str] | None = _LEVEL_OPTION,
    since: str | None = SINCE_OPTION,
    until: str | None = UNTIL_OPTION,
    search: str | None = SEARCH_OPTION,
    offset: int = OFFSET_OPTION,
    limit: int = LIMIT_OPTION,
    page_all: bool = PAGE_ALL_OPTION,
    output: ListOutputFormat = LIST_OUTPUT_OPTION,
    verbose: bool = VERBOSE_OPTION,
) -> None:
    level_enums = _parse_level(level)
    await _run_log_list(
        ctx, name=name, server_id=server_id, since=since, until=until,
        limit=limit, offset=offset, page_all=page_all, output=output, verbose=verbose,
        spinner="Fetching system logs...",
        list_fn=lambda apm, server, s, u, off, lim: apm.logs.list_system(
            server, levels=level_enums, since=s, until=u,
            keyword=search, limit=lim, offset=off,
        ),
        to_dict=log_to_dict,
        to_csv_row=user_event_log_to_csv_row,
        columns=USER_EVENT_LOG_COLUMNS,
    )
