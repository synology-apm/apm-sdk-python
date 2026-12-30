"""GWS (Google Workspace) tools: domain lookup, auto-backup rules, collaboration and account settings."""
from __future__ import annotations

from typing import Annotated, Any

from fastmcp import Context
from pydantic import Field

from synology_apm.mcp._errors import InvalidArgumentError
from synology_apm.mcp._helpers import ToolResult, get_result, unknown_owner_named
from synology_apm.mcp._models import (
    GWSAutoBackupRuleChanges,
    GWSAutoBackupRuleInput,
    SharedDriveSettingChanges,
    SharedDriveSettingInput,
)
from synology_apm.mcp._registrar import ToolRegistrar
from synology_apm.mcp._requests import (
    check_fixed,
    check_self_id,
    given_fields,
    rule_arguments,
    rule_changes,
    shared_drive_request,
    updated_input,
)
from synology_apm.mcp._security import DESTRUCTIVE_PREVIEW_SUFFIX, audit_params, destructive_tool, run_audited_tool
from synology_apm.sdk import APMClient, GWSAutoBackupRule, ResourceNotFoundError

_RuleUid = Annotated[str, Field(description="The uid of a rule in list_gws_auto_backup_rules.")]


async def _find_rule(apm: APMClient, domain: str, rule_uid: str) -> GWSAutoBackupRule:
    """Resolve a GWS auto-backup rule by uid within a domain, or raise ResourceNotFoundError."""
    result = await apm.gws.auto_backup_rules.list(domain)
    rule = next((r for r in result.rules if r.uid == rule_uid), None)
    if rule is None:
        raise ResourceNotFoundError(
            f"Auto-backup rule {rule_uid!r} not found.", resource_type="GWSAutoBackupRule", resource_id=rule_uid,
        )
    return rule


