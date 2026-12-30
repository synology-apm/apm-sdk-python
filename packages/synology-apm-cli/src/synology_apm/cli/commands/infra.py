"""synology-apm-cli infra — Management Server, backup server, remote storage and hypervisor commands."""
from __future__ import annotations

import typer

from synology_apm.cli import _prompt
from synology_apm.cli._async import run_async
from synology_apm.cli._columns import (
    BACKUP_SERVER_COLUMNS,
    HYPERVISOR_COLUMNS,
    REMOTE_STORAGE_COLUMNS,
    hypervisor_to_csv_row,
    server_to_csv_row,
)
from synology_apm.cli._console import Markup, esc
from synology_apm.cli._context import app_context
from synology_apm.cli._display import (
    _COPY_PROGRESS_STATUSES,
    fmt_bytes,
    fmt_copy_reason,
    fmt_copy_status,
    fmt_count,
    fmt_encryption_enabled,
    fmt_hypervisor_type,
    fmt_management_url,
    fmt_remote_storage_status,
    fmt_remote_storage_type,
    fmt_server_status,
    fmt_usage_pct,
    print_list_footer,
)
from synology_apm.cli._helpers import apm_session
from synology_apm.cli._labels import _WORKLOAD_STAT_LABEL
from synology_apm.cli._options import (
    LIMIT_OPTION,
    LIST_OUTPUT_OPTION,
    OFFSET_OPTION,
    OUTPUT_OPTION,
    PAGE_ALL_OPTION,
    QUIET_OPTION,
    SEARCH_OPTION,
    SERVER_ID_OPTION,
    SERVER_NAME_ARGUMENT,
    YES_OPTION,
)
from synology_apm.cli._render import Field, build_table, print_fields
from synology_apm.cli._validate import (
    BACKUP_SERVER_TYPE_ARGS,
    SERVER_STATUS_ARGS,
    _resolve_tiering_plan,
    parse_enum_list,
    resolve_by_name_or_id,
    validate_name_or_id_args,
)
from synology_apm.cli.errors import EXIT_USAGE, err_console
from synology_apm.cli.output import (
    ListOutputFormat,
    OutputFormat,
    cell,
    console,
    dispatch_list_output,
    dispatch_output,
    dispatch_paginated_list,
)
from synology_apm.sdk import (
    BackupServer,
    Hypervisor,
    RemoteStorage,
    SiteInfo,
    SiteStorageStats,
    VersionCopyStatus,
    WorkloadStatType,
)

app = typer.Typer()

_server_app = typer.Typer(help="Manage backup servers.", no_args_is_help=True)
app.add_typer(_server_app, name="server")

_remote_storage_app = typer.Typer(help="Manage remote storage devices.", no_args_is_help=True)
app.add_typer(_remote_storage_app, name="storage")

_hypervisor_app = typer.Typer(help="Manage hypervisor inventory servers.", no_args_is_help=True)
app.add_typer(_hypervisor_app, name="hypervisor")


_WORKLOAD_STAT_ORDER = [
    WorkloadStatType.MACHINE_PC,
    WorkloadStatType.MACHINE_PS,
    WorkloadStatType.MACHINE_VM,
    WorkloadStatType.MACHINE_FS,
    WorkloadStatType.M365,
    WorkloadStatType.GWS,
]

# ── synology-apm-cli infra info ────────────────────────────────────────────────────────

def _site_url(site: SiteInfo) -> str:
    return fmt_management_url(site.external_address, site.port)


_SITE_FIELDS: tuple[Field[SiteInfo], ...] = (
    Field("UUID", lambda s: s.site_uuid),
    Field("Management Center", _site_url),
    Field("Recovery Portal", lambda s: f"{url}/portal" if (url := _site_url(s)) else None),
)
_MANAGEMENT_SERVER_FIELDS: tuple[Field[BackupServer], ...] = (
    Field("Name", lambda s: s.name),
    Field("Model", lambda s: s.model),
    Field("IP", lambda s: s.hostname),
    Field("System Version", lambda s: "Updating..." if s.is_updating else s.system_version),
    Field("Serial", lambda s: s.serial),
    Field("Status", markup=lambda s: fmt_server_status(s.status)),
)
_DATA_REDUCTION_FIELDS: tuple[Field[SiteStorageStats], ...] = (
    Field("Total Logical Backup Data", lambda s: fmt_bytes(s.logical_backup_data_bytes)),
    Field("Total Physical Backup Data", lambda s: fmt_bytes(s.physical_backup_data_bytes)),
    Field("Data Reduced", markup=lambda s: (
        f"{fmt_bytes(s.backup_data_reduction_bytes)} ([green]{s.backup_data_reduction_ratio:.1f}%[/green])"
    )),
)


