"""synology-apm-cli plan — Protection, Retirement and Tiering Plan commands."""
from __future__ import annotations

from datetime import timedelta

import typer
from rich.padding import Padding

from synology_apm.cli._async import run_async
from synology_apm.cli._columns import (
    PROTECTION_PLAN_COLUMNS,
    RETIREMENT_PLAN_COLUMNS,
    TIERING_PLAN_COLUMNS,
    protection_plan_to_csv_row,
    retirement_plan_to_csv_row,
    retirement_retention,
    tiering_plan_to_csv_row,
)
from synology_apm.cli._console import Markup, esc
from synology_apm.cli._display import (
    _COPY_PROGRESS_STATUSES,
    fmt_bytes,
    fmt_category,
    fmt_copy_reason,
    fmt_copy_status,
    fmt_count,
    fmt_location_info,
    fmt_schedule_str,
    print_backup_window,
    print_list_footer,
    print_retention_detail,
)
from synology_apm.cli._helpers import apm_session
from synology_apm.cli._labels import _OS_TYPE_DISPLAY, _SCOPE_DISPLAY, _WORKLOAD_TYPE_DISPLAY
from synology_apm.cli._options import (
    LIMIT_OPTION,
    LIST_OUTPUT_OPTION,
    OFFSET_OPTION,
    OUTPUT_OPTION,
    PAGE_ALL_OPTION,
    PLAN_ID_OPTION,
    PLAN_NAME_ARGUMENT,
    SEARCH_OPTION,
    VERBOSE_OPTION,
    VERBOSE_PLAN_ID_OPTION,
)
from synology_apm.cli._render import Column, Field, build_table, print_fields, without
from synology_apm.cli._serializers import protection_plan_to_dict
from synology_apm.cli._validate import (
    WORKLOAD_CATEGORY_ARGS,
    parse_enum_scalar,
    resolve_by_name_or_id,
    validate_name_or_id_args,
)
from synology_apm.cli.output import (
    ListOutputFormat,
    OutputFormat,
    cell,
    console,
    dispatch_output,
    dispatch_paginated_list,
)
from synology_apm.sdk import (
    EventTriggerConfig,
    MachineTaskConfig,
    MachineTaskScope,
    ProtectionPlanPolicy,
    RetirementPlan,
    TieringPlan,
    VersionCopyStatus,
)

app = typer.Typer()
_protection_app = typer.Typer(help="Manage Protection Plans.", no_args_is_help=True)
_retirement_app = typer.Typer(help="Manage Retirement Plans.", no_args_is_help=True)
_tiering_app = typer.Typer(help="Manage Tiering Plans.", no_args_is_help=True)
app.add_typer(_protection_app, name="protection")
app.add_typer(_retirement_app, name="retirement")
app.add_typer(_tiering_app, name="tiering")

# ═══════════════════════════════════════════════════════════════════════════
# synology-apm-cli plan protection
# ═══════════════════════════════════════════════════════════════════════════

@_protection_app.command("list")
@run_async
async def protection_list(
    ctx: typer.Context,
    category: str | None = typer.Option(
        None, "--category", "-c", help="Workload category filter: machine / m365 / gws (omit for all)"
    ),
    search: str | None = SEARCH_OPTION,
    limit: int = LIMIT_OPTION,
    offset: int = OFFSET_OPTION,
    page_all: bool = PAGE_ALL_OPTION,
    verbose: bool = VERBOSE_OPTION,
    output: ListOutputFormat = LIST_OUTPUT_OPTION,
) -> None:
    """List Protection Plans, optionally filtered by workload category.

    \b
    Examples:
      synology-apm-cli plan protection list                   # list all (machine + m365 + gws)
      synology-apm-cli plan protection list --category machine  # Machine Plans only
      synology-apm-cli plan protection list --category m365     # M365 Plans only
      synology-apm-cli plan protection list --category gws      # GWS Plans only
      synology-apm-cli plan protection list -v                # show Description and Plan ID columns
    """
    category_enum = parse_enum_scalar(category, WORKLOAD_CATEGORY_ARGS, "category")

    async with apm_session(ctx, spinner="Fetching protection plans...") as apm:
        result = await dispatch_paginated_list(
            lambda off, lim: apm.plans.list(
                category=category_enum,
                keyword=search,
                limit=lim,
                offset=off,
            ),
            limit=limit, offset=offset, page_all=page_all, output=output,
            to_dict=protection_plan_to_dict, to_csv_row=protection_plan_to_csv_row,
        )

    if result is None:
        return

    plans, total = result
    columns = PROTECTION_PLAN_COLUMNS if category is None else without(PROTECTION_PLAN_COLUMNS, "Type")
    console.print(build_table(columns, plans, verbose=verbose))
    print_list_footer(console, len(plans), total, offset)


