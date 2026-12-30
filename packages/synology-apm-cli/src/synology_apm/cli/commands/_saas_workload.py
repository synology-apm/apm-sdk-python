"""The workload commands of `m365` and `gws`: one sub-app per service, built from two descriptions.

`SaasCategory` describes what differs between the two categories, `SaasService` what differs between
the services of one category. `make_service_app()` builds the sub-app of a service from them.
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any, Generic, Protocol, TypeVar

import typer

from synology_apm.cli._console import esc
from synology_apm.cli._display import (
    print_list_footer,
)
from synology_apm.cli._helpers import apm_session
from synology_apm.cli._options import (
    LIMIT_OPTION,
    LIST_OUTPUT_OPTION,
    NAMESPACE_FILTER_OPTION,
    NAMESPACE_OPTION,
    NAMESPACE_WITH_ID_OPTION,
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
    WORKLOAD_STATUS_FILTER_OPTION,
)
from synology_apm.cli._render import Column, build_table, without
from synology_apm.cli._spinner import api_spinner
from synology_apm.cli._validate import (
    WORKLOAD_STATUS_ARGS,
    WorkloadRef,
    _resolve_plans,
    _resolve_saas_tenant_id,
    parse_enum_list,
    print_resolved_saas_tenant,
)
from synology_apm.cli.commands._workload import (
    ScopeOption,
    WorkloadCollection,
    WorkloadKind,
    add_action_commands,
    add_version_commands,
    run_get,
    run_version_list,
    workload_command,
)
from synology_apm.cli.output import (
    ListOutputFormat,
    OutputFormat,
    console,
    dispatch_paginated_list,
)
from synology_apm.sdk import (
    APMClient,
    GWSDomainInfo,
    ListResult,
    M365TenantInfo,
    ProtectionPlan,
    RetirementPlan,
    Workload,
    WorkloadCategory,
    WorkloadStatus,
)

W = TypeVar("W", bound=Workload)
T = TypeVar("T", bound=Enum)
_T_contra = TypeVar("_T_contra", bound=Enum, contravariant=True)


class SaasWorkloadCollection(WorkloadCollection[W], Protocol[W, _T_contra]):
    """A workload collection whose listing is for one scope and service."""

    async def list(
        self,
        scope: str,
        /,
        workload_type: _T_contra,
        namespace: list[str] | None = ...,
        plan: list[ProtectionPlan | RetirementPlan] | None = ...,
        keyword: str | None = ...,
        is_retired: bool = ...,
        status: list[WorkloadStatus] | None = ...,
        limit: int = ...,
        offset: int = ...,
    ) -> ListResult[W]: ...


@dataclass(frozen=True)
class SaasCategory(Generic[W, T]):
    """What distinguishes the workload commands of one SaaS category.

    The scope is what a workload belongs to: the tenant in M365, the domain in GWS.

    Attributes:
        command:         Name of the top-level command.
        product:         Name of the category in help texts.
        article:         Indefinite article of ``product``.
        category:        The SDK's category.
        scope_noun:      What the scope is called in messages.
        scope_parameter: Name of the scope option without dashes, with underscores.
        scope_option:    The typer.Option declaration of the scope option.
        scope_of:        Reads the scope of a workload.
        get_application: Fetches the tenant or domain shown above a listing.
        workloads:       The SDK collection.
        resolve:         The WorkloadRef method that fetches a workload.
        columns:         The columns of the listing, given the header of the info column.
        to_dict:         JSON/YAML form of a workload.
        to_csv_row:      CSV form of a workload.
        print_detail:    Prints the detail view of a workload.
        resource_type:   Resource type of the "already retired" error.
    """

    command: str
    product: str
    article: str
    category: WorkloadCategory
    scope_noun: str
    scope_parameter: str
    scope_option: Any
    scope_of: Callable[[W], str]
    get_application: Callable[[APMClient, str], Awaitable[M365TenantInfo | GWSDomainInfo]]
    workloads: Callable[[APMClient], SaasWorkloadCollection[W, T]]
    resolve: Callable[[WorkloadRef, APMClient, str | None, T, bool], Awaitable[W]]
    columns: Callable[[str], Sequence[Column[W]]]
    to_dict: Callable[[W], dict[str, Any]]
    to_csv_row: Callable[[W], dict[str, Any]]
    print_detail: Callable[[W], None]
    resource_type: str


@dataclass(frozen=True)
class SaasService(Generic[T]):
    """One service of a SaaS category.

    Attributes:
        command:       Name of the sub-command.
        workload_type: The SDK's sub-type.
        label:         Name of the service in help texts.
        info_column:   Header of the column with the value that identifies a workload.
        name_help:     Help text of the NAME argument.
        example:       NAME in the examples of help texts, quoted for the shell.
    """

    command: str
    workload_type: T
    label: str
    info_column: str
    name_help: str
    example: str


def make_service_app(category: SaasCategory[W, T], service: SaasService[T]) -> typer.Typer:
    """Build the sub-app of one service: list, and the commands on one workload."""
    kind = _make_kind(category, service)
    service_app = typer.Typer(help=f"Manage {category.product} {service.label} workloads.", no_args_is_help=True)

    @workload_command(service_app, kind, "list")
    async def _list(
        ctx: typer.Context,
        scope: str | None = None,
        retired: bool = RETIRED_FILTER_OPTION,
        search: str | None = SEARCH_OPTION,
        namespace: list[str] | None = NAMESPACE_FILTER_OPTION,
        plan: list[str] | None = PLAN_FILTER_OPTION,
        status: list[str] | None = WORKLOAD_STATUS_FILTER_OPTION,
        limit: int = LIMIT_OPTION,
        offset: int = OFFSET_OPTION,
        page_all: bool = PAGE_ALL_OPTION,
        output: ListOutputFormat = LIST_OUTPUT_OPTION,
        verbose: bool = VERBOSE_OPTION,
    ) -> None:
        status_enums = parse_enum_list(status, WORKLOAD_STATUS_ARGS, "status")
        async with apm_session(ctx) as apm:
            scope_id = await _resolve_scope(category, apm, scope)
            resolved_plans = await _resolve_plans(apm, plan, is_retired=retired)
            with api_spinner("Fetching workloads..."):
                list_coro = dispatch_paginated_list(
                    lambda off, lim: category.workloads(apm).list(
                        scope_id, workload_type=service.workload_type, keyword=search,
                        namespace=namespace, is_retired=retired, plan=resolved_plans,
                        status=status_enums,
                        limit=lim, offset=off,
                    ),
                    limit=limit, offset=offset, page_all=page_all, output=output,
                    to_dict=category.to_dict, to_csv_row=category.to_csv_row,
                )
                if output == ListOutputFormat.TABLE:
                    application, result = await asyncio.gather(
                        category.get_application(apm, scope_id), list_coro,
                    )
                else:
                    application = None
                    result = await list_coro

        if result is None:
            return
        workloads, total = result
        if application is not None:
            _print_scope_header(category.scope_noun, application)
        columns = category.columns(service.info_column)
        shown = without(columns, "Status") if retired else columns
        console.print(build_table(shown, workloads, verbose=verbose))
        print_list_footer(console, len(workloads), total, offset)

    @workload_command(service_app, kind, "get")
    async def _get(
        ctx: typer.Context,
        name: str | None = kind.name_argument,
        workload_id: str | None = WORKLOAD_ID_WITH_NAMESPACE_OPTION,
        namespace: str | None = NAMESPACE_WITH_ID_OPTION,
        scope: str | None = None,
        retired: bool = RETIRED_OPTION,
        output: OutputFormat = OUTPUT_OPTION,
    ) -> None:
        await run_get(
            ctx, kind, name=name, workload_id=workload_id, namespace=namespace, scope=scope,
            retired=retired, output=output,
        )

    add_action_commands(service_app, kind)

    version_app = typer.Typer(
        help=f"Manage {category.product} {service.label} backup versions.", no_args_is_help=True,
    )
    service_app.add_typer(version_app, name="version")

    @workload_command(version_app, kind, "version list")
    async def _version_list(
        ctx: typer.Context,
        name: str | None = kind.name_argument,
        workload_id: str | None = OWNER_WORKLOAD_ID_OPTION,
        namespace: str | None = NAMESPACE_OPTION,
        scope: str | None = None,
        retired: bool = RETIRED_OPTION,
        limit: int = VERSION_LIMIT_OPTION,
        offset: int = OFFSET_OPTION,
        page_all: bool = PAGE_ALL_OPTION,
        since: str | None = SINCE_OPTION,
        until: str | None = UNTIL_OPTION,
        status: list[str] | None = VERSION_STATUS_OPTION,
        output: ListOutputFormat = LIST_OUTPUT_OPTION,
        verbose: bool = VERBOSE_OPTION,
    ) -> None:
        await run_version_list(
            ctx, kind, name=name, workload_id=workload_id, namespace=namespace, scope=scope,
            retired=retired, limit=limit, offset=offset, page_all=page_all, since=since, until=until,
            status=status, output=output, verbose=verbose,
        )

    add_version_commands(version_app, kind)
    return service_app


def _make_kind(category: SaasCategory[W, T], service: SaasService[T]) -> WorkloadKind[W]:
    async def resolve(apm: APMClient, ref: WorkloadRef, scope: str | None, is_retired: bool) -> W:
        wl = await category.resolve(ref, apm, scope, service.workload_type, is_retired)
        print_resolved_saas_tenant(scope, category.scope_of(wl), label=category.scope_noun)
        return wl

    return WorkloadKind(
        help=_help_texts(category, service),
        name_argument=typer.Argument(None, help=service.name_help),
        scope=ScopeOption(
            parameter=category.scope_parameter,
            option=category.scope_option,
            resolve=lambda apm, given: _resolve_scope(category, apm, given),
        ),
        workloads=category.workloads,
        resolve=resolve,
        to_dict=category.to_dict,
        print_detail=category.print_detail,
        type_label=lambda wl: None,
        has_verify=lambda wl: False,
        resource_type=category.resource_type,
    )


async def _resolve_scope(category: SaasCategory[W, T], apm: APMClient, given: str | None) -> str:
    """Return the given scope, or select the first one of the category and report it."""
    scope = await _resolve_saas_tenant_id(apm, given, category=category.category)
    print_resolved_saas_tenant(given, scope, label=category.scope_noun)
    return scope


def _help_texts(category: SaasCategory[W, T], service: SaasService[T]) -> dict[str, str]:
    """The help text of every command of a service."""
    command = f"synology-apm-cli {category.command} {service.command}"
    workload = f"{category.article} {category.product} Workload"
    example = service.example
    search = "\b\nSearch mode:\n"
    scope_flag = f"--{category.scope_parameter.replace('_', '-')}"
    direct = f"\b\nDirect mode ({scope_flag} not required):\n"
    return {
        "list": f"List {category.product} Workloads of this type.",
        "get": (
            f"Show details for {workload}.\n\n"
            "\b\nSearch mode (searches protected workloads by default):\n"
            f"  {command} get {example}\n"
            f"  {command} get {example} --retired\n\n"
            f"{direct}"
            f"  {command} get --id <uid> --namespace <ns>"
        ),
        "backup": (
            f"Trigger an on-demand backup for {workload}.\n\n"
            f"{search}"
            f"  {command} backup {example}\n\n"
            f"{direct}"
            f"  {command} backup --id <uid> --namespace <ns>"
        ),
        "cancel": (
            f"Cancel the running backup for {workload}.\n\n"
            f"{search}"
            f"  {command} cancel {example}\n\n"
            f"{direct}"
            f"  {command} cancel --id <uid> --namespace <ns>"
        ),
        "retire": (
            f"Retire {workload} (irreversible; requires confirmation).\n\n"
            f"{search}"
            f"  {command} retire {example} --plan \"Compliance Retention\"\n\n"
            f"{direct}"
            f"  {command} retire --id <uid> --namespace <ns> --plan <plan-id>"
        ),
        "change-plan": (
            f"Change the Protection Plan or Retirement Plan assigned to {workload}.\n\n"
            "The plan type --plan is resolved against is auto-detected from the workload's current "
            "state: a Protection Plan for an active workload, a Retirement Plan for an "
            "already-retired one.\n\n"
            f"{search}"
            f"  {command} change-plan {example} --plan \"Daily Backup\"\n"
            f"  {command} change-plan {example} --retired --plan \"Compliance Retention\"\n\n"
            f"{direct}"
            f"  {command} change-plan --id <uid> --namespace <ns> --plan <plan-id>"
        ),
        "version list": (
            f"List backup version history for {workload}.\n\n"
            f"{search}"
            f"  {command} version list {example}\n"
            f"  {command} version list {example} --retired\n\n"
            f"{direct}"
            f"  {command} version list --workload-id <workload-id> --namespace <ns>"
        ),
        "version get": (
            "Show activity details and logs for a backup version (omit --id to get the latest).\n\n"
            "\b\nSearch mode (by workload name; omit --id for latest):\n"
            f"  {command} version get {example}\n"
            f"  {command} version get {example} --id <version-id>\n"
            f"  {command} version get {example} --id <version-id> --retired\n\n"
            f"\b\nDirect mode ({scope_flag} not required; omit --id for latest):\n"
            f"  {command} version get --workload-id <wl-id> --namespace <ns>\n"
            f"  {command} version get --workload-id <wl-id> --namespace <ns> --id <version-id>"
        ),
        "version lock": (
            "Lock a backup version to prevent deletion by retention rules.\n\n"
            f"{search}"
            f"  {command} version lock {example} --id <ver-id>\n\n"
            f"{direct}"
            f"  {command} version lock --workload-id <wl-id> --namespace <ns> --id <ver-id>"
        ),
        "version unlock": (
            "Unlock a backup version, allowing retention rules to delete it.\n\n"
            f"{search}"
            f"  {command} version unlock {example} --id <ver-id>\n\n"
            f"{direct}"
            f"  {command} version unlock --workload-id <wl-id> --namespace <ns> --id <ver-id>"
        ),
    }


# ── Formatting helpers ────────────────────────────────────────────────────


def _print_scope_header(scope_noun: str, application: M365TenantInfo | GWSDomainInfo) -> None:
    name = application.name or "-"
    domain = application.domain or "-"
    console.print(f"{esc(scope_noun.capitalize())}: [bold]{esc(name)}[/bold] ({esc(domain)})")
    console.print()
