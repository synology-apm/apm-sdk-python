"""synology-apm-cli machine — device Workload management commands.

The commands on one workload come from ``_workload.py``; ``machine sandbox`` is in ``machine_sandbox.py``.
"""
from __future__ import annotations

import typer

from synology_apm.cli._async import run_async
from synology_apm.cli._columns import MACHINE_WORKLOAD_COLUMNS, workload_to_csv_row
from synology_apm.cli._console import esc
from synology_apm.cli._display import (
    fmt_hypervisor_type,
    fmt_machine_workload_type,
    fmt_verify_status,
    print_list_footer,
    print_workload_detail,
)
from synology_apm.cli._helpers import apm_session
from synology_apm.cli._options import (
    LIMIT_OPTION,
    LIST_OUTPUT_OPTION,
    NAMESPACE_FILTER_OPTION,
    NAMESPACE_OPTION,
    OFFSET_OPTION,
    OUTPUT_OPTION,
    OWNER_WORKLOAD_ID_OPTION,
    PAGE_ALL_OPTION,
    PLAN_FILTER_OPTION,
    RETIRED_FILTER_OPTION,
    RETIRED_OPTION,
    SEARCH_OPTION,
    SINCE_OPTION,
    UNTIL_OPTION,
    VERBOSE_OPTION,
    VERSION_LIMIT_OPTION,
    VERSION_STATUS_OPTION,
    WORKLOAD_ID_WITH_NAMESPACE_OPTION,
    WORKLOAD_NAME_ARGUMENT,
    WORKLOAD_STATUS_FILTER_OPTION,
)
from synology_apm.cli._render import Field, build_table, field_rows, without
from synology_apm.cli._serializers import workload_to_dict
from synology_apm.cli._validate import (
    MACHINE_TYPE_ARGS,
    VERIFY_STATUS_ARGS,
    WORKLOAD_STATUS_ARGS,
    _resolve_plans,
    parse_enum_list,
)
from synology_apm.cli.commands._workload import (
    WorkloadKind,
    add_action_commands,
    add_version_commands,
    run_get,
    run_version_list,
)
from synology_apm.cli.commands.machine_sandbox import sandbox_app
from synology_apm.cli.output import (
    ListOutputFormat,
    OutputFormat,
    console,
    dispatch_paginated_list,
)
from synology_apm.sdk import (
    MachineWorkload,
    MachineWorkloadType,
    VerifyStatus,
    WorkloadStatus,
)

app = typer.Typer()
version_app = typer.Typer(help="Manage backup versions.", no_args_is_help=True)
app.add_typer(version_app, name="version")
app.add_typer(sandbox_app, name="sandbox")


# ── Formatting helpers ────────────────────────────────────────────────────

# Row visibility is driven by field presence, not wl.workload_type directly — the SDK
# only populates inventory_name/device_uuid for VM and agent_version/ip_address for PC/PS,
# so asking for the fields yields the same per-type behavior without duplicating that
# type-to-field mapping here.
_INFO_FIELDS: tuple[Field[MachineWorkload], ...] = (
    Field(
        "Host",
        markup=lambda wl: (
            f"{fmt_hypervisor_type(wl.inventory_type)} / " if wl.inventory_type else ""
        ) + esc(wl.inventory_name or ""),
        shown=lambda wl: bool(wl.inventory_name),
    ),
    Field("Device UUID", lambda wl: wl.device_uuid, shown=lambda wl: bool(wl.device_uuid)),
    Field("Agent", lambda wl: wl.agent_version, shown=lambda wl: bool(wl.agent_version)),
    Field("IP", lambda wl: wl.ip_address, shown=lambda wl: bool(wl.ip_address)),
)
_STATUS_FIELDS: tuple[Field[MachineWorkload], ...] = (
    Field(
        "Verification", markup=lambda wl: fmt_verify_status(wl.verify_status),
        shown=lambda wl: wl.verify_status is not None,
    ),
)


def _print_workload_detail(wl: MachineWorkload) -> None:
    print_workload_detail(
        console, wl,
        type_label=f"Machine / {fmt_machine_workload_type(wl)}",
        info_rows=field_rows(_INFO_FIELDS, wl),
        status_rows=field_rows(_STATUS_FIELDS, wl),
    )


# ── What distinguishes machine from the SaaS categories ───────────────────

