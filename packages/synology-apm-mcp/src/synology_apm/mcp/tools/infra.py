"""Infrastructure tools: site info, backup servers, remote storage, hypervisors."""
from __future__ import annotations

import asyncio
import dataclasses
from typing import Annotated, Any

from fastmcp import Context
from pydantic import Field

from synology_apm.mcp._enums import (
    BackupServerTypeLiteral,
    ServerStatusLiteral,
)
from synology_apm.mcp._helpers import (
    JSON_LIST_VALIDATOR,
    LIST_RESULT_SUFFIX,
    LimitParam,
    OffsetParam,
    ServerIdParam,
    ToolResult,
    get_result,
    list_result,
    to_enum_list,
)
from synology_apm.mcp._models import Id, RemoteStorageChanges, RemoteStorageInput
from synology_apm.mcp._registrar import ToolRegistrar
from synology_apm.mcp._requests import check_self_id, given_fields, storage_add_request, storage_update_request
from synology_apm.mcp._security import DESTRUCTIVE_PREVIEW_SUFFIX, audit_params, destructive_tool, run_audited_tool
from synology_apm.sdk import APMClient, BackupServerType, RemoteStorage, ServerStatus, TieringPlan


async def _change_backup_server_tiering_plan(
    apm: APMClient,
    server_id: str,
    tiering_plan_id: str | None,
) -> dict[str, Any]:
    plan: TieringPlan | None
    if tiering_plan_id is not None:
        server, plan = await asyncio.gather(
            apm.backup_servers.get(server_id),
            apm.tiering_plans.get(tiering_plan_id),
        )
    else:
        server = await apm.backup_servers.get(server_id)
        plan = None
    await apm.backup_servers.change_tiering_plan(server, plan)
    return {"ok": True, "backup_server_id": server.backup_server_id, "tiering_plan_id": plan.plan_id if plan else None}


async def _add_remote_storage(apm: APMClient, storage: RemoteStorageInput) -> dict[str, Any]:
    request = storage_add_request(storage)
    if storage.unmanaged_retirement_plan_id:
        plan = await apm.retirement_plans.get(storage.unmanaged_retirement_plan_id)
        request = dataclasses.replace(request, unmanaged_retirement_plan=plan)
    return (await apm.remote_storages.add(request)).to_dict()


async def _update_remote_storage(
    apm: APMClient, storage_id: str, changes: RemoteStorageChanges
) -> dict[str, Any]:
    given = given_fields("storage", changes)
    storage = await apm.remote_storages.get(storage_id)
    check_self_id("storage", given, "storage_id", storage_id)
    return (await apm.remote_storages.update(storage, storage_update_request(storage, given))).to_dict()


# ── Tool registration ─────────────────────────────────────────────────────────

