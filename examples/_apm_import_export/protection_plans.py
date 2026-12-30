"""Protection plans: machine workloads, Microsoft 365 and Google Workspace."""
from __future__ import annotations

import asyncio
import sys
from collections.abc import Awaitable, Callable
from typing import Any

from _common import fmt_compact_duration, paginate, parse_compact_duration

from synology_apm.sdk import (
    APMClient,
    APMError,
    BackupCopyConfig,
    BackupServer,
    DbActionOnError,
    EventTriggerConfig,
    GFSRetention,
    GWSPlanCreateRequest,
    M365PlanCreateRequest,
    MachineBackupWindow,
    MachineDbConfig,
    MachineOsType,
    MachinePcConfig,
    MachinePlanCreateRequest,
    MachinePsConfig,
    MachineTaskConfig,
    MachineTaskSchedule,
    MachineTaskScope,
    MachineVmConfig,
    MachineWorkloadType,
    MssqlLogSetting,
    OracleLogSetting,
    ProtectionPlan,
    ProtectionRetentionPolicy,
    ProtectionSchedule,
    RemoteStorage,
    RetentionType,
    ScheduleFrequency,
    WeekDay,
)

from .document import Section, write_commented_entries
from .kind import ExportContext, ImportContext
from .matching import is_uuid
from .plans import PlanEntry, PlanKind, StorageNotFoundError, format_time, parse_time

_DESCRIPTION = (
    "Protection plans — machine workloads (VM, PC, PS, FS, database), Microsoft 365, and Google Workspace.",
    "  ref_key                         — stable in-YAML alias; referenced by plan_ref in file_servers",
    "                                      below. Assign any unique name; rename freely.",
    "  name_or_id                      — plan display name or UUID.",
    "                                      If a UUID is given, only an exact UUID match is used;",
    "                                      UUID not found on this server is an error.",
    "                                      If a display name is given, a case-insensitive name match",
    "                                      is used; no match triggers plan creation.",
    '  type                            — "machine" | "m365" | "gws".',
    "  description                     — optional description.",
    "  is_immutable                    — true to prevent manual deletion of backup data.",
    "  retention                       — retention policy:",
    "                                      type: keep_all | keep_days | keep_versions | keep_advanced",
    "                                      days / versions / gfs depending on type.",
    "  schedule                        — backup frequency: frequency, start_time (HH:MM), weekdays list.",
    "  run_schedule_by_controller_time — true to use the management server's local clock.",
    "  backup_copy                     — optional secondary copy config; null to disable.",
    "                                      destination_type: appliance | remote_storage",
    "                                      destination_ref: ref_key from the ref table above.",
    "  vm_config / pc_config / ps_config / db_config",
    "                                  — workload-type-specific settings (machine only; null if unused).",
    "  backup_window                   — optional allowed-hours window (machine only).",
    "  tasks                           — per-workload-type task list with scope and optional schedule",
    "                                      (machine only).",
)

_WEEKDAY_NAMES: dict[WeekDay, str] = {
    WeekDay.SUNDAY: "sunday", WeekDay.MONDAY: "monday",
    WeekDay.TUESDAY: "tuesday", WeekDay.WEDNESDAY: "wednesday",
    WeekDay.THURSDAY: "thursday", WeekDay.FRIDAY: "friday",
    WeekDay.SATURDAY: "saturday",
}
_NAME_TO_WEEKDAY: dict[str, WeekDay] = {v: k for k, v in _WEEKDAY_NAMES.items()}

_BACKUP_COPY_FREQUENCIES = (ScheduleFrequency.AFTER_BACKUP, ScheduleFrequency.DAILY, ScheduleFrequency.WEEKLY)


# ── Export ───────────────────────────────────────────────────────────────────