_HELP = {
    "backup": """Trigger an on-demand backup for a Machine Workload.

        \b
        Search mode (name lookup):
          synology-apm-cli machine backup "CORP-PC-001"

        \b
        Direct mode:
          synology-apm-cli machine backup --id <id> --namespace <ns>
        """,
    "cancel": """Cancel the running backup for a Machine Workload.

        \b
        Search mode (name lookup):
          synology-apm-cli machine cancel "CORP-PC-001"

        \b
        Direct mode:
          synology-apm-cli machine cancel --id <id> --namespace <ns>
        """,
    "retire": """Retire a Machine Workload (irreversible; requires confirmation).

        \b
        Search mode (name lookup):
          synology-apm-cli machine retire "CORP-PC-001" --plan "Compliance Retention"

        \b
        Direct mode:
          synology-apm-cli machine retire --id <id> --namespace <ns> --plan <plan-id>
        """,
    "change-plan": """Change the Protection Plan or Retirement Plan assigned to a Machine Workload.

        The plan type --plan is resolved against is auto-detected from the workload's current
        state: a Protection Plan for an active workload, a Retirement Plan for an already-retired one.

        \b
        Search mode (name lookup):
          synology-apm-cli machine change-plan "CORP-PC-001" --plan "Daily Backup"
          synology-apm-cli machine change-plan "CORP-PC-001" --retired --plan "Compliance Retention"

        \b
        Direct mode:
          synology-apm-cli machine change-plan --id <id> --namespace <ns> --plan <plan-id>
        """,
    "version get": """Show activity details and logs for a backup version (omit --id to get the latest).

        \b
        Search mode (by workload name; searches protected workloads by default):
          synology-apm-cli machine version get "CORP-PC-001"               (latest version)
          synology-apm-cli machine version get "CORP-PC-001" --id <ver-id>
          synology-apm-cli machine version get "CORP-PC-001" --id <ver-id> --retired

        \b
        Direct mode (Workload ID + Namespace):
          synology-apm-cli machine version get --workload-id <wl-id> --namespace <ns>
          synology-apm-cli machine version get --workload-id <wl-id> --namespace <ns> --id <ver-id>
        """,
    "version lock": """Lock a backup version to prevent deletion by retention rules.

        \b
        Search mode:
          synology-apm-cli machine version lock "CORP-PC-001" --id <ver-id>

        \b
        Direct mode:
          synology-apm-cli machine version lock --workload-id <wl-id> --namespace <ns> --id <ver-id>
        """,
    "version unlock": """Unlock a backup version, allowing retention rules to delete it.

        \b
        Search mode:
          synology-apm-cli machine version unlock "CORP-PC-001" --id <ver-id>

        \b
        Direct mode:
          synology-apm-cli machine version unlock --workload-id <wl-id> --namespace <ns> --id <ver-id>
        """,
}

_KIND = WorkloadKind(
    help=_HELP,
    name_argument=WORKLOAD_NAME_ARGUMENT,
    scope=None,
    workloads=lambda apm: apm.machine.workloads,
    resolve=lambda apm, ref, scope, is_retired: ref.resolve_machine(apm, is_retired),
    to_dict=workload_to_dict,
    print_detail=_print_workload_detail,
    type_label=fmt_machine_workload_type,
    has_verify=lambda wl: wl.workload_type in (MachineWorkloadType.PS, MachineWorkloadType.VM),
    resource_type="Workload",
)


# ── synology-apm-cli machine list ─────────────────────────────────────────

@app.command("list")
@run_async
async def machine_list(
    ctx: typer.Context,
    type_filter: list[str] | None = typer.Option(
        None, "--type", metavar="[pc|ps|vm|fs]", help="Workload type filter, repeatable (default: all types)"
    ),
    retired: bool = RETIRED_FILTER_OPTION,
    search: str | None = SEARCH_OPTION,
    namespace: list[str] | None = NAMESPACE_FILTER_OPTION,
    hypervisor: str | None = typer.Option(
        None, "--hypervisor",
        help="Filter VM workloads by Hypervisor ID (get ID from synology-apm-cli infra hypervisor list --verbose)",
    ),
    plan: list[str] | None = PLAN_FILTER_OPTION,
    status: list[str] | None = WORKLOAD_STATUS_FILTER_OPTION,
    verify_status: list[str] | None = typer.Option(
        None, "--verify-status",
        help=(
            "Backup verification status filter, repeatable: verifying / success / failed / "
            "canceled / not_supported / not_enabled / partial / waiting (PS/VM only)"
        ),
    ),
    limit: int = LIMIT_OPTION,
    offset: int = OFFSET_OPTION,
    page_all: bool = PAGE_ALL_OPTION,
    output: ListOutputFormat = LIST_OUTPUT_OPTION,
    verbose: bool = VERBOSE_OPTION,
) -> None:
    """List Machine Workloads.

    \b
    Examples:
      synology-apm-cli machine list                          # list all protected workloads
      synology-apm-cli machine list --type vm                # list protected VMs only
      synology-apm-cli machine list --type vm --type fs      # list VMs and File Servers
      synology-apm-cli machine list --type ps --retired
      synology-apm-cli machine list --search corp-pc
      synology-apm-cli machine list --namespace <ns>
      synology-apm-cli machine list --namespace <ns1> --namespace <ns2>
      synology-apm-cli machine list --plan "Daily Backup"
      synology-apm-cli machine list --status failed --status partial
      synology-apm-cli machine list --verify-status not_enabled
    """
    workload_types = parse_enum_list(type_filter, MACHINE_TYPE_ARGS, "type")
    status_enums = parse_enum_list(status, WORKLOAD_STATUS_ARGS, "status")
    verify_status_enums = parse_enum_list(verify_status, VERIFY_STATUS_ARGS, "verify-status")
    await _do_list(
        ctx=ctx,
        workload_types=workload_types,
        retired=retired, search=search, namespace=namespace, hypervisor_id=hypervisor, plan=plan,
        status=status_enums, verify_status=verify_status_enums,
        limit=limit, offset=offset, page_all=page_all, output=output, verbose=verbose,
    )