def _print_management_server(title: Markup, server: BackupServer | None, missing: Markup) -> None:
    console.print(f"[bold]{title}[/bold]")
    console.print("─" * 38)
    if server is None:
        console.print(f"[dim]{missing}[/dim]")
    else:
        print_fields(console, server, _MANAGEMENT_SERVER_FIELDS, width=17)
    console.print()


@app.command("info")
@run_async
async def infra_info(
    ctx: typer.Context,
    output: OutputFormat = OUTPUT_OPTION,
) -> None:
    """Show APM site information, Management Server details, and site storage statistics."""
    async with apm_session(ctx) as apm:
        site = await apm.get_site_info()

    if dispatch_output(site, output, SiteInfo.to_dict):
        return

    console.print("[bold]Site Information[/bold]")
    console.print("─" * 38)
    print_fields(console, site, _SITE_FIELDS, width=20)
    console.print()

    _print_management_server("Primary Management Server", site.primary_management_server, "Not available")
    _print_management_server("Secondary Management Server", site.secondary_management_server, "Not configured")

    console.print("[bold]Data Reduction Summary[/bold]")
    console.print("─" * 38)
    print_fields(console, site.site_storage, _DATA_REDUCTION_FIELDS, width=29)
    console.print()

    usage = site.workload_usage
    by_type = {s.workload_type: s for s in usage.by_type}

    console.print("[bold]Workload Usage Summary[/bold]")
    console.print("─" * 38)
    console.print(f"{'Type':<6}  {'Workloads':>9}  {'Data Size':>14}")
    console.print("─" * 38)
    for wtype in _WORKLOAD_STAT_ORDER:
        stat = by_type.get(wtype)
        if stat is None:
            continue
        label = _WORKLOAD_STAT_LABEL[wtype]
        size = fmt_bytes(stat.protected_data_bytes) if stat.protected_data_bytes > 0 else "-"
        console.print(f"{label:<6}  {stat.total_count:>9}  {size:>14}")
    console.print("─" * 38)
    total_size = usage.total_protected_data_bytes
    total_size_str = fmt_bytes(total_size) if total_size > 0 else "-"
    console.print(f"{'Total':<6}  {usage.total_count:>9}  {total_size_str:>14}")


# ── synology-apm-cli infra server list ─────────────────────────────────────────────────

@_server_app.command("list")
@run_async
async def server_list(
    ctx: typer.Context,
    search: str | None = SEARCH_OPTION,
    status: list[str] | None = typer.Option(
        None, "--status",
        help="Filter by status, repeatable: healthy / warning / critical / disconnected / syncing",
    ),
    type_filter: list[str] | None = typer.Option(
        None, "--type", help="Filter by server type, repeatable: dp / nas",
    ),
    limit: int = LIMIT_OPTION,
    offset: int = OFFSET_OPTION,
    page_all: bool = PAGE_ALL_OPTION,
    output: ListOutputFormat = LIST_OUTPUT_OPTION,
    verbose: bool = typer.Option(
        False, "--verbose", "-v", help="Verbose mode (show Description, Server ID, Namespace)"
    ),
) -> None:
    """List all backup servers in the cluster."""
    status_enums = parse_enum_list(status, SERVER_STATUS_ARGS, "status")
    type_enums = parse_enum_list(type_filter, BACKUP_SERVER_TYPE_ARGS, "type")
    async with apm_session(ctx, spinner="Fetching backup servers...") as apm:
        result = await dispatch_paginated_list(
            lambda off, lim: apm.backup_servers.list(
                keyword=search,
                status_filter=status_enums,
                type_filter=type_enums,
                limit=lim,
                offset=off,
            ),
            limit=limit, offset=offset, page_all=page_all, output=output,
            to_dict=BackupServer.to_dict, to_csv_row=server_to_csv_row,
        )

    if result is None:
        return

    servers, total = result

    console.print(build_table(BACKUP_SERVER_COLUMNS, servers, verbose=verbose))
    print_list_footer(console, len(servers), total, offset)