def serialize_retention(r: ProtectionRetentionPolicy) -> dict[str, Any]:
    d: dict[str, Any] = {"type": r.retention_type.value}
    if r.retention_type == RetentionType.KEEP_DAYS and r.days is not None:
        d["days"] = r.days
    elif r.retention_type == RetentionType.KEEP_VERSIONS and r.versions is not None:
        d["versions"] = r.versions
    elif r.retention_type == RetentionType.KEEP_ADVANCED and r.gfs is not None:
        d["days"] = r.days
        d["versions"] = r.versions
        d["gfs"] = {
            "daily_versions": r.gfs.daily_versions,
            "weekly_versions": r.gfs.weekly_versions,
            "monthly_versions": r.gfs.monthly_versions,
            "yearly_versions": r.gfs.yearly_versions,
        }
    return d


def serialize_schedule(s: ProtectionSchedule) -> dict[str, Any]:
    return {
        "frequency": s.frequency.value,
        "start_time": format_time(s.start_time),
        "weekdays": [_WEEKDAY_NAMES[w] for w in s.weekdays],
    }


def serialize_task_schedule(s: MachineTaskSchedule) -> dict[str, Any]:
    d: dict[str, Any] = {
        "time_schedule": serialize_schedule(s.time_schedule) if s.time_schedule is not None else None,
        "event_trigger": {
            "on_sign_out": s.event_trigger.on_sign_out,
            "on_lock": s.event_trigger.on_lock,
            "on_startup": s.event_trigger.on_startup,
            "min_interval": fmt_compact_duration(s.event_trigger.min_interval),
        } if s.event_trigger is not None else None,
    }
    return d


def serialize_task(t: MachineTaskConfig) -> dict[str, Any]:
    return {
        "workload_type": t.workload_type.value,
        "os_type": t.os_type.value,
        "scope": t.scope.value if t.scope is not None else None,
        "custom_volumes": list(t.custom_volumes),
        "include_external_drives": t.include_external_drives,
        "include_boot_partition": t.include_boot_partition,
        "use_main_schedule": t.use_main_schedule,
        "schedule": serialize_task_schedule(t.schedule) if t.schedule is not None else None,
    }


def serialize_protection_plan(
    plan: ProtectionPlan,
    bs_ref_keys: dict[str, str],
    rs_ref_keys: dict[str, str],
    ref_key: str,
) -> dict[str, Any]:
    plan_type = plan.category.value
    policy = plan.policy
    if policy is not None:
        retention_d = serialize_retention(policy.retention)
        schedule_d = (
            serialize_schedule(policy.schedule) if policy.schedule is not None
            else {"frequency": ScheduleFrequency.MANUAL.value, "start_time": None, "weekdays": []}
        )
    else:
        retention_d = {"type": RetentionType.KEEP_ALL.value}
        schedule_d = {"frequency": ScheduleFrequency.MANUAL.value, "start_time": None, "weekdays": []}

    bcp = plan.backup_copy_policy
    backup_copy_d: dict[str, Any] | None = None
    if bcp is not None:
        loc = bcp.destination
        dest_ref = rs_ref_keys.get(loc.name, loc.name) if loc.is_remote_storage else bs_ref_keys.get(loc.name, loc.name)
        backup_copy_d = {
            "destination_type": "remote_storage" if loc.is_remote_storage else "appliance",
            "destination_ref": dest_ref,
            "retention": serialize_retention(bcp.retention),
            "schedule": serialize_schedule(bcp.schedule),
        }

    d: dict[str, Any] = {
        "ref_key": ref_key,
        "name_or_id": plan.name,
        "type": plan_type,
        "description": plan.description,
        "is_immutable": plan.is_immutable,
        "retention": retention_d,
        "schedule": schedule_d,
        "run_schedule_by_controller_time": plan.run_schedule_by_controller_time,
        "backup_copy": backup_copy_d,
    }

    if plan_type == "machine":
        d["vm_config"] = {
            "enable_app_aware_bkp": plan.vm_config.enable_app_aware_bkp,
            "enable_verification": plan.vm_config.enable_verification,
            "verification_video_duration_seconds": plan.vm_config.verification_video_duration_seconds,
            "enable_datastore_usage_detection": plan.vm_config.enable_datastore_usage_detection,
            "datastore_min_free_space_percent": plan.vm_config.datastore_min_free_space_percent,
        } if plan.vm_config is not None else None
        d["pc_config"] = {
            "shutdown_after_backup": plan.pc_config.shutdown_after_backup,
            "wake_for_backup": plan.pc_config.wake_for_backup,
            "prevent_sleep_during_backup": plan.pc_config.prevent_sleep_during_backup,
        } if plan.pc_config is not None else None
        d["ps_config"] = {
            "enable_app_aware_bkp": plan.ps_config.enable_app_aware_bkp,
            "enable_verification": plan.ps_config.enable_verification,
            "verification_video_duration_seconds": plan.ps_config.verification_video_duration_seconds,
            "shutdown_after_backup": plan.ps_config.shutdown_after_backup,
            "wake_for_backup": plan.ps_config.wake_for_backup,
            "prevent_sleep_during_backup": plan.ps_config.prevent_sleep_during_backup,
        } if plan.ps_config is not None else None
        d["db_config"] = {
            "action_on_error": plan.db_config.action_on_error.value,
            "mssql_log_setting": plan.db_config.mssql_log_setting.value,
            "oracle_log_setting": plan.db_config.oracle_log_setting.value,
        } if plan.db_config is not None else None
        bw = plan.backup_window
        d["backup_window"] = {
            "enabled": bw.enabled,
            "allowed_hours": {
                _WEEKDAY_NAMES[wd]: sorted(hours)
                for wd, hours in bw.allowed_hours.items()
            },
        } if bw is not None else None
        d["tasks"] = [serialize_task(t) for t in plan.tasks] if plan.tasks else None

    d["_comment"] = f"name_or_id: {plan.plan_id}"
    return d