def register(registrar: ToolRegistrar) -> None:
    # ── Domain lookup tool ────────────────────────────────────────────────────

    @registrar.tool(description="Get GWS domain details by domain (see list_saas_applications for valid IDs).")
    async def get_gws_domain(ctx: Context, domain: str) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await get_result(apm.saas.get_gws_domain(domain), lambda x: x.to_dict())

    # ── Auto backup rules ─────────────────────────────────────────────────────

    @registrar.tool(description="List GWS auto-backup rules, collaboration service settings, and protected-account-type settings for a domain.")
    async def list_gws_auto_backup_rules(
        ctx: Context,
        *,
        domain: str,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await get_result(apm.gws.auto_backup_rules.list(domain), lambda x: x.to_dict())

    # ── Admin GWS tools ───────────────────────────────────────────────────────

    @registrar.tool("admin", description=(
        "Create a GWS auto-backup rule for a domain. rule has the shape of a rule in "
        "list_gws_auto_backup_rules; namespace and plan_id are required. The call returns no rule id: find the "
        "new rule's uid with list_gws_auto_backup_rules."
    ))
    async def create_gws_auto_backup_rule(ctx: Context, domain: str, rule: GWSAutoBackupRuleInput) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _create() -> dict[str, Any]:
            check_self_id("rule", rule.model_dump(), "domain", domain)
            await apm.gws.auto_backup_rules.create(domain, **rule_arguments(rule))
            return {"ok": True, "domain": domain, "plan_id": rule.plan_id}

        return await run_audited_tool(
            _create(), "create_gws_auto_backup_rule", audit_params(domain=domain, rule=rule),
        )

    @registrar.tool("admin", idempotent=True, description=(
        "Update a GWS auto-backup rule; find its uid with list_gws_auto_backup_rules. rule holds only what "
        "changes: an omitted field keeps its current value, a given group-id list replaces the current one "
        "([] clears it)."
    ))
    async def update_gws_auto_backup_rule(
        ctx: Context, domain: str, rule_uid: _RuleUid, rule: GWSAutoBackupRuleChanges
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _update() -> dict[str, Any]:
            given = given_fields("rule", rule)
            current = await _find_rule(apm, domain, rule_uid)
            check_self_id("rule", given, "uid", rule_uid)
            check_self_id("rule", given, "domain", domain)
            check_fixed("rule", "rule", GWSAutoBackupRuleInput, given, current.to_dict())
            await apm.gws.auto_backup_rules.update(current, **rule_changes(GWSAutoBackupRuleInput, given))
            return {"ok": True, "uid": rule_uid}

        return await run_audited_tool(
            _update(), "update_gws_auto_backup_rule", audit_params(domain=domain, rule_uid=rule_uid, rule=rule),
        )

    @registrar.tool("admin", idempotent=True, description=(
        "Update the Shared Drive setting of a domain. shared_drive_setting has the shape "
        "list_gws_auto_backup_rules returns and holds only what changes; null, or plan_id \"\", turns the "
        "service off."
    ))
    async def update_gws_collab_settings(
        ctx: Context, domain: str, shared_drive_setting: SharedDriveSettingChanges | None
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _update() -> dict[str, Any]:
            async with unknown_owner_named(lambda: apm.saas.get_gws_domain(domain)):
                setting = None
                if shared_drive_setting is not None:
                    given = given_fields("shared_drive_setting", shared_drive_setting)
                    current = (await apm.gws.auto_backup_rules.list(domain)).to_dict()["shared_drive_setting"] or {}
                    updated = updated_input("shared_drive_setting", current, given, SharedDriveSettingInput)
                    setting = shared_drive_request(updated, given, current)
                await apm.gws.auto_backup_rules.update_collab_settings(domain, shared_drive=setting)
            return {"ok": True, "domain": domain}

        return await run_audited_tool(
            _update(), "update_gws_collab_settings",
            audit_params(domain=domain, shared_drive_setting=shared_drive_setting),
        )

    @registrar.tool("admin", idempotent=True, description=(
        "Update which additional Google Workspace account types are auto-protected for a domain. "
        "Licensed accounts are always auto-protected; this controls whether unlicensed and/or "
        "archived accounts are also included. A flag that is not given keeps its current value; give at least "
        "one."
    ))
    async def update_gws_protected_account_types(
        ctx: Context,
        *,
        domain: str,
        include_unlicensed_accounts: bool | None = None,
        include_archived_accounts: bool | None = None,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _update() -> dict[str, Any]:
            unlicensed, archived = include_unlicensed_accounts, include_archived_accounts
            if unlicensed is None and archived is None:
                raise InvalidArgumentError(
                    "include_unlicensed_accounts",
                    "Give include_unlicensed_accounts, include_archived_accounts or both.",
                )
            async with unknown_owner_named(lambda: apm.saas.get_gws_domain(domain)):
                if unlicensed is None or archived is None:
                    current = await apm.gws.auto_backup_rules.list(domain)
                    unlicensed = current.include_unlicensed_accounts if unlicensed is None else unlicensed
                    archived = current.include_archived_accounts if archived is None else archived
                await apm.gws.auto_backup_rules.update_protected_account_types(
                    domain, include_unlicensed_accounts=unlicensed, include_archived_accounts=archived,
                )
            return {
                "ok": True,
                "domain": domain,
                "include_unlicensed_accounts": unlicensed,
                "include_archived_accounts": archived,
            }

        return await run_audited_tool(
            _update(),
            action="update_gws_protected_account_types",
            params=audit_params(
                domain=domain,
                include_unlicensed_accounts=include_unlicensed_accounts,
                include_archived_accounts=include_archived_accounts,
            ),
        )

    @registrar.tool("admin", destructive=True, description=(
        "Delete a GWS auto-backup rule; find its uid via list_gws_auto_backup_rules. "
        f"{DESTRUCTIVE_PREVIEW_SUFFIX}"
    ))
    async def delete_gws_auto_backup_rule(
        ctx: Context,
        rule_uid: _RuleUid,
        *,
        domain: str,
        confirm: bool = False,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _delete(rule: GWSAutoBackupRule) -> dict[str, Any]:
            await apm.gws.auto_backup_rules.delete(rule)
            return {"ok": True, "domain": domain, "rule_uid": rule_uid}

        return await destructive_tool(
            confirm=confirm,
            action="delete_gws_auto_backup_rule",
            warning="This permanently removes the auto-backup rule. Pass confirm=true to proceed.",
            resolve_coro=_find_rule(apm, domain, rule_uid),
            preview_target_fn=lambda r: {"uid": r.uid, "domain": r.domain, "plan_id": r.plan_id},
            execute_fn=_delete,
            params=audit_params(domain=domain, rule_uid=rule_uid, confirm=confirm),
        )
