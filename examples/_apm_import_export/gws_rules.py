"""Auto-backup rules of Google Workspace domains."""
from __future__ import annotations

from collections.abc import Mapping
from functools import partial
from typing import Any

from _common import list_gws_domains

from synology_apm.sdk import GWSSharedDriveSetting

from .auto_backup_rules import AutoBackupRules, CollabServices, MakeReference, Resolve, Setting, Suite


def _services_of(block: dict[str, Any]) -> Mapping[str, Any] | None:
    """A collab_services that is there but has no Shared Drive entry disables the service."""
    if "collab_services" not in block:
        return None
    services = block["collab_services"]
    shared_drive = services.get("shared_drive") if isinstance(services, dict) else None
    return {"shared_drive": shared_drive} if isinstance(shared_drive, dict) else {}


class ProtectedAccountTypes(Setting):
    """Which accounts without a licence are protected. The value has only the fields that are given."""

    type = "gws_protected_account_types"
    block_key = "protected_account_types"
    _FIELDS = ("include_unlicensed_accounts", "include_archived_accounts")

    def _current(self, current: Any) -> dict[str, bool]:
        return {name: getattr(current, name) for name in self._FIELDS}

    def is_configured(self, current: Any) -> bool:
        return any(self._current(current).values())

    def serialize(self, current: Any, make_reference: MakeReference) -> dict[str, Any]:
        return self._current(current)

    def is_specified(self, block: dict[str, Any]) -> bool:
        return bool(block.get(self.block_key))

    def read(self, block: dict[str, Any], resolve: Resolve) -> Any:
        given = block[self.block_key]
        if not isinstance(given, dict):
            return None
        return {name: bool(given[name]) for name in self._FIELDS if name in given} or None

    def is_kept(self, current: Any, value: Any) -> bool:
        now = self._current(current)
        return now == {**now, **value}

    async def write(self, collection: Any, scope: dict[str, str], current: Any, value: Any) -> None:
        # A field that is not given keeps its current value.
        await collection.update_protected_account_types(**scope, **{**self._current(current), **value})


GWS = Suite(
    name="GWS",
    prefix="gws",
    scope="domain",
    scope_field="domain",
    scope_section="gws_domains",
    scope_description=(
        "GWS domain reference table — one entry per Google Workspace domain.",
        "  ref_key — stable in-YAML alias; referenced by domain_ref in gws_auto_backup_rules.",
        "            Assign any unique name; rename freely.",
        "  domain  — Google Workspace domain name.",
        "",
        "Informational comment per entry (name) is not read on import.",
    ),
    scopes_counted_as="GWS domain(s)",
    rule_section="gws_auto_backup_rules",
    rule_description=(
        "GWS auto-backup rules — one entry per Google Workspace domain.",
        "  domain_ref         — ref_key from the gws_domains table above.",
        "                       For backward compatibility, domain may be used directly when domain_ref is absent.",
        "  user_rules         — per-plan rules for Mail / Calendar / Contact / Drive workloads.",
        "    backup_server_ref  — ref_key of the backup server (backup_servers above).",
        "    plan_ref           — ref_key of the GWS protection plan (protection_plans above).",
        "    mail_groups        — Google Group IDs whose Mail members are auto-protected.",
        "    calendar_groups    — Google Group IDs whose Calendar members are auto-protected.",
        "    contact_groups     — Google Group IDs whose Contact members are auto-protected.",
        "    drive_groups       — Google Group IDs whose Drive members are auto-protected.",
        "  collab_services    — domain-wide settings for Collaboration service types.",
        "    shared_drive       — Shared Drives auto-backup (backup_server_ref + plan_ref).",
        "                         Omit or set to null to disable; only written on export when enabled.",
        "  protected_account_types — domain-wide setting, always written on export.",
        "    include_unlicensed_accounts — true to auto-protect unlicensed Google Workspace accounts.",
        "    include_archived_accounts   — true to auto-protect archived Google Workspace accounts.",
        "                                  Omit the whole block to leave the current setting unchanged.",
        "",
        "On import, each user rule is matched by (backup_server_ref, plan_ref) within the domain.",
        "  No match → create; match + on-conflict=overwrite → update; match + skip → skip.",
        "collab_services and protected_account_types are independent settings, each applied or",
        "  skipped on its own per domain (overwrite or skip) — omitting one does not affect the other.",
        "Domains not found on the target APM are skipped with an error.",
    ),
    groups=("mail", "calendar", "contact", "drive"),
    settings=(
        CollabServices(
            type="gws_shared_drive",
            services={"shared_drive": "shared_drive_setting"},
            make_setting=partial(GWSSharedDriveSetting, backup_user_id=""),
            services_of=_services_of,
        ),
        ProtectedAccountTypes(),
    ),
    list_scopes=list_gws_domains,
    scope_comment=lambda domain: f"name: {domain.name}",
    collection=lambda apm: apm.gws.auto_backup_rules,
)


class GWSAutoBackupRules(AutoBackupRules):
    option = "gws-auto-backup-rule"
    suite = GWS