async def fetch_plan_details(
    stubs: list[ProtectionPlan],
    limit: asyncio.Semaphore,
    getter: Callable[[str], Awaitable[ProtectionPlan]],
) -> list[ProtectionPlan]:
    """Fetch full plan details concurrently via *getter*; drop plans whose fetch fails."""
    async def get_one(plan: ProtectionPlan) -> ProtectionPlan | None:
        try:
            async with limit:
                return await getter(plan.plan_id)
        except APMError as e:
            print(f"  Warning: failed to fetch details for plan {plan.name!r}: {e}", file=sys.stderr)
            return None

    results = await asyncio.gather(*[get_one(p) for p in stubs])
    return [r for r in results if r is not None]


# ── Import ───────────────────────────────────────────────────────────────────


def parse_retention(d: dict[str, Any]) -> ProtectionRetentionPolicy:
    rtype = RetentionType(d["type"])
    if rtype == RetentionType.KEEP_DAYS:
        return ProtectionRetentionPolicy(rtype, days=int(d.get("days", 30)))
    if rtype == RetentionType.KEEP_VERSIONS:
        return ProtectionRetentionPolicy(rtype, versions=int(d.get("versions", 5)))
    if rtype == RetentionType.KEEP_ADVANCED:
        gfs_d = d.get("gfs") or {}
        return ProtectionRetentionPolicy(
            rtype,
            days=int(d["days"]) if d.get("days") is not None else None,
            versions=int(d["versions"]) if d.get("versions") is not None else None,
            gfs=GFSRetention(
                daily_versions=int(gfs_d.get("daily_versions", 7)),
                weekly_versions=int(gfs_d.get("weekly_versions", 4)),
                monthly_versions=int(gfs_d.get("monthly_versions", 12)),
                yearly_versions=int(gfs_d.get("yearly_versions", 3)),
            ),
        )
    return ProtectionRetentionPolicy(rtype)


def parse_schedule(d: dict[str, Any]) -> ProtectionSchedule:
    return ProtectionSchedule(
        frequency=ScheduleFrequency(d["frequency"]),
        start_time=parse_time(d.get("start_time")),
        weekdays=tuple(_NAME_TO_WEEKDAY[w] for w in (d.get("weekdays") or [])),
    )


