"""synology-apm-cli activity — backup and restore activity record query commands."""
from __future__ import annotations

import typer

from synology_apm.cli._async import run_async
from synology_apm.cli._columns import (
    BACKUP_ACTIVITY_COLUMNS,
    RESTORE_ACTIVITY_COLUMNS,
    backup_activity_to_csv_row,
    restore_activity_to_csv_row,
)
from synology_apm.cli._console import esc
from synology_apm.cli._context import app_context
from synology_apm.cli._display import (
    print_activity_detail,
    print_list_footer,
    print_restore_activity_detail,
)
from synology_apm.cli._helpers import apm_session
from synology_apm.cli._options import (
    ACTIVITY_ID_OPTION,
    HISTORY_OPTION,
    LATEST_BY_WORKLOAD_NAME_ARGUMENT,
    LIMIT_OPTION,
    LIST_OUTPUT_OPTION,
    OFFSET_OPTION,
    OUTPUT_OPTION,
    PAGE_ALL_OPTION,
    QUIET_OPTION,
    SEARCH_OPTION,
    SINCE_OPTION,
    UNTIL_OPTION,
    VERBOSE_OPTION,
    YES_OPTION,
)
from synology_apm.cli._render import build_table
from synology_apm.cli._serializers import activity_to_dict
from synology_apm.cli._validate import (
    BACKUP_ACTIVITY_STATUS_ARGS,
    GWS_TYPE_ARGS,
    M365_TYPE_ARGS,
    MACHINE_TYPE_ARGS,
    RESTORE_ACTIVITY_STATUS_ARGS,
    parse_enum_list,
    parse_time_range,
    require_input,
    resolve_by_name_or_id,
    validate_name_or_id_args,
)
from synology_apm.cli.commands._actions import _cancel_activity
from synology_apm.cli.output import (
    ListOutputFormat,
    OutputFormat,
    console,
    dispatch_output,
    dispatch_paginated_list,
)

app = typer.Typer()
_backup_app  = typer.Typer(help="Query backup activity records.", no_args_is_help=True)
_restore_app = typer.Typer(help="Query restore activity records.", no_args_is_help=True)
app.add_typer(_backup_app,  name="backup")
app.add_typer(_restore_app, name="restore")


# ═══════════════════════════════════════════════════════════════════════════
# synology-apm-cli activity backup
# ═══════════════════════════════════════════════════════════════════════════

@_backup_app.command("list")
@run_async
async def backup_list(
    ctx: typer.Context,
    status: list[str] | None = typer.Option(
        None, "--status",
        help="Repeatable: queuing / backing_up / canceling / success / failed / partial / canceled",
    ),
    search: str | None = SEARCH_OPTION,
    machine_type: list[str] | None = typer.Option(
        None, "--machine-type",
        help="Machine sub-type filter, repeatable: pc / ps / vm / fs",
    ),
    m365_type: list[str] | None = typer.Option(
        None, "--m365-type",
        help="M365 service type filter, repeatable: exchange / onedrive / chat / sharepoint / teams / group",
    ),
    gws_type: list[str] | None = typer.Option(
        None, "--gws-type",
        help="GWS service type filter, repeatable: drive / mail / contact / calendar / shared_drive",
    ),
    namespace: list[str] | None = typer.Option(
        None, "--namespace", "-n",
        help=(
            "Repeatable. Show only activities on the specified backup server(s) "
            "(get namespace from synology-apm-cli infra server list --verbose)"
        ),
    ),
    since: str | None = SINCE_OPTION,
    until: str | None = UNTIL_OPTION,
    history: bool = HISTORY_OPTION,
    limit: int = LIMIT_OPTION,
    offset: int = OFFSET_OPTION,
    page_all: bool = PAGE_ALL_OPTION,
    output: ListOutputFormat = LIST_OUTPUT_OPTION,
    verbose: bool = VERBOSE_OPTION,
) -> None:
    """List backup activity records.

    Prints a hint instead of an empty table when there are no ongoing tasks and --history
    was not given.
    """
    status_enums = parse_enum_list(status, BACKUP_ACTIVITY_STATUS_ARGS, "status")
    machine_type_enums = parse_enum_list(machine_type, MACHINE_TYPE_ARGS, "machine-type")
    m365_type_enums = parse_enum_list(m365_type, M365_TYPE_ARGS, "m365-type")
    gws_type_enums = parse_enum_list(gws_type, GWS_TYPE_ARGS, "gws-type")
    since_dt, until_dt = parse_time_range(since, until)

    async with apm_session(ctx, spinner="Fetching backup activities...") as apm:
        result = await dispatch_paginated_list(
            lambda off, lim: apm.activities.backup.list(
                status=status_enums,
                keyword=search,
                machine_types=machine_type_enums,
                m365_types=m365_type_enums,
                gws_types=gws_type_enums,
                namespace=namespace,
                since=since_dt,
                until=until_dt,
                history=history,
                limit=lim,
                offset=off,
            ),
            limit=limit, offset=offset, page_all=page_all, output=output,
            to_dict=activity_to_dict, to_csv_row=backup_activity_to_csv_row,
        )

    if result is None:
        return

    activities, total = result

    if not activities and not history:
        console.print("No ongoing backup tasks.")
        console.print("Use --history to view completed activities.")
        return

    console.print(build_table(BACKUP_ACTIVITY_COLUMNS, activities, verbose=verbose))
    print_list_footer(console, len(activities), total, offset)