# ── synology-apm-cli infra server get ──────────────────────────────────────────────────

@_server_app.command("get")
@run_async
async def server_get(
    ctx: typer.Context,
    name: str | None = SERVER_NAME_ARGUMENT,
    server_id: str | None = SERVER_ID_OPTION,
    output: OutputFormat = OUTPUT_OPTION,
) -> None:
    """Show details for a backup server.

    \b
    Search mode (server name or hostname):
      synology-apm-cli infra server get "apm-server-01"

    \b
    Direct mode:
      synology-apm-cli infra server get --id <server-id>
    """
    validate_name_or_id_args(ctx, name, server_id, exclusive_msg="<name> cannot be used with --id")
    async with apm_session(ctx) as apm:
        server = await resolve_by_name_or_id(
            name, server_id, apm.backup_servers.get, apm.backup_servers.get_by_name,
        )

    if dispatch_output(server, output, BackupServer.to_dict):
        return

    status = fmt_server_status(server.status)
    total = fmt_bytes(server.storage_total_bytes)
    used = fmt_bytes(server.storage_used_bytes)
    pct = server.storage_usage_pct if server.storage_total_bytes is not None else None
    used_str = f"{used} ({fmt_usage_pct(pct, fixed_width=False)})" if pct is not None else used

    logical_str     = fmt_bytes(server.logical_backup_data_bytes)
    physical_str    = fmt_bytes(server.physical_backup_data_bytes)
    reduction_bytes = server.backup_data_reduction_bytes
    reduced_str     = fmt_bytes(reduction_bytes)

    console.print(f"Backup Server: [bold]{esc(server.name)}[/bold]")
    console.print("─" * 38)
    console.print(f"ID:             {esc(server.backup_server_id)}")
    console.print(f"Namespace:      {esc(server.namespace)}")
    console.print(f"Model:          {cell(server.model)}")
    console.print(f"IP:             {cell(server.hostname)}")
    console.print(f"Serial:         {cell(server.serial)}")
    version_str = "Updating..." if server.is_updating else cell(server.system_version)
    console.print(f"System Version: {version_str}")
    console.print(f"Description:    {cell(server.description)}")
    console.print(f"Status:         {status}")
    ts = server.tiering_status
    if ts and ts.status != VersionCopyStatus.NOT_ENABLED:
        console.print()
        console.print(f"Tiering Status: {fmt_copy_status(ts)}", markup=True)
        if ts.status in _COPY_PROGRESS_STATUSES and ts.pending_version_count > 0:
            remaining = f", {fmt_bytes(ts.remaining_bytes)} remaining" if ts.remaining_bytes else ""
            console.print(f"                {fmt_count(ts.pending_version_count, 'version')} pending{remaining}")
        reason_str = fmt_copy_reason(ts.reason)
        if reason_str:
            console.print(f"                {reason_str}")
    console.print()
    console.print("Storage Usage:")
    console.print(f"  Total:  {total}")
    console.print(f"  Used:   {used_str}")
    console.print()
    console.print("Data Reduction Summary:")
    console.print(f"  Logical Backup Data:   {logical_str}")
    console.print(f"  Physical Backup Data:  {physical_str}")
    if reduction_bytes is not None:
        reduction_ratio = server.backup_data_reduction_ratio
        console.print(f"  Data Reduced:          {reduced_str} ([green]{reduction_ratio:.1f}%[/green])")
    else:
        console.print(f"  Data Reduced:          {reduced_str}")
    console.print()
    console.print("Tiering Plan:")
    if server.tiering_plan_name:
        console.print(f"  Plan:         {esc(server.tiering_plan_name)}")
        dest = server.tiering_plan_destination
        if dest:
            console.print(f"  Destination:  {esc(dest.name)}")
            console.print(f"  Endpoint:     {cell(dest.endpoint)}")
            if dest.vault:
                console.print(f"  Vault:        {esc(dest.vault)}")
    else:
        console.print("  [dim]Not configured[/dim]")