@_protection_app.command("get")
@run_async
async def protection_get(
    ctx: typer.Context,
    name: str | None = PLAN_NAME_ARGUMENT,
    plan_id: str | None = PLAN_ID_OPTION,
    output: OutputFormat = OUTPUT_OPTION,
) -> None:
    """Show details for a Protection Plan.

    Searches across Machine, M365, and GWS categories; there is no --category filter.

    \b
    Examples:
      synology-apm-cli plan protection get "Daily Backup"                           # name search
      synology-apm-cli plan protection get --id 123e4567-e89b-12d3-a456-426614174001  # exact lookup
    """
    validate_name_or_id_args(ctx, name, plan_id)
    async with apm_session(ctx) as apm:
        plan = await resolve_by_name_or_id(name, plan_id, apm.plans.get, apm.plans.get_by_name)

    if dispatch_output(plan, output, protection_plan_to_dict):
        return

    console.print(f"Protection Plan: [bold]{esc(plan.name)}[/bold]")
    console.print("─" * 38)
    console.print(f"ID:           {esc(plan.plan_id)}")
    console.print(f"Category:     {fmt_category(plan.category)}")
    console.print(f"Description:  {cell(plan.description)}")
    console.print(f"Immutable:    {'Yes' if plan.is_immutable else 'No'}")
    console.print()
    console.print(f"Successful:   {fmt_count(plan.successful_workload_count, 'workload')}")
    console.print(f"Unsuccessful: {fmt_count(plan.unsuccessful_workload_count, 'workload')}")
    if plan.backup_copy_status and plan.backup_copy_status.status != VersionCopyStatus.NOT_ENABLED:
        bcs = plan.backup_copy_status
        console.print(f"Copy Status:  {fmt_copy_status(bcs)}", markup=True)
        if bcs.status in _COPY_PROGRESS_STATUSES and bcs.pending_version_count > 0:
            remaining = f", {fmt_bytes(bcs.remaining_bytes)} remaining" if bcs.remaining_bytes else ""
            console.print(f"              {fmt_count(bcs.pending_version_count, 'version')} pending{remaining}")
        elif bcs.status == VersionCopyStatus.SKIPPED:
            console.print(f"              {fmt_count(bcs.skipped_workload_count, 'workload')} skipped.")
        reason_str = fmt_copy_reason(bcs.reason)
        if reason_str:
            console.print(f"              {reason_str}")
    console.print()
    console.print("[bold]Backup Copy Policy[/bold]")
    if plan.backup_copy_policy:
        bcd = plan.backup_copy_policy
        console.print(f"  Destination: {esc(fmt_location_info(bcd.destination))}")
        print_retention_detail(console, "Retention:  ", bcd.retention)
        console.print(f"  Schedule:    {fmt_schedule_str(bcd.schedule)}")
    else:
        console.print("  No Backup Copy enabled.")
    console.print()
    console.print("[bold]Backup Policy[/bold]")
    # always populated for a plan fetched via the plans collection
    assert plan.policy is not None
    print_retention_detail(console, "Retention:       ", plan.policy.retention)
    console.print(f"  Default Schedule: {_fmt_schedule_detail(plan.policy)}")
    if plan.backup_window is not None:
        print_backup_window(console, plan.backup_window)

    if plan.tasks:
        console.print()
        console.print("[bold]Custom Scopes & Schedules[/bold]")
        console.print(Padding(build_table(_TASK_COLUMNS, plan.tasks), (0, 0, 0, 2)))


# ═══════════════════════════════════════════════════════════════════════════
# synology-apm-cli plan retirement
# ═══════════════════════════════════════════════════════════════════════════

