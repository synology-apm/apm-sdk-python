"""M365 tools: SaaS application and tenant lookup, mailbox exports, auto-backup rules, collaboration settings."""
from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Any

from fastmcp import Context
from pydantic import Field

from synology_apm.mcp._errors import InvalidArgumentError
from synology_apm.mcp._helpers import (
    LIST_RESULT_SUFFIX,
    LimitParam,
    OffsetParam,
    ToolResult,
    get_result,
    list_result,
    resolve_export_activity,
    unknown_owner_named,
)
from synology_apm.mcp._models import (
    M365AutoBackupRuleChanges,
    M365AutoBackupRuleInput,
    M365CollabSettingsChanges,
    M365CollabSettingsInput,
    M365WorkloadKey,
)
from synology_apm.mcp._registrar import ToolRegistrar
from synology_apm.mcp._requests import (
    check_fixed,
    check_self_id,
    given_fields,
    m365_collab_settings,
    rule_arguments,
    rule_changes,
    updated_input,
)
from synology_apm.mcp._security import DESTRUCTIVE_PREVIEW_SUFFIX, audit_params, destructive_tool, run_audited_tool
from synology_apm.mcp._workloads import fetch_m365_workload
from synology_apm.sdk import (
    APMClient,
    ExchangeExportCollection,
    GroupExportCollection,
    InvalidOperationError,
    M365AutoBackupRule,
    M365ExportActivity,
    M365ExportStartResult,
    M365ExportStatus,
    ResourceNotFoundError,
)

_EXPORT_STATUSES = ", ".join(status.value for status in M365ExportStatus)
_RuleUid = Annotated[str, Field(description="The uid of a rule in list_m365_auto_backup_rules.")]


def _export_collection(apm: APMClient, key: M365WorkloadKey) -> ExchangeExportCollection | GroupExportCollection:
    """The export operations of the workload's mailbox, or raise InvalidArgumentError if it has none."""
    if key.workload_type == "exchange":
        return apm.m365.exchange_export
    if key.workload_type == "group":
        return apm.m365.group_export
    raise InvalidArgumentError(
        "workload.workload_type",
        f"Mailbox export applies to exchange and group workloads, not {key.workload_type}.",
    )


_FINISHED = {
    M365ExportStatus.READY_TO_DOWNLOAD, M365ExportStatus.DOWNLOADED, M365ExportStatus.CANCELED,
    M365ExportStatus.EXPIRED, M365ExportStatus.FAILED, M365ExportStatus.WARNING,
}


def _require_ongoing(activity: M365ExportActivity) -> None:
    """Raise InvalidOperationError if the export has finished, so there is nothing to cancel."""
    if activity.status in _FINISHED:
        raise InvalidOperationError(
            f"The export has already finished with status {activity.status.value}, so it cannot be canceled.",
            resource_type="M365ExportActivity",
            resource_id=activity.activity_id,
        )


_WITHOUT_FILE = {M365ExportStatus.CANCELED, M365ExportStatus.FAILED, M365ExportStatus.EXPIRED}


def _require_file(activity: M365ExportActivity) -> None:
    """Raise InvalidOperationError if the export has ended without a file, or its file is gone."""
    if activity.status in _WITHOUT_FILE:
        raise InvalidOperationError(
            f"The export ended with status {activity.status.value}, so it has no file to download.",
            resource_type="M365ExportActivity",
            resource_id=activity.activity_id,
        )


_LOOKUP_INTERVAL_SECONDS = 3
_LOOKUP_WINDOW_SECONDS = 45

_sleep = asyncio.sleep
"""The wait between two lookups of a started export; tests replace it."""