@_server_app.command("change-plan")
@run_async
async def server_change_plan(
    ctx: typer.Context,
    name: str | None = SERVER_NAME_ARGUMENT,
    server_id: str | None = SERVER_ID_OPTION,
    plan: str | None = typer.Option(None, "--plan", help="Tiering plan name or ID to apply"),
    remove: bool = typer.Option(False, "--remove", help="Remove the current tiering plan"),
    yes: bool = YES_OPTION,
    quiet: bool = QUIET_OPTION,
) -> None:
    """Apply or remove a Tiering Plan on a backup server.

    \b
    Apply a tiering plan (search mode):
      synology-apm-cli infra server change-plan "apm-server-01" --plan "30-Day Tiering"

    \b
    Apply a tiering plan (direct mode):
      synology-apm-cli infra server change-plan --id <server-id> --plan <plan-id>

    \b
    Remove the current tiering plan:
      synology-apm-cli infra server change-plan "apm-server-01" --remove
    """
    validate_name_or_id_args(ctx, name, server_id, exclusive_msg="<name> cannot be used with --id")
    if plan and remove:
        err_console.print("[red]✗[/red] --plan and --remove are mutually exclusive")
        raise typer.Exit(code=EXIT_USAGE)
    if not plan and not remove:
        ctx.fail("Specify --plan or --remove.")
    async with apm_session(ctx, abortable=True) as apm:
        server = await resolve_by_name_or_id(
            name, server_id, apm.backup_servers.get, apm.backup_servers.get_by_name,
        )
        resolved_plan = await _resolve_tiering_plan(apm, plan) if plan else None

        current = server.tiering_plan_name or "None"
        new_plan_name = resolved_plan.name if resolved_plan else "None"
        err_console.print("Changing tiering plan:")
        err_console.print(f"  Server:   {esc(server.name)} (ID: {esc(server.backup_server_id)})")
        err_console.print(f"\n[yellow]⚠[/yellow] Current plan: {esc(current)} -> {esc(new_plan_name)}")

        if resolved_plan is None:
            err_console.print(
                "\n[yellow]⚠[/yellow] Removing the tiering plan from a server will stop any new data "
                "from being tiered, but ongoing operations will continue. To ensure full protection, "
                "the lock duration for immutable workloads on backup servers will also be adjusted accordingly."
            )

        if not yes:
            _prompt.confirm_action(app_context(ctx), "\nConfirm change plan?")

        await apm.backup_servers.change_tiering_plan(server, resolved_plan)

    if not quiet:
        console.print(f"[green]✓[/green] Tiering plan updated: {esc(server.name)}")


# ── synology-apm-cli infra storage list ────────────────────────────────────────────────

@_remote_storage_app.command("list")
@run_async
async def remote_storage_list(
    ctx: typer.Context,
    output: ListOutputFormat = LIST_OUTPUT_OPTION,
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Verbose mode (show Remote Storage ID)"),
) -> None:
    """List all remote storage devices."""
    async with apm_session(ctx, spinner="Fetching remote storages...") as apm:
        remote_storages, total = await apm.remote_storages.list()

    if dispatch_list_output(remote_storages, output, RemoteStorage.to_dict):
        return

    console.print(build_table(REMOTE_STORAGE_COLUMNS, remote_storages, verbose=verbose))
    print_list_footer(console, len(remote_storages), total)


# ── synology-apm-cli infra storage get ─────────────────────────────────────────────────

_REMOTE_STORAGE_FIELDS: tuple[Field[RemoteStorage], ...] = (
    Field("ID", markup=lambda s: esc(s.storage_id)),
    Field("Type", lambda s: fmt_remote_storage_type(s.storage_type, s.device_model)),
    Field("Endpoint", lambda s: s.endpoint),
    Field("Client-Side Encryption", markup=lambda s: fmt_encryption_enabled(s.encryption_enabled)),
    Field("Status", markup=lambda s: fmt_remote_storage_status(s.status)),
)
_REMOTE_STORAGE_USAGE_FIELDS: tuple[Field[RemoteStorage], ...] = (
    Field("Used", lambda s: fmt_bytes(s.used_bytes)),
    Field("Remaining", lambda s: fmt_bytes(s.remaining_bytes)),
)