@_retirement_app.command("list")
@run_async
async def retirement_list(
    ctx: typer.Context,
    search: str | None = SEARCH_OPTION,
    limit: int = LIMIT_OPTION,
    offset: int = OFFSET_OPTION,
    page_all: bool = PAGE_ALL_OPTION,
    verbose: bool = VERBOSE_PLAN_ID_OPTION,
    output: ListOutputFormat = LIST_OUTPUT_OPTION,
) -> None:
    """List all Retirement Plans."""
    async with apm_session(ctx, spinner="Fetching retirement plans...") as apm:
        result = await dispatch_paginated_list(
            lambda off, lim: apm.retirement_plans.list(keyword=search, limit=lim, offset=off),
            limit=limit, offset=offset, page_all=page_all, output=output,
            to_dict=RetirementPlan.to_dict, to_csv_row=retirement_plan_to_csv_row,
        )

    if result is None:
        return

    plans, total = result
    console.print(build_table(RETIREMENT_PLAN_COLUMNS, plans, verbose=verbose))
    print_list_footer(console, len(plans), total, offset)


_RETIREMENT_PLAN_FIELDS: tuple[Field[RetirementPlan], ...] = (
    Field("ID", markup=lambda p: esc(p.plan_id)),
    Field("Description", lambda p: p.description),
    Field("Version Retention (Days)", lambda p: str(d) if (d := retirement_retention(p).days) is not None else None),
    Field("Keep Latest Version", lambda p: "Yes" if retirement_retention(p).keep_latest_version else "No"),
    Field("Included Workloads", lambda p: str(p.workload_count)),
)


@_retirement_app.command("get")
@run_async
async def retirement_get(
    ctx: typer.Context,
    name: str | None = PLAN_NAME_ARGUMENT,
    plan_id: str | None = PLAN_ID_OPTION,
    output: OutputFormat = OUTPUT_OPTION,
) -> None:
    """Show details for a Retirement Plan.

    \b
    Examples:
      synology-apm-cli plan retirement get "Compliance Retention"                 # name search
      synology-apm-cli plan retirement get --id 123e4567-e89b-12d3-a456-426614174002  # exact lookup
    """
    validate_name_or_id_args(ctx, name, plan_id)
    async with apm_session(ctx) as apm:
        plan = await resolve_by_name_or_id(
            name, plan_id, apm.retirement_plans.get, apm.retirement_plans.get_by_name,
        )

    if dispatch_output(plan, output, RetirementPlan.to_dict):
        return

    console.print(f"Retirement Plan: [bold]{esc(plan.name)}[/bold]")
    console.print("─" * 38)
    print_fields(console, plan, _RETIREMENT_PLAN_FIELDS, width=26)


# ═══════════════════════════════════════════════════════════════════════════
# synology-apm-cli plan tiering
# ═══════════════════════════════════════════════════════════════════════════

@_tiering_app.command("list")
@run_async
async def tiering_list(
    ctx: typer.Context,
    search: str | None = SEARCH_OPTION,
    limit: int = LIMIT_OPTION,
    offset: int = OFFSET_OPTION,
    page_all: bool = PAGE_ALL_OPTION,
    verbose: bool = VERBOSE_PLAN_ID_OPTION,
    output: ListOutputFormat = LIST_OUTPUT_OPTION,
) -> None:
    """List all Tiering Plans."""
    async with apm_session(ctx, spinner="Fetching tiering plans...") as apm:
        result = await dispatch_paginated_list(
            lambda off, lim: apm.tiering_plans.list(keyword=search, limit=lim, offset=off),
            limit=limit, offset=offset, page_all=page_all, output=output,
            to_dict=TieringPlan.to_dict, to_csv_row=tiering_plan_to_csv_row,
        )

    if result is None:
        return

    plans, total = result
    console.print(build_table(TIERING_PLAN_COLUMNS, plans, verbose=verbose))
    print_list_footer(console, len(plans), total, offset)