def register(registrar: ToolRegistrar) -> None:
    @registrar.tool(description="Get APM site overview: site UUID, external address, management servers, storage usage, and workload counts by type.")
    async def get_site_info(ctx: Context) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await get_result(apm.get_site_info(), lambda x: x.to_dict())

    @registrar.tool(description=(
        f"List backup servers. keyword matches the name. {LIST_RESULT_SUFFIX}"
    ))
    async def list_backup_servers(
        ctx: Context,
        keyword: str | None = None,
        status: Annotated[list[ServerStatusLiteral], JSON_LIST_VALIDATOR] | None = None,
        server_type: Annotated[list[BackupServerTypeLiteral], JSON_LIST_VALIDATOR] | None = None,
        limit: LimitParam = 100,
        offset: OffsetParam = 0,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await list_result(
            apm.backup_servers.list(
                keyword=keyword,
                status_filter=to_enum_list(ServerStatus, status),
                type_filter=to_enum_list(BackupServerType, server_type),
                limit=limit,
                offset=offset,
            ),
            lambda x: x.to_dict(),
            offset=offset,
        )

    @registrar.tool(description="Get a single backup server by ID. Use list_backup_servers (optionally with keyword) to find the ID.")
    async def get_backup_server(
        ctx: Context,
        server_id: ServerIdParam,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await get_result(apm.backup_servers.get(server_id), lambda x: x.to_dict())

    @registrar.tool(description=f"List all remote storage destinations. {LIST_RESULT_SUFFIX}")
    async def list_remote_storages(ctx: Context) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await list_result(apm.remote_storages.list(), lambda x: x.to_dict())

    @registrar.tool(description="Get a single remote storage destination by ID. Use list_remote_storages to find the ID.")
    async def get_remote_storage(
        ctx: Context,
        storage_id: str,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await get_result(apm.remote_storages.get(storage_id), lambda x: x.to_dict())

    @registrar.tool(description=f"List all registered hypervisors (vSphere, Hyper-V, Nutanix, Proxmox, AWS, Azure). {LIST_RESULT_SUFFIX}")
    async def list_hypervisors(ctx: Context) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await list_result(apm.hypervisors.list(), lambda x: x.to_dict())

    @registrar.tool(description="Get a single hypervisor by ID. Use list_hypervisors to find the ID.")
    async def get_hypervisor(
        ctx: Context,
        hypervisor_id: str,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await get_result(apm.hypervisors.get(hypervisor_id), lambda x: x.to_dict())

    @registrar.tool("admin", description="Assign or remove a tiering plan for a backup server. Fails if the backup server is not DP-type. Pass tiering_plan_id=null to remove the current tiering plan.")
    async def change_backup_server_tiering_plan(
        ctx: Context,
        server_id: ServerIdParam,
        tiering_plan_id: Annotated[
            Id | None, Field(description="The plan_id of a plan in list_tiering_plans, or null for none."),
        ],
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await run_audited_tool(
            _change_backup_server_tiering_plan(apm, server_id, tiering_plan_id),
            action="change_backup_server_tiering_plan",
            params=audit_params(server_id=server_id, tiering_plan_id=tiering_plan_id),
        )

    @registrar.tool("admin", description=(
        "Add a remote storage destination. storage has the shape get_remote_storage returns, plus write-only "
        "credentials. Each field says which storage types use it: give every credential, client_id, endpoint, "
        "vault_name and account_name that applies to the type; a field that does not is rejected. Adding a vault that "
        "holds catalogs this APM does not manage fails without unmanaged_retirement_plan_id. "
        "Returns {storage, encryption_key, relink_warning}: storage is what "
        "get_remote_storage returns; encryption_key is null unless APM issued one, which it does when "
        "encryption is enabled, and cannot be read again later; relink_warning is null unless relinking "
        "catalogs failed although the storage was added."
    ))
    async def add_remote_storage(ctx: Context, storage: RemoteStorageInput) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await run_audited_tool(
            _add_remote_storage(apm, storage), "add_remote_storage", audit_params(storage=storage),
        )

    @registrar.tool("admin", idempotent=True, description=(
        "Update the credentials and endpoint of a remote storage by ID. storage holds only what changes, except "
        "the credentials, which cannot be read back and are given on every call: access_key and secret_key, or "
        "for azure_blob types tenant_id and client_secret. trust_self_signed cannot be read back either and is "
        "given on every call for s3_compatible and active_protect_vault. An omitted endpoint or client_id keeps "
        "its current value. A field that is fixed or that the storage's type does not use is accepted only with its current "
        "value, so a result of get_remote_storage can be sent back with these added."
    ))
    async def update_remote_storage(ctx: Context, storage_id: str, storage: RemoteStorageChanges) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        return await run_audited_tool(
            _update_remote_storage(apm, storage_id, storage),
            "update_remote_storage",
            audit_params(storage_id=storage_id, storage=storage),
        )

    @registrar.tool("admin", destructive=True, description=(
        "Remove a remote storage destination and all associated data by ID. Fails if the storage is "
        f"referenced by active plans. {DESTRUCTIVE_PREVIEW_SUFFIX}"
    ))
    async def delete_remote_storage(
        ctx: Context,
        storage_id: str,
        confirm: bool = False,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _delete(storage: RemoteStorage) -> dict[str, Any]:
            await apm.remote_storages.delete(storage)
            return {"ok": True, "storage_id": storage_id}

        return await destructive_tool(
            confirm=confirm,
            action="delete_remote_storage",
            warning="This permanently removes the remote storage destination and all associated backup data. Pass confirm=true to proceed.",
            resolve_coro=apm.remote_storages.get(storage_id),
            preview_target_fn=lambda s: {"name": s.name, "storage_id": s.storage_id, "storage_type": s.storage_type.value},
            execute_fn=_delete,
            params=audit_params(storage_id=storage_id, confirm=confirm),
        )
