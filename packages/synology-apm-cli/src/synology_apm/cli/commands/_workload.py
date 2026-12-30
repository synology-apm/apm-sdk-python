"""The commands on one workload that `machine`, `m365` and `gws` share.

`WorkloadKind` describes what differs between the categories. `add_action_commands()` and
`add_version_commands()` register the commands that are declared alike everywhere: backup, cancel,
retire, change-plan, and version get / lock / unlock. `run_get()` and `run_version_list()` are the
bodies of `get` and `version list`, whose options differ, so each category declares those itself.
"""
from __future__ import annotations

import inspect
import itertools
from collections.abc import Awaitable, Callable, Coroutine, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Generic, Protocol, TypeVar, get_type_hints

import typer

from synology_apm.cli import _prompt
from synology_apm.cli._async import run_async
from synology_apm.cli._columns import VERSION_COLUMNS, version_to_csv_row
from synology_apm.cli._console import esc
from synology_apm.cli._context import app_context
from synology_apm.cli._display import (
    fmt_retention,
    fmt_retirement_retention,
    fmt_schedule_label,
    print_list_footer,
    print_version_detail,
)
from synology_apm.cli._helpers import apm_session
from synology_apm.cli._options import (
    NAMESPACE_OPTION,
    NEW_PLAN_OPTION,
    OUTPUT_OPTION,
    OWNER_WORKLOAD_ID_OPTION,
    QUIET_OPTION,
    RETIRED_OPTION,
    RETIREMENT_PLAN_OPTION,
    VERSION_ID_OPTION,
    VERSION_ID_OR_LATEST_OPTION,
    WORKLOAD_ID_OPTION,
    YES_IRREVERSIBLE_OPTION,
    YES_OPTION,
)
from synology_apm.cli._render import Column, build_table, without
from synology_apm.cli._serializers import version_detail_to_dict, version_to_dict
from synology_apm.cli._validate import (
    VERSION_STATUS_ARGS,
    WorkloadRef,
    _resolve_plan,
    parse_enum_list,
    parse_time_range,
    print_resolved_version,
    require_input,
    validate_resolve_args,
    validate_version_lock_args,
    validate_version_workload_args,
)
from synology_apm.cli.errors import err_console
from synology_apm.cli.output import (
    ListOutputFormat,
    OutputFormat,
    console,
    dispatch_output,
    dispatch_paginated_list,
)
from synology_apm.sdk import (
    APMClient,
    InvalidOperationError,
    ListResult,
    ProtectionPlan,
    ResourceNotFoundError,
    RetirementPlan,
    VersionStatus,
    Workload,
    WorkloadVersion,
)

W = TypeVar("W", bound=Workload)
_W_contra = TypeVar("_W_contra", bound=Workload, contravariant=True)
_Command = TypeVar("_Command", bound=Callable[..., Coroutine[Any, Any, None]])


# ── What differs between the categories ───────────────────────────────────


class WorkloadCollection(Protocol[_W_contra]):
    """The operations every workload collection of the SDK has."""

    async def backup_now(self, workload: _W_contra) -> None: ...
    async def cancel_backup(self, workload: _W_contra) -> None: ...
    async def retire(self, workload: _W_contra, plan: RetirementPlan) -> None: ...
    async def change_plan(self, workload: _W_contra, plan: ProtectionPlan | RetirementPlan) -> None: ...
    async def list_versions(
        self,
        workload: _W_contra,
        limit: int = ...,
        offset: int = ...,
        since: datetime | None = ...,
        until: datetime | None = ...,
        statuses: list[VersionStatus] | None = ...,
    ) -> ListResult[WorkloadVersion]: ...
    async def get_version(self, workload: _W_contra, version_id: str) -> WorkloadVersion: ...
    async def get_latest_version(self, workload: _W_contra) -> WorkloadVersion: ...
    async def lock_version(self, version: WorkloadVersion) -> None: ...
    async def unlock_version(self, version: WorkloadVersion) -> None: ...