@_backup_app.command("get")
@run_async
async def backup_get(
    ctx: typer.Context,
    name: str | None = LATEST_BY_WORKLOAD_NAME_ARGUMENT,
    activity_id: str | None = ACTIVITY_ID_OPTION,
    output: OutputFormat = OUTPUT_OPTION,
) -> None:
    """Show backup activity details and logs.

    \b
    Search mode (by workload name, returns the latest):
      synology-apm-cli activity backup get <WORKLOAD_NAME>
    Direct mode (by Activity ID):
      synology-apm-cli activity backup get --id <activity-id>
    """
    validate_name_or_id_args(ctx, name, activity_id)
    async with apm_session(ctx) as apm:
        act = await resolve_by_name_or_id(
            name, activity_id, apm.activities.backup.get, apm.activities.backup.get_latest_by_workload_name,
        )

    if dispatch_output(act, output, activity_to_dict):
        return

    console.print(f"[bold]Activity Detail — {esc(act.workload_name)}[/bold]")
    console.print("─" * 44)
    print_activity_detail(console, act, show_workload=True)


@_backup_app.command("cancel")
@run_async
async def backup_cancel(
    ctx: typer.Context,
    activity_id: str | None = typer.Option(
        None, "--id", help="Activity ID (from synology-apm-cli activity backup list)"
    ),
    yes: bool = YES_OPTION,
    quiet: bool = QUIET_OPTION,
) -> None:
    """Cancel a running backup activity (requires confirmation).

    \b
    Example:
      synology-apm-cli activity backup cancel --id <activity-id>
    """
    activity_id = require_input(ctx, activity_id, "--id")
    async with apm_session(ctx, abortable=True) as apm:
        await _cancel_activity(
            app_context(ctx), apm.activities.backup, activity_id, "backup", yes=yes, quiet=quiet,
        )


# ═══════════════════════════════════════════════════════════════════════════
# synology-apm-cli activity restore
# ═══════════════════════════════════════════════════════════════════════════

@_restore_app.command("list")
@run_async
async def restore_list(
    ctx: typer.Context,
    status: list[str] | None = typer.Option(
        None, "--status",
        help=(
            "Repeatable: preparing / restoring / canceling / sandbox_ready / ready_for_migrate "
            "/ migrate_vm_manually / migrating / success / failed / partial / canceled. "
            "ready_for_migrate also matches ready sandboxes; "
            "sandbox_ready combines only with ready_for_migrate"
        ),
    ),
    search: str | None = SEARCH_OPTION,
    since: str | None = SINCE_OPTION,
    until: str | None = UNTIL_OPTION,
    history: bool = HISTORY_OPTION,
    limit: int = LIMIT_OPTION,
    offset: int = OFFSET_OPTION,
    page_all: bool = PAGE_ALL_OPTION,
    output: ListOutputFormat = LIST_OUTPUT_OPTION,
    verbose: bool = VERBOSE_OPTION,
) -> None:
    """List restore activity records.

    Prints a hint instead of an empty table when there are no ongoing tasks and --history
    was not given.
    """
    status_enums = parse_enum_list(status, RESTORE_ACTIVITY_STATUS_ARGS, "status")
    since_dt, until_dt = parse_time_range(since, until)

    async with apm_session(ctx, spinner="Fetching restore activities...") as apm:
        result = await dispatch_paginated_list(
            lambda off, lim: apm.activities.restore.list(
                status=status_enums,
                keyword=search,
                since=since_dt,
                until=until_dt,
                history=history,
                limit=lim,
                offset=off,
            ),
            limit=limit, offset=offset, page_all=page_all, output=output,
            to_dict=activity_to_dict, to_csv_row=restore_activity_to_csv_row,
        )

    if result is None:
        return

    activities, total = result

    if not activities and not history:
        console.print("No ongoing restore tasks.")
        console.print("Use --history to view completed activities.")
        return

    console.print(build_table(RESTORE_ACTIVITY_COLUMNS, activities, verbose=verbose))
    print_list_footer(console, len(activities), total, offset)


@_restore_app.command("get")
@run_async
async def restore_get(
    ctx: typer.Context,
    name: str | None = LATEST_BY_WORKLOAD_NAME_ARGUMENT,
    activity_id: str | None = ACTIVITY_ID_OPTION,
    output: OutputFormat = OUTPUT_OPTION,
) -> None:
    """Show restore activity details and logs.

    \b
    Search mode (by workload name, returns the latest):
      synology-apm-cli activity restore get <WORKLOAD_NAME>
    Direct mode (by Activity ID):
      synology-apm-cli activity restore get --id <activity-id>
    """
    validate_name_or_id_args(ctx, name, activity_id)
    async with apm_session(ctx) as apm:
        act = await resolve_by_name_or_id(
            name, activity_id, apm.activities.restore.get, apm.activities.restore.get_latest_by_workload_name,
        )

    if dispatch_output(act, output, activity_to_dict):
        return

    console.print(f"[bold]Restore Activity Detail — {esc(act.workload_name)}[/bold]")
    console.print("─" * 44)
    print_restore_activity_detail(console, act)


@_restore_app.command("cancel")
@run_async
async def restore_cancel(
    ctx: typer.Context,
    activity_id: str | None = typer.Option(
        None, "--id", help="Activity ID (from synology-apm-cli activity restore list)"
    ),
    yes: bool = YES_OPTION,
    quiet: bool = QUIET_OPTION,
) -> None:
    """Cancel a running restore activity (requires confirmation).

    Canceling a sandbox also deletes its VM.

    \b
    Example:
      synology-apm-cli activity restore cancel --id <activity-id>
    """
    activity_id = require_input(ctx, activity_id, "--id")

    async with apm_session(ctx, abortable=True) as apm:
        await _cancel_activity(
            app_context(ctx), apm.activities.restore, activity_id, "restore", yes=yes, quiet=quiet,
        )