def parse_task_schedule(d: dict[str, Any]) -> MachineTaskSchedule:
    ts_d = d.get("time_schedule")
    time_schedule = parse_schedule(ts_d) if ts_d is not None else None
    et_d = d.get("event_trigger")
    event_trigger: EventTriggerConfig | None = None
    if et_d is not None:
        event_trigger = EventTriggerConfig(
            on_sign_out=bool(et_d["on_sign_out"]),
            on_lock=bool(et_d["on_lock"]),
            on_startup=bool(et_d["on_startup"]),
            min_interval=parse_compact_duration(str(et_d.get("min_interval", "1h"))),
        )
    return MachineTaskSchedule(time_schedule=time_schedule, event_trigger=event_trigger)


def resolve_backup_copy(
    bc_d: dict[str, Any],
    backup_servers_by_ref: dict[str, BackupServer],
    remote_storages_by_ref: dict[str, RemoteStorage],
    plan_name: str,
) -> BackupCopyConfig:
    retention = parse_retention(bc_d["retention"])
    schedule = parse_schedule(bc_d["schedule"])
    if schedule.frequency not in _BACKUP_COPY_FREQUENCIES:
        # An existing plan may have such a schedule, but none can be created or updated with it.
        raise ValueError(
            f"Backup Copy schedule {schedule.frequency.value!r} cannot be imported; "
            "set it to after_backup, daily or weekly"
        )
    dest_type = str(bc_d.get("destination_type", ""))
    dest_ref = str(bc_d.get("destination_ref") or "")
    dest: BackupServer | RemoteStorage
    if dest_type == "appliance":
        server = backup_servers_by_ref.get(dest_ref)
        if server is None:
            raise ValueError(
                f"backup_copy destination not found for plan {plan_name!r} "
                f"(appliance ref={dest_ref!r})"
            )
        dest = server
    elif dest_type == "remote_storage":
        storage = remote_storages_by_ref.get(dest_ref)
        if storage is None:
            raise StorageNotFoundError(
                f"backup_copy destination not found for plan {plan_name!r} "
                f"(remote_storage ref={dest_ref!r})",
                dest_ref,
            )
        dest = storage
    else:
        raise ValueError(
            f"unknown backup_copy destination_type {dest_type!r} for plan {plan_name!r}"
        )
    return BackupCopyConfig(
        destination=dest,
        retention=retention,
        schedule=schedule,
    )