@_remote_storage_app.command("get")
@run_async
async def remote_storage_get(
    ctx: typer.Context,
    name: str | None = typer.Argument(None, help="Remote Storage display name or endpoint (search mode)"),
    storage_id: str | None = typer.Option(
        None, "--id", help="Remote Storage UUID (direct mode; from synology-apm-cli infra storage list --verbose)"
    ),
    output: OutputFormat = OUTPUT_OPTION,
) -> None:
    """Show details for a remote storage device.

    \b
    Search mode (name or endpoint):
      synology-apm-cli infra storage get "DSM-Storage"

    \b
    Direct mode:
      synology-apm-cli infra storage get --id <storage-id>
    """
    validate_name_or_id_args(ctx, name, storage_id, exclusive_msg="<name> cannot be used with --id")
    async with apm_session(ctx) as apm:
        remote_storage = await resolve_by_name_or_id(
            name, storage_id, apm.remote_storages.get, apm.remote_storages.get_by_name,
        )

    if dispatch_output(remote_storage, output, RemoteStorage.to_dict):
        return

    console.print(f"Remote Storage: [bold]{esc(remote_storage.name)}[/bold]")
    console.print("─" * 38)
    print_fields(console, remote_storage, _REMOTE_STORAGE_FIELDS, width=26)
    console.print()
    console.print("Storage Usage:")
    print_fields(console, remote_storage, _REMOTE_STORAGE_USAGE_FIELDS, width=11, indent=2)


# ── synology-apm-cli infra hypervisor list ─────────────────────────────────────────────

@_hypervisor_app.command("list")
@run_async
async def hypervisor_list(
    ctx: typer.Context,
    output: ListOutputFormat = LIST_OUTPUT_OPTION,
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Verbose mode (show Hypervisor ID)"),
) -> None:
    """List all registered hypervisor inventory servers."""
    async with apm_session(ctx, spinner="Fetching hypervisors...") as apm:
        hypervisors, total = await apm.hypervisors.list()

    if dispatch_list_output(hypervisors, output, Hypervisor.to_dict, hypervisor_to_csv_row):
        return

    console.print(build_table(HYPERVISOR_COLUMNS, hypervisors, verbose=verbose))
    print_list_footer(console, len(hypervisors), total)


# ── synology-apm-cli infra hypervisor get ──────────────────────────────────────────────

_HYPERVISOR_FIELDS: tuple[Field[Hypervisor], ...] = (
    Field("ID", markup=lambda h: esc(h.hypervisor_id)),
    Field("Type", markup=lambda h: fmt_hypervisor_type(h.host_type)),
    Field("Address", lambda h: h.address),
    Field("Port", lambda h: str(h.port) if h.port else None),
    Field("Account", lambda h: h.account),
    Field("Version", lambda h: h.version),
    Field("Description", lambda h: h.description),
)


@_hypervisor_app.command("get")
@run_async
async def hypervisor_get(
    ctx: typer.Context,
    name: str | None = typer.Argument(None, help="Hypervisor hostname or address (search mode)"),
    hypervisor_id: str | None = typer.Option(
        None, "--id", help="Hypervisor UUID (direct mode; from synology-apm-cli infra hypervisor list --verbose)"
    ),
    output: OutputFormat = OUTPUT_OPTION,
) -> None:
    """Show details for a hypervisor inventory server.

    \b
    Search mode (hostname or address):
      synology-apm-cli infra hypervisor get "esxi1.example.com"

    \b
    Direct mode:
      synology-apm-cli infra hypervisor get --id <hypervisor-id>
    """
    validate_name_or_id_args(ctx, name, hypervisor_id, exclusive_msg="<name> cannot be used with --id")
    async with apm_session(ctx) as apm:
        hypervisor = await resolve_by_name_or_id(
            name, hypervisor_id, apm.hypervisors.get, apm.hypervisors.get_by_name,
        )

    if dispatch_output(hypervisor, output, Hypervisor.to_dict):
        return

    console.print(f"Hypervisor: [bold]{esc(hypervisor.hostname)}[/bold]")
    console.print("─" * 38)
    print_fields(console, hypervisor, _HYPERVISOR_FIELDS, width=13)
