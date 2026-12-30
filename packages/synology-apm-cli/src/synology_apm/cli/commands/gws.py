"""synology-apm-cli gws — Google Workspace backup resource management commands.

Command structure:
  synology-apm-cli gws (mail|calendar|contact|drive|shared-drive)
    list/get/backup/cancel/retire/change-plan/version (all types; built by _saas_workload.py)

get / backup / cancel / retire / change-plan / version support two modes:
  Search mode: <identifier> -d <domain>     (email, or Shared Drive name for shared-drive)
  Direct mode: --id <uid> --namespace <ns>  (exact lookup; version subcommands
               use --workload-id because --id refers to the version there)

No `export` sub-app exists here — GWS backups have no mailbox-export operation.
"""
from __future__ import annotations

import typer

from synology_apm.cli._columns import gws_workload_columns, gws_workload_to_csv_row
from synology_apm.cli._console import esc
from synology_apm.cli._display import fmt_gws_info, print_workload_detail
from synology_apm.cli._labels import _GWS_INFO_COL_LABELS, _GWS_WORKLOAD_TYPE_DISPLAY
from synology_apm.cli._serializers import saas_workload_to_dict
from synology_apm.cli._validate import WorkloadRef
from synology_apm.cli.commands._saas_workload import SaasCategory, SaasService, make_service_app
from synology_apm.cli.output import console
from synology_apm.sdk import GWSWorkload, GWSWorkloadType, WorkloadCategory

app = typer.Typer()

_DOMAIN_OPTION = typer.Option(
    None, "--domain", "-d",
    help="GWS domain (from synology-apm-cli saas list; omit to auto-use the first GWS domain)",
)


def _print_workload_detail(wl: GWSWorkload) -> None:
    info_col = _GWS_INFO_COL_LABELS.get(wl.workload_type, "Info")
    type_display = _GWS_WORKLOAD_TYPE_DISPLAY.get(wl.workload_type, wl.workload_type.value)
    print_workload_detail(
        console, wl,
        type_label=f"GWS / {type_display}",
        info_rows=[(info_col, esc(fmt_gws_info(wl))), ("Domain", esc(wl.domain))],
    )


_CATEGORY = SaasCategory(
    command="gws",
    product="GWS",
    article="a",
    category=WorkloadCategory.GWS,
    scope_noun="domain",
    scope_parameter="domain",
    scope_option=_DOMAIN_OPTION,
    scope_of=lambda wl: wl.domain,
    get_application=lambda apm, domain: apm.saas.get_gws_domain(domain),
    workloads=lambda apm: apm.gws.workloads,
    resolve=WorkloadRef.resolve_gws,
    columns=gws_workload_columns,
    to_dict=saas_workload_to_dict,
    to_csv_row=gws_workload_to_csv_row,
    print_detail=_print_workload_detail,
    resource_type="GWSWorkload",
)


def _service(
    workload_type: GWSWorkloadType, label: str, name_help: str, example: str
) -> SaasService[GWSWorkloadType]:
    return SaasService(
        command=workload_type.value.replace("_", "-"),
        workload_type=workload_type,
        label=label,
        info_column=_GWS_INFO_COL_LABELS[workload_type],
        name_help=name_help,
        example=example,
    )


_EMAIL_HELP = "Email (search mode, e.g. alice@gwsdemo.example.com)"
_EMAIL_EXAMPLE = '"alice@gwsdemo.example.com"'

_SERVICES = (
    _service(GWSWorkloadType.MAIL, "Mail", _EMAIL_HELP, _EMAIL_EXAMPLE),
    _service(GWSWorkloadType.CALENDAR, "Calendar", _EMAIL_HELP, _EMAIL_EXAMPLE),
    _service(GWSWorkloadType.CONTACT, "Contact", _EMAIL_HELP, _EMAIL_EXAMPLE),
    _service(GWSWorkloadType.DRIVE, "Drive", _EMAIL_HELP, _EMAIL_EXAMPLE),
    _service(
        GWSWorkloadType.SHARED_DRIVE, "Shared Drive", "Shared Drive name (search mode)", '"Marketing Drive"',
    ),
)

for _svc in _SERVICES:
    app.add_typer(make_service_app(_CATEGORY, _svc), name=_svc.command)
