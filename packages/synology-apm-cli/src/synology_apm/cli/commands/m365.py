"""synology-apm-cli m365 — Microsoft 365 backup resource management commands.

Command structure:
  synology-apm-cli m365 (exchange|onedrive|chat|group|sharepoint|teams)
    list/get/backup/cancel/retire/change-plan/version (all types; built by _saas_workload.py)
    export list/cancel/download (exchange and group only; built by m365_export.py)

get / backup / cancel / retire / change-plan / version / export support two modes:
  Search mode: <identifier> -t <tid>       (UPN / group email / site or team name)
  Direct mode: --id <uid> --namespace <ns> (exact lookup; version/export subcommands
               use --workload-id because --id refers to the version/activity there)
"""
from __future__ import annotations

import typer

from synology_apm.cli._columns import m365_workload_columns, m365_workload_to_csv_row
from synology_apm.cli._console import esc
from synology_apm.cli._display import fmt_m365_info, print_workload_detail
from synology_apm.cli._labels import _M365_INFO_COL_LABELS, _M365_WORKLOAD_TYPE_DISPLAY
from synology_apm.cli._serializers import saas_workload_to_dict
from synology_apm.cli._validate import WorkloadRef
from synology_apm.cli.commands._saas_workload import SaasCategory, SaasService, make_service_app
from synology_apm.cli.commands.m365_export import _TENANT_ID_OPTION, _make_export_app
from synology_apm.cli.output import console
from synology_apm.sdk import M365Workload, M365WorkloadType, WorkloadCategory

app = typer.Typer()


def _print_workload_detail(wl: M365Workload) -> None:
    info_col = _M365_INFO_COL_LABELS.get(wl.workload_type, "Info")
    type_display = _M365_WORKLOAD_TYPE_DISPLAY.get(wl.workload_type, wl.workload_type.value)
    print_workload_detail(
        console, wl,
        type_label=f"M365 / {type_display}",
        info_rows=[(info_col, esc(fmt_m365_info(wl))), ("Tenant ID", esc(wl.tenant_id))],
    )


_CATEGORY = SaasCategory(
    command="m365",
    product="M365",
    article="an",
    category=WorkloadCategory.M365,
    scope_noun="tenant",
    scope_parameter="tenant_id",
    scope_option=_TENANT_ID_OPTION,
    scope_of=lambda wl: wl.tenant_id,
    get_application=lambda apm, tenant_id: apm.saas.get_m365_tenant(tenant_id),
    workloads=lambda apm: apm.m365.workloads,
    resolve=WorkloadRef.resolve_m365,
    columns=m365_workload_columns,
    to_dict=saas_workload_to_dict,
    to_csv_row=m365_workload_to_csv_row,
    print_detail=_print_workload_detail,
    resource_type="M365Workload",
)


def _service(
    workload_type: M365WorkloadType, label: str, name_help: str, example: str
) -> SaasService[M365WorkloadType]:
    return SaasService(
        command=workload_type.value,
        workload_type=workload_type,
        label=label,
        info_column=_M365_INFO_COL_LABELS[workload_type],
        name_help=name_help,
        example=example,
    )


_UPN_HELP = "UPN (search mode, e.g. alice@contoso.com)"
_UPN_EXAMPLE = '"alice@contoso.com"'

_SERVICES = (
    _service(M365WorkloadType.EXCHANGE, "Mailbox (Exchange)", _UPN_HELP, _UPN_EXAMPLE),
    _service(M365WorkloadType.ONEDRIVE, "OneDrive", _UPN_HELP, _UPN_EXAMPLE),
    _service(M365WorkloadType.CHAT, "Teams Chat", _UPN_HELP, _UPN_EXAMPLE),
    _service(M365WorkloadType.SHAREPOINT, "SharePoint Sites", "Site name (search mode)", '"Marketing"'),
    _service(M365WorkloadType.TEAMS, "Teams Channels", "Team name (search mode)", '"Engineering"'),
    _service(
        M365WorkloadType.GROUP, "Group Exchange",
        "Group email (search mode, e.g. marketing@contoso.com)", '"marketing@contoso.com"',
    ),
)

for _svc in _SERVICES:
    _service_app = make_service_app(_CATEGORY, _svc)
    if _svc.workload_type in (M365WorkloadType.EXCHANGE, M365WorkloadType.GROUP):
        _service_app.add_typer(_make_export_app(_svc.command, _svc.name_help), name="export")
    app.add_typer(_service_app, name=_svc.command)