@dataclass(frozen=True)
class ScopeOption:
    """The option that names what a SaaS workload belongs to: an M365 tenant or a GWS domain.

    Attributes:
        parameter: Name of the command parameter.
        option:    Its typer.Option declaration.
        resolve:   Returns the scope to use for the value given (None: selected automatically,
                   and reported to the user).
    """

    parameter: str
    option: Any
    resolve: Callable[[APMClient, str | None], Awaitable[str]]


@dataclass(frozen=True)
class WorkloadKind(Generic[W]):
    """What distinguishes the workload commands of one category or SaaS service.

    Attributes:
        help:          Help text by command, e.g. "backup" or "version get".
        name_argument: The typer.Argument declaration of NAME.
        scope:         The scope option its commands take after --namespace; None if they have none.
        workloads:     The SDK collection.
        resolve:       Fetches the workload a WorkloadRef names, given the value of the scope option
                       and whether to search the retired workloads.
        to_dict:       JSON/YAML form of a workload.
        print_detail:  Prints the detail view of a workload.
        type_label:    Type shown beside the name in confirmations; None to show none.
        has_verify:    Whether the versions of a workload have a verification status.
        resource_type: Resource type of the "already retired" error.
    """

    help: Mapping[str, str]
    name_argument: Any
    scope: ScopeOption | None
    workloads: Callable[[APMClient], WorkloadCollection[W]]
    resolve: Callable[[APMClient, WorkloadRef, str | None, bool], Awaitable[W]]
    to_dict: Callable[[W], dict[str, Any]]
    print_detail: Callable[[W], None]
    type_label: Callable[[W], str | None]
    has_verify: Callable[[W], bool]
    resource_type: str


def workload_command(app: typer.Typer, kind: WorkloadKind[Any], path: str) -> Callable[[_Command], _Command]:
    """Register an async function as the command ``path`` ("backup", "version get") of a kind.

    The function takes the value of the kind's scope option as ``scope``. On the command line that
    parameter has the name and declaration of ``kind.scope``, or is absent when the kind has none.
    """
    def register(function: _Command) -> _Command:
        run = run_async(function)
        scope = kind.scope
        hints = get_type_hints(function)
        parameters: list[inspect.Parameter] = []
        for parameter in inspect.signature(function).parameters.values():
            declared = parameter.replace(annotation=hints[parameter.name])
            if parameter.name != "scope":
                parameters.append(declared)
            elif scope is not None:
                parameters.append(declared.replace(name=scope.parameter, default=scope.option))

        def command(**values: Any) -> None:
            run(scope=values.pop(scope.parameter) if scope is not None else None, **values)

        # Typer reads the parameters from the signature, and their types from the annotations.
        command.__signature__ = inspect.Signature(parameters)  # type: ignore[attr-defined]
        command.__annotations__ = {parameter.name: parameter.annotation for parameter in parameters}
        app.command(path.rpartition(" ")[2], help=kind.help[path])(command)
        return function

    return register


# ── get / version list: bodies ────────────────────────────────────────────


async def run_get(
    ctx: typer.Context,
    kind: WorkloadKind[W],
    *,
    name: str | None,
    workload_id: str | None,
    namespace: str | None,
    scope: str | None = None,
    retired: bool,
    output: OutputFormat,
) -> None:
    """Body of `<category> get`."""
    ref = validate_resolve_args(ctx, name, workload_id, namespace)
    async with apm_session(ctx) as apm:
        wl = await kind.resolve(apm, ref, scope, retired)

    if dispatch_output(wl, output, kind.to_dict):
        return
    kind.print_detail(wl)


