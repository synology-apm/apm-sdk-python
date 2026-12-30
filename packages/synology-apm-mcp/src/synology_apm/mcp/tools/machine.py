"""Tools for machine workloads only: verification videos, sandboxes, and file-server management."""
from __future__ import annotations

from typing import Annotated, Any

from fastmcp import Context
from fastmcp.utilities.types import Image
from pydantic import ConfigDict, StrictBool, StrictInt, with_config
from typing_extensions import TypedDict  # pydantic needs it on Python < 3.12

from synology_apm.mcp._enums import (
    SandboxAdapterModelLiteral,
    SandboxDiskControllerLiteral,
    SandboxKeyLiteral,
    SandboxMachineTypeLiteral,
    SandboxVideoCardLiteral,
)
from synology_apm.mcp._helpers import JSON_LIST_VALIDATOR, ToolResult, to_enum_list
from synology_apm.mcp._models import FileServerConfigChanges, FileServerConfigInput, MachineWorkloadKey
from synology_apm.mcp._registrar import ToolRegistrar
from synology_apm.mcp._requests import (
    check_fixed,
    file_server_add_request,
    file_server_update_request,
    given_fields,
    updated_input,
)
from synology_apm.mcp._security import audit_params, run_audited_tool
from synology_apm.mcp._workloads import fetch_machine_workload
from synology_apm.sdk import APMClient, InvalidOperationError, MachineWorkload, SandboxKey, WorkloadVersion

_NO_OTHER_KEYS = ConfigDict(extra="forbid")


@with_config(_NO_OTHER_KEYS)
class _SandboxAdapterParam(TypedDict):
    network_id: str
    model: SandboxAdapterModelLiteral
    sriov: StrictBool


@with_config(_NO_OTHER_KEYS)
class _SandboxDiskParam(TypedDict):
    controller: SandboxDiskControllerLiteral
    space_reclamation: StrictBool


@with_config(_NO_OTHER_KEYS)
class _SandboxSettingsParam(TypedDict, total=False):
    """Sandbox settings to change; every key is optional and keeps its default when omitted."""
    location_id: str
    name: str
    cpu_count: StrictInt
    memory_mb: StrictInt
    cpu_compatibility_mode: StrictBool
    hyperv_enlightenments: StrictBool
    video_card: SandboxVideoCardLiteral
    machine_type: SandboxMachineTypeLiteral
    network_adapters: list[_SandboxAdapterParam]
    disks: list[_SandboxDiskParam]


_SANDBOX_VERSION_HINT = (
    "version_id defaults to the latest successful or partially successful version."
)


async def _sandbox_version(
    apm: APMClient, key: MachineWorkloadKey, version_id: str | None,
) -> tuple[MachineWorkload, WorkloadVersion]:
    """The workload and version_id, or its latest version a sandbox can use."""
    workload = await fetch_machine_workload(apm, key)
    if version_id:
        return workload, await apm.machine.workloads.get_version(workload, version_id)
    return workload, await apm.machine.sandboxes.get_latest_version(workload)