async def _started_activity_id(
    exports: ExchangeExportCollection | GroupExportCollection, started: M365ExportStartResult
) -> str | None:
    """The id of the activity a start created, or None if it cannot be found.

    An export that is still being prepared is listed with a delay, so it is looked up until it is
    listed or the window has passed.
    """
    waits = 0 if started.ready_to_download else _LOOKUP_WINDOW_SECONDS // _LOOKUP_INTERVAL_SECONDS
    try:
        async with asyncio.timeout(_LOOKUP_WINDOW_SECONDS):
            activity = await exports.get_activity_by_result(started)
            while activity is None and waits:
                waits -= 1
                await _sleep(_LOOKUP_INTERVAL_SECONDS)
                activity = await exports.get_activity_by_result(started)
    except Exception:  # noqa: BLE001 -- the export runs: a failed lookup must not report its start as failed
        return None
    return activity.activity_id if activity is not None else None


@contextmanager
def _empty_mailbox_refused(version_id: str, archive_mailbox: bool) -> Iterator[None]:
    """Report a version without mailbox folders as one that cannot be exported, not as something missing."""
    try:
        yield
    except ResourceNotFoundError as exc:
        if exc.resource_type != "MailboxFolder":
            raise
        raise InvalidOperationError(
            f"The backup version {version_id!r} holds no archive mailbox folders: the mailbox has no archive, or the "
            "archive is empty."
            if archive_mailbox else
            f"The backup version {version_id!r} holds no mailbox folders, so there is nothing to export.",
            resource_type="WorkloadVersion",
            resource_id=version_id,
        ) from exc


async def _find_rule(apm: APMClient, tenant_id: str, rule_uid: str) -> M365AutoBackupRule:
    """Resolve an M365 auto-backup rule by uid within a tenant, or raise ResourceNotFoundError."""
    result = await apm.m365.auto_backup_rules.list(tenant_id)
    rule = next((r for r in result.rules if r.uid == rule_uid), None)
    if rule is None:
        raise ResourceNotFoundError(
            f"Auto-backup rule {rule_uid!r} not found.", resource_type="M365AutoBackupRule", resource_id=rule_uid,
        )
    return rule


