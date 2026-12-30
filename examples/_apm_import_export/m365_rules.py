"""Auto-backup rules of Microsoft 365 tenants."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from _common import list_m365_tenants

from synology_apm.sdk import M365CollabServiceSetting

from .auto_backup_rules import AutoBackupRules, CollabServices, Suite


def _services_of(block: dict[str, Any]) -> Mapping[str, Any] | None:
    """An empty collab_services leaves the tenant's settings as they are."""
    services = block.get("collab_services")
    return services if isinstance(services, dict) and services else None


M365 = Suite(
    name="M365",
    prefix="m365",
    scope="tenant",
    scope_field="tenant_id",
    scope_section="saas_tenants",
    scope_description=(
        "SaaS tenant reference table — one entry per M365 tenant.",
        "  ref_key   — stable in-YAML alias; referenced by tenant_ref in m365_auto_backup_rules.",
        "              Assign any unique name; rename freely.",
        "  tenant_id — Azure AD tenant UUID.",
        "",
        "Informational comment per entry (name, domain) is not read on import.",
    ),
    scopes_counted_as="SaaS tenant(s)",
    rule_section="m365_auto_backup_rules",
    rule_description=(
        "M365 auto-backup rules — one entry per M365 tenant.",
        "  tenant_ref         — ref_key from the saas_tenants table above.",
        "                       For backward compatibility, tenant_id may be used directly when tenant_ref is absent.",
        "  user_rules         — per-plan rules for Exchange / OneDrive / Chat workloads.",
        "    backup_server_ref  — ref_key of the backup server (backup_servers above).",
        "    plan_ref           — ref_key of the M365 protection plan (protection_plans above).",
        "    exchange_groups    — Azure AD group IDs whose Exchange members are auto-protected.",
        "    onedrive_groups    — Azure AD group IDs whose OneDrive members are auto-protected.",
        "    chat_groups        — Azure AD group IDs whose Chat members are auto-protected.",
        "  collab_services    — tenant-wide settings for Collaboration service types.",
        "    group_exchange     — Microsoft 365 Groups auto-backup (backup_server_ref + plan_ref).",
        "    mysite             — SharePoint Personal Sites auto-backup.",
        "    sharepoint         — SharePoint Sites auto-backup.",
        "    teams              — Teams auto-backup.",
        "    Omit a type or set to null to disable it; only enabled types are written on export.",
        "",
        "On import, each user rule is matched by (backup_server_ref, plan_ref) within the tenant.",
        "  No match → create; match + on-conflict=overwrite → update; match + skip → skip.",
        "Collab services are always written as a single block per tenant (overwrite or skip).",
        "Tenant IDs not found on the target APM are skipped with an error.",
    ),
    groups=("exchange", "onedrive", "chat"),
    settings=(
        CollabServices(
            type="m365_collab_services",
            services={name: name for name in ("group_exchange", "mysite", "sharepoint", "teams")},
            make_setting=M365CollabServiceSetting,
            services_of=_services_of,
        ),
    ),
    list_scopes=list_m365_tenants,
    scope_comment=lambda tenant: f"name: {tenant.name} | domain: {tenant.domain}",
    collection=lambda apm: apm.m365.auto_backup_rules,
)


class M365AutoBackupRules(AutoBackupRules):
    option = "m365-auto-backup-rule"
    suite = M365