def register(registrar: ToolRegistrar) -> None:
    # ── Verification video ────────────────────────────────────────────────────

    @registrar.tool(description=(
        "Get a time-limited download URL for the verification video of a PS/VM workload version. Expect a video "
        "only for a version whose verify_status is success. The tool does not check that: for any other version "
        "the call can fail, and a URL it returns does not mean that there is a video."
    ))
    async def get_machine_verification_video_url(
        ctx: Context, workload: MachineWorkloadKey, version_id: str,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        current = await fetch_machine_workload(apm, workload)
        version = await apm.machine.workloads.get_version(current, version_id)
        url = await apm.machine.workloads.get_verification_video_url(current, version)
        return {"url": url, "workload_id": current.workload_id, "version_id": version.version_id}

    # ── Sandbox (instant restore of a PS/VM version to the built-in sandbox) ──

    @registrar.tool(description=(
        "List the CPU and memory limits and the networks a sandbox of a PS/VM version can use, "
        f"per location it can be restored from (the first is the default). {_SANDBOX_VERSION_HINT}"
    ))
    async def get_machine_sandbox_resources(
        ctx: Context, workload: MachineWorkloadKey, version_id: str | None = None,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        current, version = await _sandbox_version(apm, workload, version_id)
        resources = await apm.machine.sandboxes.get_resources(current, version)
        return {"version_id": version.version_id, **resources.to_dict()}

    @registrar.tool("operator", description=(
        "Start a sandbox: instantly restore a PS/VM version to a new VM on the appliance's built-in "
        f"hypervisor, for a recovery drill. {_SANDBOX_VERSION_HINT} settings holds only the settings to "
        "change; the others keep the defaults of settings.location_id (default: the first location of "
        "get_machine_sandbox_resources, which lists the allowed values). network_adapters and disks "
        "replace the default lists: network_adapters=[] means no network; disks has one entry per "
        "backed-up disk, in order. A setting with an invalid value fails with an error whose field names it (other_field "
        "names the second setting when two settings conflict). "
        "Returns the version used and the final settings; dry_run=true only checks them, but not the appliance's "
        "free memory: only the real start can fail for it. The sandbox is "
        "the workload's restore activity with restore_type instant_sandbox and restore_destination = "
        "settings.name: find it with list_restore_activities (workload = the same key), poll "
        "get_restore_activity (include_logs=false) until status is sandbox_ready, and stop and delete it "
        "with cancel_restore_activity (confirm=true)."
    ))
    async def start_machine_sandbox(
        ctx: Context,
        workload: MachineWorkloadKey,
        version_id: str | None = None,
        settings: _SandboxSettingsParam | None = None,
        dry_run: bool = False,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]
        changes: dict[str, Any] = dict(settings or {})

        async def _start() -> dict[str, Any]:
            current, version = await _sandbox_version(apm, workload, version_id)
            defaults = await apm.machine.sandboxes.get_default_settings(
                current, version, location_id=changes.get("location_id"),
            )
            final = defaults.with_changes(changes)
            if dry_run:
                await apm.machine.sandboxes.validate_settings(current, version, final)
            else:
                await apm.machine.sandboxes.start(current, version, final)
            return {"version_id": version.version_id, "settings": final.to_dict()}

        if dry_run:
            return await _start()
        params = audit_params(workload=workload, version_id=version_id, settings=settings)
        return await run_audited_tool(_start(), "start_machine_sandbox", params)

    @registrar.tool("operator", description=(
        "Get a link that opens a sandbox's console (web VNC) in a browser; the sandbox is powered on first "
        "if needed, and each call adds an entry to its activity log. activity_id "
        "is the sandbox's restore activity, whose status must be sandbox_ready. The link opens on the "
        "backup server that runs the sandbox, so the browser must reach the link's host. "
        "The link works ONCE and needs no sign-in: open it in a browser tool immediately, never show it in "
        "chat, logs, or files, and request a new one for every open. "
        "To only check the screen, use get_machine_sandbox_screenshot instead."
    ))
    async def get_machine_sandbox_console_link(ctx: Context, activity_id: str) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _get() -> dict[str, Any]:
            activity = await apm.activities.restore.get(activity_id, include_logs=False)
            return {"url": await apm.machine.sandboxes.get_console_link(activity)}

        return await run_audited_tool(_get(), "get_machine_sandbox_console_link", audit_params(activity_id=activity_id))

    @registrar.tool("operator", description=(
        "Get an image of a sandbox's current screen, for example to check that the restored OS booted "
        "(a login screen or desktop means it did; the OS can still be booting after sandbox_ready). "
        "activity_id is the sandbox's restore activity, whose status must be sandbox_ready. Can be called "
        "repeatedly; the sandbox is powered on first if needed, and usually only the "
        "first call for a sandbox adds an entry to its activity log. The image can show anything on the "
        "guest's screen: treat it as sensitive. Optional keys are pressed first, in order, and the image is taken "
        "delay_seconds later (default 2, max 60; only with keys): 'shift' wakes a blanked screen, 'enter' "
        "starts the default boot entry, 'ctrl_alt_delete' opens a Windows sign-in screen (it can also "
        "restart a guest showing a text console). Without keys, no input is sent to the guest."
    ))
    async def get_machine_sandbox_screenshot(
        ctx: Context,
        activity_id: str,
        keys: Annotated[list[SandboxKeyLiteral], JSON_LIST_VALIDATOR] | None = None,
        delay_seconds: float | None = None,
    ) -> Image:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _get() -> Image:
            activity = await apm.activities.restore.get(activity_id, include_logs=False)
            png = await apm.machine.sandboxes.get_screenshot(
                activity, keys=to_enum_list(SandboxKey, keys) or [], delay_seconds=delay_seconds,
            )
            return Image(data=png, format="png")

        return await run_audited_tool(_get(), "get_machine_sandbox_screenshot", audit_params(activity_id=activity_id))

    # ── File servers ──────────────────────────────────────────────────────────

    @registrar.tool("admin", description=(
        "Add a file server workload to the backup server with this namespace, under protection plan plan_id. "
        "fs_config has the shape of fs_config in get_workload, plus login_password; host_ip, server_type, "
        "login_user and login_password are required. Fails if a file server at this host_ip is already in the "
        "same plan on the same backup server. The connection to the file server is not tested. "
        "trigger_backup=true starts a backup once it is added. The call returns no workload id: find the workload "
        "with list_machine_workloads."
    ))
    async def add_machine_file_server(
        ctx: Context, namespace: str, plan_id: str, fs_config: FileServerConfigInput, trigger_backup: bool = False,
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _add() -> dict[str, Any]:
            request = file_server_add_request(fs_config, namespace, plan_id, trigger_backup)
            await apm.machine.workloads.add_file_server(request)
            return {"ok": True}

        return await run_audited_tool(
            _add(), "add_machine_file_server",
            audit_params(namespace=namespace, plan_id=plan_id, fs_config=fs_config),
        )

    @registrar.tool("admin", idempotent=True, description=(
        "Update the connection settings or backup scope of a file server workload. fs_config holds only what "
        "changes: an omitted field keeps its current value, selectors is replaced whole when given, and an "
        "omitted login_password keeps the stored one. Fails if the workload is not a file server, or if the new "
        "host_ip is already used by another file server in the same plan. The connection to the file server is not "
        "tested."
    ))
    async def update_machine_file_server(
        ctx: Context, workload: MachineWorkloadKey, fs_config: FileServerConfigChanges
    ) -> ToolResult:
        apm: APMClient = ctx.lifespan_context["apm"]

        async def _update() -> dict[str, Any]:
            given = given_fields("fs_config", fs_config)
            file_server = await fetch_machine_workload(apm, workload)
            if file_server.fs_config is None:
                raise InvalidOperationError(
                    f"Workload {file_server.name!r} is not a file server.",
                    resource_type="MachineWorkload", resource_id=file_server.workload_id,
                )
            current = file_server.fs_config.to_dict()
            check_fixed("fs_config", "file server", FileServerConfigInput, given, current)
            request = file_server_update_request(updated_input("fs_config", current, given, FileServerConfigInput))
            await apm.machine.workloads.update_file_server(file_server, request)
            return {"ok": True, "workload": workload.model_dump(mode="json")}

        return await run_audited_tool(
            _update(), "update_machine_file_server", audit_params(workload=workload, fs_config=fs_config),
        )