def parse_protection_request(
    d: dict[str, Any],
    backup_servers_by_ref: dict[str, BackupServer],
    remote_storages_by_ref: dict[str, RemoteStorage],
) -> MachinePlanCreateRequest | M365PlanCreateRequest | GWSPlanCreateRequest:
    name = str(d["name_or_id"])
    plan_type = str(d.get("type", "machine")).lower()
    if plan_type not in ("machine", "m365", "gws"):
        raise ValueError(f"Unknown protection plan type {plan_type!r}; expected 'machine', 'm365', or 'gws'.")
    retention = parse_retention(d["retention"])
    schedule = parse_schedule(d["schedule"])
    description = str(d.get("description", ""))
    is_immutable = bool(d.get("is_immutable", False))
    run_ctrl = bool(d.get("run_schedule_by_controller_time", False))

    bc_d = d.get("backup_copy")
    backup_copy = (
        resolve_backup_copy(bc_d, backup_servers_by_ref, remote_storages_by_ref, name)
        if bc_d else None
    )

    if plan_type in ("m365", "gws"):
        cls = M365PlanCreateRequest if plan_type == "m365" else GWSPlanCreateRequest
        return cls(
            name=name, retention=retention, schedule=schedule,
            description=description, is_immutable=is_immutable,
            backup_copy=backup_copy, run_schedule_by_controller_time=run_ctrl,
        )

    vm_d = d.get("vm_config")
    vm_config = MachineVmConfig(
        enable_app_aware_bkp=bool(vm_d.get("enable_app_aware_bkp", True)),
        enable_verification=bool(vm_d.get("enable_verification", False)),
        verification_video_duration_seconds=int(vm_d.get("verification_video_duration_seconds", 120)),
        enable_datastore_usage_detection=bool(vm_d.get("enable_datastore_usage_detection", False)),
        datastore_min_free_space_percent=int(vm_d.get("datastore_min_free_space_percent", 10)),
    ) if vm_d is not None else None

    pc_d = d.get("pc_config")
    pc_config = MachinePcConfig(
        shutdown_after_backup=bool(pc_d.get("shutdown_after_backup", False)),
        wake_for_backup=bool(pc_d.get("wake_for_backup", False)),
        prevent_sleep_during_backup=bool(pc_d.get("prevent_sleep_during_backup", False)),
    ) if pc_d is not None else None

    ps_d = d.get("ps_config")
    ps_config = MachinePsConfig(
        enable_app_aware_bkp=bool(ps_d.get("enable_app_aware_bkp", True)),
        enable_verification=bool(ps_d.get("enable_verification", False)),
        verification_video_duration_seconds=int(ps_d.get("verification_video_duration_seconds", 120)),
        shutdown_after_backup=bool(ps_d.get("shutdown_after_backup", False)),
        wake_for_backup=bool(ps_d.get("wake_for_backup", False)),
        prevent_sleep_during_backup=bool(ps_d.get("prevent_sleep_during_backup", False)),
    ) if ps_d is not None else None

    db_d = d.get("db_config")
    db_config = MachineDbConfig(
        action_on_error=DbActionOnError(db_d.get("action_on_error", "continue")),
        mssql_log_setting=MssqlLogSetting(db_d.get("mssql_log_setting", "do_not_truncate")),
        oracle_log_setting=OracleLogSetting(db_d.get("oracle_log_setting", "do_not_delete")),
    ) if db_d is not None else None

    bw_d = d.get("backup_window")
    backup_window = MachineBackupWindow(
        enabled=bool(bw_d.get("enabled", True)),
        allowed_hours={
            _NAME_TO_WEEKDAY[wd]: frozenset(int(h) for h in hrs)
            for wd, hrs in (bw_d.get("allowed_hours") or {}).items()
        },
    ) if bw_d is not None else None

    tasks_list: list[dict[str, Any]] | None = d.get("tasks")
    tasks: tuple[MachineTaskConfig, ...] | None = None
    if tasks_list is not None:
        tasks = tuple(
            MachineTaskConfig(
                workload_type=MachineWorkloadType(t["workload_type"]),
                os_type=MachineOsType(t["os_type"]),
                scope=MachineTaskScope(t["scope"]) if t.get("scope") is not None else None,
                custom_volumes=tuple(str(v) for v in (t.get("custom_volumes") or [])),
                include_external_drives=bool(t.get("include_external_drives", False)),
                include_boot_partition=bool(t.get("include_boot_partition", True)),
                use_main_schedule=bool(t.get("use_main_schedule", True)),
                schedule=parse_task_schedule(t["schedule"]) if t.get("schedule") is not None else None,
            )
            for t in tasks_list
        )

    return MachinePlanCreateRequest(
        name=name, retention=retention, schedule=schedule,
        description=description, is_immutable=is_immutable,
        vm_config=vm_config, pc_config=pc_config, ps_config=ps_config,
        db_config=db_config, backup_window=backup_window, tasks=tasks,
        backup_copy=backup_copy, run_schedule_by_controller_time=run_ctrl,
    )