def register(registrar: ToolRegistrar) -> None:
    # ── SaaS application lookup tools ─────────────────────────────────────────

    @registrar.tool(description=(
        "List all SaaS applications connected to APM — Microsoft 365 and Google Workspace, M365 tenants "
        f"listed first. Filter by keyword (name, partial match). {LIST_RESULT_SUFFIX}"
    ))
    async def list_saas_applications(
        ctx: Context, keyword: str | None = None, limit: LimitParam = 100, offset: OffsetParam = 0
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await list_result(
            apm.saas.list(keyword=keyword, limit=limit, offset=offset), lambda x: x.to_dict(), offset=offset
        )

    @registrar.tool(description="Get M365 tenant details by tenant_id (see list_saas_applications for valid IDs). protected_data_bytes in the response is always 0; use list_saas_applications for actual usage.")
    async def get_m365_tenant(ctx: Context, tenant_id: str) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await get_result(apm.saas.get_m365_tenant(tenant_id), lambda x: x.to_dict())

    # ── Auto backup rules ─────────────────────────────────────────────────────

    @registrar.tool(description="List M365 auto-backup rules and collaboration service settings for a tenant.")
    async def list_m365_auto_backup_rules(
        ctx: Context,
        *,
        tenant_id: str,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await get_result(apm.m365.auto_backup_rules.list(tenant_id), lambda x: x.to_dict())

    # ── Mailbox export ────────────────────────────────────────────────────────

    @registrar.tool(description=(
        "List the mailbox export activities of an exchange or group workload. status is one of "
        f"{_EXPORT_STATUSES}; downloaded means that the export finished and its file can be fetched until it "
        f"expires, not that someone fetched it. {LIST_RESULT_SUFFIX}"
    ))
    async def list_m365_exports(
        ctx: Context, workload: M365WorkloadKey, limit: LimitParam = 100, offset: OffsetParam = 0,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        exports = _export_collection(apm, workload)
        current = await fetch_m365_workload(apm, workload)
        return await list_result(
            exports.list(current, limit=limit, offset=offset), lambda x: x.to_dict(), offset=offset,
        )

    @registrar.tool("operator", description=(
        "Start a mailbox export of an exchange or group workload for a specific backup version; "
        "archive_mailbox=true exports the archive mailbox instead of the primary one (exchange only). "
        "location_id selects a backup destination when the workload has more than one. Returns activity_id, "
        "which addresses the export in get_m365_export_download_url and cancel_m365_export. If "
        "ready_to_download is false, poll list_m365_exports until the status of that activity is no longer "
        "preparing before getting the URL. activity_id is null if the activity was not found: do not "
        "start the export again. In list_m365_exports its activity is the one whose started_at is "
        "not earlier than this call and whose is_archive_mail and version_timestamp match; if none is listed "
        "yet, list again after some seconds."
    ))
    async def start_m365_export(
        ctx: Context,
        workload: M365WorkloadKey,
        version_id: str,
        archive_mailbox: bool = False,
        export_name: str | None = None,
        location_id: str | None = None,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _start() -> dict[str, Any]:
            exports = _export_collection(apm, workload)
            is_group = workload.workload_type == "group"
            if archive_mailbox and is_group:
                raise InvalidArgumentError(
                    "archive_mailbox",
                    "archive_mailbox applies to exchange workloads only: a group mailbox has no archive.",
                )
            current = await fetch_m365_workload(apm, workload)
            version = await apm.m365.workloads.get_version(current, version_id)
            with _empty_mailbox_refused(version_id, archive_mailbox):
                if is_group:
                    result = await apm.m365.group_export.start(
                        current, version, export_name=export_name, location_id=location_id,
                    )
                else:
                    result = await apm.m365.exchange_export.start(
                        current, version,
                        archive_mailbox=archive_mailbox, export_name=export_name, location_id=location_id,
                    )
            return {**result.to_dict(), "activity_id": await _started_activity_id(exports, result)}

        return await run_audited_tool(
            _start(),
            action="start_m365_export",
            params=audit_params(
                workload=workload, version_id=version_id, location_id=location_id, export_name=export_name,
            ),
        )

    @registrar.tool("operator", description=(
        "Cancel a mailbox export of an exchange or group workload by activity_id. Fails if it has already "
        "finished: only an export with status preparing can be canceled."
    ))
    async def cancel_m365_export(ctx: Context, workload: M365WorkloadKey, activity_id: str) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _cancel() -> dict[str, Any]:
            exports = _export_collection(apm, workload)
            current = await fetch_m365_workload(apm, workload)
            activity = await resolve_export_activity(exports, current, activity_id)
            _require_ongoing(activity)
            await exports.cancel(activity)
            return {"ok": True, "activity_id": activity_id}

        return await run_audited_tool(
            _cancel(),
            action="cancel_m365_export",
            params=audit_params(workload=workload, activity_id=activity_id),
        )

    @registrar.tool("operator", description=(
        "Get the time-limited download URL for a completed mailbox export of an exchange or group "
        "workload. Fails if its status in list_m365_exports is preparing, canceled, failed or expired."
    ))
    async def get_m365_export_download_url(
        ctx: Context, workload: M365WorkloadKey, activity_id: str,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _get() -> dict[str, Any]:
            exports = _export_collection(apm, workload)
            current = await fetch_m365_workload(apm, workload)
            activity = await resolve_export_activity(exports, current, activity_id)
            _require_file(activity)
            return {"url": await exports.get_download_url_by_activity(activity), "activity_id": activity_id}

        return await run_audited_tool(
            _get(),
            action="get_m365_export_download_url",
            params=audit_params(workload=workload, activity_id=activity_id),
        )

    # ── Admin M365 tools ──────────────────────────────────────────────────────

    @registrar.tool("admin", description=(
        "Create an M365 auto-backup rule for a tenant. rule has the shape of a rule in "
        "list_m365_auto_backup_rules; namespace and plan_id are required. The call returns no rule id: find the "
        "new rule's uid with list_m365_auto_backup_rules."
    ))
    async def create_m365_auto_backup_rule(ctx: Context, tenant_id: str, rule: M365AutoBackupRuleInput) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _create() -> dict[str, Any]:
            check_self_id("rule", rule.model_dump(), "tenant_id", tenant_id)
            await apm.m365.auto_backup_rules.create(tenant_id, **rule_arguments(rule))
            return {"ok": True, "tenant_id": tenant_id, "plan_id": rule.plan_id}

        return await run_audited_tool(
            _create(), "create_m365_auto_backup_rule", audit_params(tenant_id=tenant_id, rule=rule),
        )

    @registrar.tool("admin", idempotent=True, description=(
        "Update an M365 auto-backup rule; find its uid with list_m365_auto_backup_rules. rule holds only what "
        "changes: an omitted field keeps its current value, a given group-id list replaces the current one "
        "([] clears it)."
    ))
    async def update_m365_auto_backup_rule(
        ctx: Context, tenant_id: str, rule_uid: _RuleUid, rule: M365AutoBackupRuleChanges
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _update() -> dict[str, Any]:
            given = given_fields("rule", rule)
            current = await _find_rule(apm, tenant_id, rule_uid)
            check_self_id("rule", given, "uid", rule_uid)
            check_self_id("rule", given, "tenant_id", tenant_id)
            check_fixed("rule", "rule", M365AutoBackupRuleInput, given, current.to_dict())
            await apm.m365.auto_backup_rules.update(current, **rule_changes(M365AutoBackupRuleInput, given))
            return {"ok": True, "uid": rule_uid}

        return await run_audited_tool(
            _update(), "update_m365_auto_backup_rule", audit_params(tenant_id=tenant_id, rule_uid=rule_uid, rule=rule),
        )

    @registrar.tool("admin", idempotent=True, description=(
        "Update the collaboration service settings of a tenant. collab_settings has the shape "
        "list_m365_auto_backup_rules returns and holds only what changes: an omitted service, and an omitted "
        "field of a given service, keeps its current value. A service is on when it has plan_id and namespace; "
        'plan_id "" turns it off.'
    ))
    async def update_m365_collab_settings(
        ctx: Context, tenant_id: str, collab_settings: M365CollabSettingsChanges
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _update() -> dict[str, Any]:
            given = given_fields("collab_settings", collab_settings)
            async with unknown_owner_named(lambda: apm.saas.get_m365_tenant(tenant_id)):
                current = (await apm.m365.auto_backup_rules.list(tenant_id)).to_dict()["collab_settings"]
                updated = updated_input("collab_settings", current, given, M365CollabSettingsInput)
                settings = m365_collab_settings(updated, given, current)
                await apm.m365.auto_backup_rules.update_collab_settings(tenant_id, **settings)
            return {"ok": True, "tenant_id": tenant_id}

        return await run_audited_tool(
            _update(), "update_m365_collab_settings",
            audit_params(tenant_id=tenant_id, collab_settings=collab_settings),
        )

    @registrar.tool("admin", destructive=True, description=(
        "Delete an M365 auto-backup rule; find its uid via list_m365_auto_backup_rules. "
        f"{DESTRUCTIVE_PREVIEW_SUFFIX}"
    ))
    async def delete_m365_auto_backup_rule(
        ctx: Context,
        rule_uid: _RuleUid,
        *,
        tenant_id: str,
        confirm: bool = False,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _delete(rule: M365AutoBackupRule) -> dict[str, Any]:
            await apm.m365.auto_backup_rules.delete(rule)
            return {"ok": True, "tenant_id": tenant_id, "rule_uid": rule_uid}

        return await destructive_tool(
            confirm=confirm,
            action="delete_m365_auto_backup_rule",
            warning="This permanently removes the auto-backup rule. Pass confirm=true to proceed.",
            resolve_coro=_find_rule(apm, tenant_id, rule_uid),
            preview_target_fn=lambda r: {"uid": r.uid, "tenant_id": r.tenant_id, "plan_id": r.plan_id},
            execute_fn=_delete,
            params=audit_params(tenant_id=tenant_id, rule_uid=rule_uid, confirm=confirm),
        )