async def _do_list(
    ctx: typer.Context,
    workload_types: list[MachineWorkloadType] | None,
    retired: bool,
    search: str | None,
    namespace: list[str] | None,
    hypervisor_id: str | None,
    plan: list[str] | None,
    status: list[WorkloadStatus] | None,
    verify_status: list[VerifyStatus] | None,
    limit: int,
    offset: int,
    page_all: bool,
    output: ListOutputFormat,
    verbose: bool,
) -> None:
    async with apm_session(ctx, spinner="Fetching workloads...") as apm:
        resolved_plans = await _resolve_plans(apm, plan, is_retired=retired)
        result = await dispatch_paginated_list(
            lambda off, lim: apm.machine.workloads.list(
                workload_types=workload_types,
                is_retired=retired,
                keyword=search,
                namespace=namespace,
                hypervisor_id=hypervisor_id,
                plan=resolved_plans,
                status=status,
                verify_status=verify_status,
                limit=lim,
                offset=off,
            ),
            limit=limit, offset=offset, page_all=page_all, output=output,
            to_dict=workload_to_dict, to_csv_row=workload_to_csv_row,
        )

    if result is None:
        return
    workloads, total = result
    columns = without(MACHINE_WORKLOAD_COLUMNS, "Status") if retired else MACHINE_WORKLOAD_COLUMNS
    console.print(build_table(columns, workloads, verbose=verbose))
    print_list_footer(console, len(workloads), total, offset)


# ── synology-apm-cli machine get / backup / cancel / retire / change-plan ─

@app.command("get")
@run_async
async def machine_get(
    ctx: typer.Context,
    name: str | None = WORKLOAD_NAME_ARGUMENT,
    workload_id: str | None = WORKLOAD_ID_WITH_NAMESPACE_OPTION,
    namespace: str | None = NAMESPACE_OPTION,
    retired: bool = RETIRED_OPTION,
    output: OutputFormat = OUTPUT_OPTION,
    # Has no effect: kept so that command lines that give it still work.
    verbose: bool = typer.Option(False, "--verbose", "-v", hidden=True, help="Verbose mode"),
) -> None:
    """Show details for a Machine Workload.

    \b
    Search mode (name lookup; searches protected workloads by default):
      synology-apm-cli machine get "CORP-PC-001"
      synology-apm-cli machine get "CORP-PC-001" --retired

    \b
    Direct mode:
      synology-apm-cli machine get --id <id> --namespace <ns>
    """
    await run_get(
        ctx, _KIND, name=name, workload_id=workload_id, namespace=namespace, retired=retired, output=output,
    )


add_action_commands(app, _KIND)


# ── synology-apm-cli machine version list / get / lock / unlock ───────────

@version_app.command("list")
@run_async
async def machine_version_list(
    ctx: typer.Context,
    name: str | None = WORKLOAD_NAME_ARGUMENT,
    workload_id: str | None = OWNER_WORKLOAD_ID_OPTION,
    namespace: str | None = NAMESPACE_OPTION,
    limit: int = VERSION_LIMIT_OPTION,
    offset: int = OFFSET_OPTION,
    page_all: bool = PAGE_ALL_OPTION,
    since: str | None = SINCE_OPTION,
    until: str | None = UNTIL_OPTION,
    status: list[str] | None = VERSION_STATUS_OPTION,
    retired: bool = RETIRED_OPTION,
    output: ListOutputFormat = LIST_OUTPUT_OPTION,
    verbose: bool = VERBOSE_OPTION,
) -> None:
    """List backup version history for a Machine Workload.

    \b
    Search mode (name lookup; searches protected workloads by default):
      synology-apm-cli machine version list "CORP-PC-001"
      synology-apm-cli machine version list "CORP-PC-001" --retired

    \b
    Direct mode:
      synology-apm-cli machine version list --workload-id <id> --namespace <ns>
    """
    await run_version_list(
        ctx, _KIND, name=name, workload_id=workload_id, namespace=namespace, retired=retired,
        limit=limit, offset=offset, page_all=page_all, since=since, until=until,
        status=status, output=output, verbose=verbose,
    )


add_version_commands(version_app, _KIND)