async def run_version_list(
    ctx: typer.Context,
    kind: WorkloadKind[W],
    *,
    name: str | None,
    workload_id: str | None,
    namespace: str | None,
    scope: str | None = None,
    retired: bool,
    limit: int,
    offset: int,
    page_all: bool,
    since: str | None,
    until: str | None,
    status: list[str] | None,
    output: ListOutputFormat,
    verbose: bool,
) -> None:
    """Body of `<category> version list`."""
    ref = validate_resolve_args(ctx, name, workload_id, namespace, id_flag="--workload-id")
    since_dt, until_dt = parse_time_range(since, until)
    statuses = parse_enum_list(status, VERSION_STATUS_ARGS, "status")
    async with apm_session(ctx) as apm:
        wl = await kind.resolve(apm, ref, scope, retired)
        workloads = kind.workloads(apm)
        result = await dispatch_paginated_list(
            lambda off, lim: workloads.list_versions(
                wl, limit=lim, offset=off, since=since_dt, until=until_dt, statuses=statuses
            ),
            limit=limit, offset=offset, page_all=page_all, output=output,
            to_dict=version_to_dict, to_csv_row=version_to_csv_row,
        )
    if result is None:
        return

    versions, total = result
    console.print(f"Versions: [bold]{esc(wl.name)}[/bold]")
    if verbose:
        console.print(f"Workload ID: {esc(wl.workload_id)}")
        console.print(f"Namespace:   {esc(wl.namespace)}")
    console.print()
    numbers = itertools.count(offset + 1)
    number: Column[WorkloadVersion] = Column("#", lambda v: str(next(numbers)), {"style": "bright_black", "width": 4})
    columns = VERSION_COLUMNS if kind.has_verify(wl) else without(VERSION_COLUMNS, "Verification")
    console.print(build_table([number, *columns], versions))
    print_list_footer(console, len(versions), total, offset)


# ── backup / cancel / retire / change-plan ────────────────────────────────