def plan_names_by_ref(entries: list[dict[str, Any]], plans: list[ProtectionPlan]) -> dict[str, str]:
    """Map the ref_key of each protection_plans entry to the name of its plan.

    A name_or_id that is a UUID stands for the target's plan with that ID; the entry is left out
    when there is none, so that whatever refers to it is reported.
    """
    names_by_id = {plan.plan_id: plan.name for plan in plans}
    names: dict[str, str] = {}
    for entry in entries:
        ref_key = str(entry.get("ref_key", ""))
        name_or_id = str(entry.get("name_or_id", ""))
        name = names_by_id.get(name_or_id) if is_uuid(name_or_id) else name_or_id
        if ref_key and name:
            names[ref_key] = name
    return names


class ProtectionPlans(PlanKind):
    option = "protection-plan"
    uses_backup_servers = True
    section = "protection_plans"
    uuid_noun = "protection plan"

    def __init__(self) -> None:
        super().__init__()
        self._plans: list[ProtectionPlan] = []

    async def fetch(self, ctx: ExportContext) -> None:
        async def fetch_category(label: str, collection: Any) -> list[ProtectionPlan]:
            stubs, _ = await paginate(lambda limit, offset: collection.list(limit=limit, offset=offset))
            plans = await fetch_plan_details(stubs, ctx.limit, collection.get)
            print(f"  {label} protection plans: {len(plans)} found.", file=sys.stderr)
            return plans

        machine, m365, gws = await asyncio.gather(
            fetch_category("Machine", ctx.apm.machine.plans),
            fetch_category("M365", ctx.apm.m365.plans),
            fetch_category("GWS", ctx.apm.gws.plans),
        )
        self._plans = machine + m365 + gws

    async def export(self, ctx: ExportContext) -> list[Section]:
        ctx.plan_refs = {plan.plan_id: f"plan-{i}" for i, plan in enumerate(self._plans, 1)}
        return [Section(
            name=self.section,
            description=_DESCRIPTION,
            entries=[
                serialize_protection_plan(p, ctx.server_refs, ctx.storage_refs, ctx.plan_refs[p.plan_id])
                for p in self._plans
            ],
            counted_as="protection",
            write=write_commented_entries,
        )]

    def entry_name(self, raw: dict[str, Any]) -> str:
        return str(raw.get("name_or_id", ""))

    def entry_type(self, raw: dict[str, Any]) -> str:
        return str(raw.get("type", "machine")).lower()

    def parse_request(self, ctx: ImportContext, raw: dict[str, Any]) -> Any:
        return parse_protection_request(raw, ctx.servers_by_ref, ctx.storages_by_ref)

    def collection(self, apm: APMClient, entry: PlanEntry) -> Any:
        collections: dict[str, Any] = {
            "machine": apm.machine.plans, "m365": apm.m365.plans, "gws": apm.gws.plans,
        }
        return collections[entry.plan_type]

    async def find_existing(self, ctx: ImportContext, entry: PlanEntry) -> str | None:
        """Look the plan up in the index, and refuse to turn it into another type of plan."""
        if is_uuid(entry.name):
            plan = next((p for p in ctx.index.plans if p.plan_id == entry.name), None)
        else:
            name = entry.name.lower()
            plan = next((p for p in ctx.index.plans if p.name.lower() == name), None)
        if plan is None:
            return None
        if is_uuid(entry.name):
            entry.resolved_name = plan.name
        if entry.parse_error is None:
            immutable = entry.raw.get("is_immutable", False)
            if plan.category.value != entry.plan_type:
                entry.parse_error = (
                    f"type conflict: YAML declares type={entry.plan_type!r} "
                    f"but the existing plan is type={plan.category.value!r}"
                )
            elif immutable != plan.is_immutable:
                entry.parse_error = (
                    f"immutability conflict: YAML declares is_immutable={immutable} "
                    f"but the existing plan has is_immutable={plan.is_immutable}"
                )
        return plan.plan_id

    def created(self, ctx: ImportContext, entry: PlanEntry, plan: ProtectionPlan) -> None:
        # The auto-backup rules applied after the plans may name this one.
        ctx.plan_ids[entry.plan_type][entry.name] = plan.plan_id