@_tiering_app.command("get")
@run_async
async def tiering_get(
    ctx: typer.Context,
    name: str | None = PLAN_NAME_ARGUMENT,
    plan_id: str | None = PLAN_ID_OPTION,
    output: OutputFormat = OUTPUT_OPTION,
) -> None:
    """Show details for a Tiering Plan.

    \b
    Examples:
      synology-apm-cli plan tiering get "My Tiering Plan"                          # name search
      synology-apm-cli plan tiering get --id 123e4567-e89b-12d3-a456-426614174003  # exact lookup
    """
    validate_name_or_id_args(ctx, name, plan_id)
    async with apm_session(ctx) as apm:
        plan = await resolve_by_name_or_id(
            name, plan_id, apm.tiering_plans.get, apm.tiering_plans.get_by_name,
        )

    if dispatch_output(plan, output, TieringPlan.to_dict):
        return

    dest_str = fmt_location_info(plan.destination) if plan.destination else "-"
    console.print(f"Tiering Plan: [bold]{esc(plan.name)}[/bold]")
    console.print("─" * 38)
    console.print(f"ID:               {esc(plan.plan_id)}")
    console.print(f"Description:      {cell(plan.description)}")
    ts = plan.tiering_status
    if ts and ts.status != VersionCopyStatus.NOT_ENABLED:
        console.print()
        console.print(f"Tiering Status:   {fmt_copy_status(ts)}", markup=True)
        if ts.status in _COPY_PROGRESS_STATUSES and ts.pending_version_count > 0:
            remaining = f", {fmt_bytes(ts.remaining_bytes)} remaining" if ts.remaining_bytes else ""
            console.print(f"                  {fmt_count(ts.pending_version_count, 'version')} pending{remaining}")
        reason_str = fmt_copy_reason(ts.reason)
        if reason_str:
            console.print(f"                  {reason_str}")
        console.print()
    console.print(f"Tier After:       {fmt_count(plan.tiering_after_days, 'day')}")
    console.print(f"Destination:      {esc(dest_str)}")
    t = plan.daily_check_time
    console.print(f"Daily Check Time: {t.hour:02d}:{t.minute:02d}")
    console.print(f"Included Servers: {plan.server_count}")


# ── Task display helpers ──────────────────────────────────────────────────

def _fmt_min_interval(td: timedelta) -> Markup:
    total_secs = int(td.total_seconds())
    hours = total_secs // 3600
    minutes = (total_secs % 3600) // 60
    if hours and minutes:
        return f"{hours}h {minutes} min."
    if hours:
        return f"{hours}h"
    return f"{minutes} min."


def _fmt_event_trigger_line(et: EventTriggerConfig) -> Markup:
    events = []
    if et.on_sign_out:
        events.append("Sign-out")
    if et.on_lock:
        events.append("Screen lock")
    if et.on_startup:
        events.append("Startup")
    events_str = ", ".join(events) if events else "none"
    return f"Events: {events_str} (min. {_fmt_min_interval(et.min_interval)})"


def _fmt_task_scope(task: MachineTaskConfig) -> Markup:
    if task.scope is None:
        return "-"
    label = _SCOPE_DISPLAY.get(task.scope, task.scope.value)
    if task.scope == MachineTaskScope.CUSTOM_VOLUME and task.custom_volumes:
        label += f": {', '.join(esc(volume) for volume in task.custom_volumes)}"
    qualifiers = []
    if task.include_external_drives and task.scope == MachineTaskScope.ENTIRE_MACHINE:
        qualifiers.append("Include external drives")
    if task.scope == MachineTaskScope.CUSTOM_VOLUME and task.include_boot_partition:
        qualifiers.append("Include boot partition")
    if qualifiers:
        label += f" ({', '.join(qualifiers)})"
    return label


def _fmt_task_schedule(task: MachineTaskConfig) -> Markup:
    if task.use_main_schedule:
        return "Follow the default schedule"
    sched = task.schedule
    if sched is None:
        return "-"  # pragma: no cover - parsed plans always carry a schedule when use_main_schedule=False
    if sched.time_schedule is None and sched.event_trigger is not None:
        return _fmt_event_trigger_line(sched.event_trigger)
    sched_str = fmt_schedule_str(sched.time_schedule) if sched.time_schedule else "-"
    if sched.event_trigger is not None:
        sched_str += f"\n{_fmt_event_trigger_line(sched.event_trigger)}"
    return sched_str


_TASK_COLUMNS: tuple[Column[MachineTaskConfig], ...] = (
    Column("Type", lambda t: _WORKLOAD_TYPE_DISPLAY.get(t.workload_type, t.workload_type.value), {"min_width": 15}),
    Column("OS", lambda t: _OS_TYPE_DISPLAY.get(t.os_type), {"min_width": 7}),
    Column("Backup Scope", markup=_fmt_task_scope, options={"min_width": 14}),
    Column("Schedule", markup=_fmt_task_schedule, options={"min_width": 27}),
)



def _fmt_schedule_detail(policy: ProtectionPlanPolicy) -> Markup:
    if policy.schedule is None:
        return "-"
    return fmt_schedule_str(policy.schedule)