def add_action_commands(app: typer.Typer, kind: WorkloadKind[W]) -> None:
    """Register backup, cancel, retire and change-plan."""

    @workload_command(app, kind, "backup")
    async def _backup(
        ctx: typer.Context,
        name: str | None = kind.name_argument,
        workload_id: str | None = WORKLOAD_ID_OPTION,
        namespace: str | None = NAMESPACE_OPTION,
        scope: str | None = None,
        quiet: bool = QUIET_OPTION,
    ) -> None:
        ref = validate_resolve_args(ctx, name, workload_id, namespace)
        async with apm_session(ctx) as apm:
            wl = await kind.resolve(apm, ref, scope, False)
            await kind.workloads(apm).backup_now(wl)
            if not quiet:
                console.print("[green]✓[/green] Backup triggered.")
                console.print(f"  Workload: {esc(wl.name)}")
                console.print("\n  Use `synology-apm-cli activity backup list` to check progress.")

    @workload_command(app, kind, "cancel")
    async def _cancel(
        ctx: typer.Context,
        name: str | None = kind.name_argument,
        workload_id: str | None = WORKLOAD_ID_OPTION,
        namespace: str | None = NAMESPACE_OPTION,
        scope: str | None = None,
        yes: bool = YES_OPTION,
        quiet: bool = QUIET_OPTION,
    ) -> None:
        ref = validate_resolve_args(ctx, name, workload_id, namespace)
        async with apm_session(ctx, abortable=True) as apm:
            wl = await kind.resolve(apm, ref, scope, False)
            if not yes:
                label = kind.type_label(wl)
                type_part = f" ({label})" if label else ""
                err_console.print("[yellow]⚠[/yellow] Confirm cancel backup?")
                err_console.print(f"\n  Workload:  {esc(wl.name)}{esc(type_part)}\n")
                _prompt.confirm_action(app_context(ctx), "  Confirm?")
            await kind.workloads(apm).cancel_backup(wl)
            if not quiet:
                console.print(f"[green]✓[/green] Backup cancelled: {esc(wl.name)}")

    @workload_command(app, kind, "retire")
    async def _retire(
        ctx: typer.Context,
        name: str | None = kind.name_argument,
        workload_id: str | None = WORKLOAD_ID_OPTION,
        namespace: str | None = NAMESPACE_OPTION,
        scope: str | None = None,
        plan: str | None = RETIREMENT_PLAN_OPTION,
        yes: bool = YES_IRREVERSIBLE_OPTION,
        quiet: bool = QUIET_OPTION,
    ) -> None:
        ref = validate_resolve_args(ctx, name, workload_id, namespace)
        plan = require_input(ctx, plan, "--plan")
        async with apm_session(ctx, abortable=True) as apm:
            if kind.scope is not None:
                # Once for both lookups below, which then have nothing left to select or report.
                scope = await kind.scope.resolve(apm, scope)
            wl = await _resolve_active(apm, kind, ref, scope)
            retirement_plan = await _resolve_plan(apm, plan, is_retired=True)
            assert isinstance(retirement_plan, RetirementPlan)
            assert retirement_plan.retention is not None
            label = kind.type_label(wl)
            type_part = f" ({label})" if label else ""
            err_console.print("[yellow]⚠[/yellow] Warning: this action is irreversible!")
            err_console.print(f"\n  Workload:     {esc(wl.name)}{esc(type_part)}")
            err_console.print(f"  Retirement Plan: {esc(retirement_plan.name)} ({esc(retirement_plan.plan_id)})")
            err_console.print(f"  Retention:    {fmt_retirement_retention(retirement_plan.retention)}")
            err_console.print("  The workload will be retired and no longer backed up.")
            err_console.print("  Existing backup versions will not be deleted immediately.\n")
            if not yes:
                _prompt.confirm_action(app_context(ctx), "  Confirm retire?")
            await kind.workloads(apm).retire(wl, retirement_plan)
            if not quiet:
                console.print(f"[green]✓[/green] Workload retired: {esc(wl.name)}")

    @workload_command(app, kind, "change-plan")
    async def _change_plan(
        ctx: typer.Context,
        name: str | None = kind.name_argument,
        workload_id: str | None = WORKLOAD_ID_OPTION,
        namespace: str | None = NAMESPACE_OPTION,
        scope: str | None = None,
        retired: bool = RETIRED_OPTION,
        plan: str | None = NEW_PLAN_OPTION,
        yes: bool = YES_OPTION,
        quiet: bool = QUIET_OPTION,
    ) -> None:
        ref = validate_resolve_args(ctx, name, workload_id, namespace)
        plan = require_input(ctx, plan, "--plan")
        async with apm_session(ctx, abortable=True) as apm:
            wl = await kind.resolve(apm, ref, scope, retired)
            new_plan = await _resolve_plan(apm, plan, is_retired=wl.is_retired)
            _print_new_plan(new_plan)
            label = kind.type_label(wl)
            type_part = f"{label}, " if label else ""
            err_console.print(f"  Workload:  {esc(wl.name)} ({esc(type_part)}ID: {esc(wl.workload_id)})")
            err_console.print(f"\n[yellow]⚠[/yellow] Current plan: {esc(wl.plan.name)} -> {esc(new_plan.name)}")
            if not yes:
                _prompt.confirm_action(app_context(ctx), "\nConfirm change plan?")
            await kind.workloads(apm).change_plan(wl, new_plan)
            if not quiet:
                console.print(f"[green]✓[/green] Plan changed: {esc(wl.name)}")


async def _resolve_active(apm: APMClient, kind: WorkloadKind[W], ref: WorkloadRef, scope: str | None) -> W:
    """Fetch the workload to retire; a name that only a retired workload has is reported as such."""
    try:
        return await kind.resolve(apm, ref, scope, False)
    except ResourceNotFoundError:
        if not ref.is_direct:
            try:
                existing = await kind.resolve(apm, ref, scope, True)
                raise InvalidOperationError(
                    f"Workload '{existing.name}' is already retired.",
                    resource_type=kind.resource_type,
                    resource_id=existing.workload_id,
                )
            except ResourceNotFoundError:
                pass
        raise


def _print_new_plan(plan: ProtectionPlan | RetirementPlan) -> None:
    if isinstance(plan, RetirementPlan):
        # always populated for a plan resolved via the retirement_plans collection
        assert plan.retention is not None
        err_console.print("Updating retirement plan:")
        err_console.print(f"  Plan:      {esc(plan.name)} ({esc(plan.plan_id)})")
        err_console.print(f"  Retention: {fmt_retirement_retention(plan.retention)}")
        return
    # always populated for a plan resolved via the plans collection
    assert plan.policy is not None
    err_console.print("Applying protection plan:")
    err_console.print(f"  Plan:      {esc(plan.name)} ({esc(plan.plan_id)})")
    err_console.print(f"  Retention: {fmt_retention(plan.policy.retention)}")
    schedule_label = fmt_schedule_label(plan.policy)
    if schedule_label:
        err_console.print(f"  Schedule:  {schedule_label}")


# ── version get / lock / unlock ───────────────────────────────────────────


def add_version_commands(version_app: typer.Typer, kind: WorkloadKind[W]) -> None:
    """Register version get, lock and unlock."""

    @workload_command(version_app, kind, "version get")
    async def _version_get(
        ctx: typer.Context,
        name: str | None = kind.name_argument,
        version_id: str | None = VERSION_ID_OR_LATEST_OPTION,
        workload_id: str | None = OWNER_WORKLOAD_ID_OPTION,
        namespace: str | None = NAMESPACE_OPTION,
        scope: str | None = None,
        retired: bool = RETIRED_OPTION,
        output: OutputFormat = OUTPUT_OPTION,
    ) -> None:
        ref = validate_version_workload_args(ctx, name, workload_id, namespace)
        async with apm_session(ctx) as apm:
            wl = await kind.resolve(apm, ref, scope, retired)
            if version_id is not None:
                version = await kind.workloads(apm).get_version(wl, version_id)
            else:
                version = await kind.workloads(apm).get_latest_version(wl)
            print_resolved_version(version_id, version)
            activity = await apm.activities.backup.get_by_version(version)
            if dispatch_output(version, output, lambda v: version_detail_to_dict(v, activity)):
                return
            print_version_detail(console, version, activity)

    async def _get_version(
        apm: APMClient, ref: WorkloadRef, scope: str | None, retired: bool, version_id: str
    ) -> WorkloadVersion:
        wl = await kind.resolve(apm, ref, scope, retired)
        return await kind.workloads(apm).get_version(wl, version_id)

    @workload_command(version_app, kind, "version lock")
    async def _version_lock(
        ctx: typer.Context,
        name: str | None = kind.name_argument,
        version_id: str | None = VERSION_ID_OPTION,
        workload_id: str | None = OWNER_WORKLOAD_ID_OPTION,
        namespace: str | None = NAMESPACE_OPTION,
        scope: str | None = None,
        retired: bool = RETIRED_OPTION,
        quiet: bool = QUIET_OPTION,
    ) -> None:
        ref, version_id = validate_version_lock_args(ctx, name, workload_id, namespace, version_id)
        async with apm_session(ctx) as apm:
            await kind.workloads(apm).lock_version(await _get_version(apm, ref, scope, retired, version_id))
        if not quiet:
            console.print(f"[green]✓[/green] Version locked: {esc(version_id)}")

    @workload_command(version_app, kind, "version unlock")
    async def _version_unlock(
        ctx: typer.Context,
        name: str | None = kind.name_argument,
        version_id: str | None = VERSION_ID_OPTION,
        workload_id: str | None = OWNER_WORKLOAD_ID_OPTION,
        namespace: str | None = NAMESPACE_OPTION,
        scope: str | None = None,
        retired: bool = RETIRED_OPTION,
        quiet: bool = QUIET_OPTION,
    ) -> None:
        ref, version_id = validate_version_lock_args(ctx, name, workload_id, namespace, version_id)
        async with apm_session(ctx) as apm:
            await kind.workloads(apm).unlock_version(await _get_version(apm, ref, scope, retired, version_id))
        if not quiet:
            console.print(f"[green]✓[/green] Version unlocked: {esc(version_id)}")
