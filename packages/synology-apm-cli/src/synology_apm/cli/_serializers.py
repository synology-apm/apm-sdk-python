"""CLI serializers — the JSON/YAML form of the resources where it differs from the SDK's to_dict()."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Protocol, TypeVar

from synology_apm.cli._display import fmt_datetime_iso, fmt_schedule_frequency, fmt_schedule_label
from synology_apm.sdk import (
    APMActivityLog,
    BackupActivity,
    BackupCopyPolicy,
    ConnectionLog,
    DriveLog,
    GWSWorkload,
    M365ExportActivity,
    M365Workload,
    MachineTaskSchedule,
    MachineWorkload,
    ProtectionPlan,
    ProtectionPlanPolicy,
    ProtectionRetentionPolicy,
    RestoreActivity,
    SystemLog,
    VersionLocation,
    Workload,
    WorkloadVersion,
)


class _Serializable(Protocol):
    def to_dict(self) -> dict[str, Any]: ...


T = TypeVar("T", bound=_Serializable)


def _dict_function(
    additions: Mapping[str, Callable[[T], Any]], *, removed: tuple[str, ...] = ()
) -> Callable[[T], dict[str, Any]]:
    """The function that makes the JSON/YAML-safe dict of an item: its to_dict() with changes.

    Args:
        additions: Getters of the values the CLI adds. The value of a key that to_dict() has already
                   takes its place; the other keys follow at the end, in the order given.
        removed:   Keys of to_dict() to leave out.
    """
    def to_dict(item: T) -> dict[str, Any]:
        d = item.to_dict()
        for key in removed:
            del d[key]
        for key, get in additions.items():
            d[key] = get(item)
        return d

    return to_dict


# ── Workloads ─────────────────────────────────────────────────────────────

_WORKLOAD_ADDITIONS: Mapping[str, Callable[[Workload], Any]] = {
    "plan_name": lambda wl: wl.plan.name,
    "plan_id": lambda wl: wl.plan.plan_id,
    "last_backup_at": lambda wl: fmt_datetime_iso(wl.last_backup_at),
}
_SAAS_WORKLOAD_ADDITIONS: Mapping[str, Callable[[M365Workload | GWSWorkload], Any]] = {
    **_WORKLOAD_ADDITIONS,
    "info_label": lambda wl: wl.info.label if wl.info else None,
}

workload_to_dict: Callable[[MachineWorkload], dict[str, Any]] = _dict_function(
    _WORKLOAD_ADDITIONS, removed=("plan",),
)
saas_workload_to_dict = _dict_function(_SAAS_WORKLOAD_ADDITIONS, removed=("plan",))


# ── Plans ─────────────────────────────────────────────────────────────────

def _retention_to_dict(retention: ProtectionRetentionPolicy) -> dict[str, Any]:
    d = retention.to_dict()
    d["type"] = d.pop("retention_type")
    return d


def _task_schedule_to_dict(sched: MachineTaskSchedule | None) -> dict[str, Any] | None:
    if sched is None or (sched.time_schedule is None and sched.event_trigger is None):
        return None
    return sched.to_dict()


_policy_to_dict: Callable[[ProtectionPlanPolicy], dict[str, Any]] = _dict_function({
    "retention": lambda policy: _retention_to_dict(policy.retention),
    "schedule_label": fmt_schedule_label,
})
_backup_copy_policy_to_dict: Callable[[BackupCopyPolicy], dict[str, Any]] = _dict_function({
    "retention": lambda policy: _retention_to_dict(policy.retention),
    "schedule_label": lambda policy: fmt_schedule_frequency(policy.schedule.frequency),
})
_plan_to_dict: Callable[[ProtectionPlan], dict[str, Any]] = _dict_function({
    "policy": lambda plan: _policy_to_dict(plan.policy) if plan.policy else None,
    "backup_copy_policy": lambda plan: (
        _backup_copy_policy_to_dict(plan.backup_copy_policy) if plan.backup_copy_policy else None
    ),
    "tasks": lambda plan: (
        [{**task.to_dict(), "schedule": _task_schedule_to_dict(task.schedule)} for task in plan.tasks]
        if plan.tasks is not None else None
    ),
})


def protection_plan_to_dict(plan: ProtectionPlan) -> dict[str, Any]:
    """Serialize a ProtectionPlan to a JSON/YAML-safe dict."""
    # always populated for plans fetched via the plans/machine.plans/m365.plans collection
    assert plan.policy is not None
    assert plan.workload_count is not None
    return _plan_to_dict(plan)


# ── Versions and activities ───────────────────────────────────────────────

def _location_to_dict(location: VersionLocation) -> dict[str, Any]:
    d = location.to_dict()
    info = d.pop("location_info")
    return {**d, **info}


version_to_dict: Callable[[WorkloadVersion], dict[str, Any]] = _dict_function({
    "created_at": lambda v: fmt_datetime_iso(v.created_at),
    "locations": lambda v: [_location_to_dict(location) for location in v.locations],
})


def version_detail_to_dict(v: WorkloadVersion, act: BackupActivity) -> dict[str, Any]:
    """Serialize a WorkloadVersion + its backup activity into a single JSON-safe dict."""
    return {**version_to_dict(v), "activity": activity_to_dict(act)}


_ACTIVITY_ADDITIONS: Mapping[str, Callable[[BackupActivity | RestoreActivity], Any]] = {
    "activity_type": lambda act: "backup" if isinstance(act, BackupActivity) else "restore",
    "started_at": lambda act: fmt_datetime_iso(act.started_at),
    "finished_at": lambda act: fmt_datetime_iso(act.finished_at),
    "log_entries": lambda act: (
        [{**entry.to_dict(), "timestamp": fmt_datetime_iso(entry.timestamp)} for entry in act.log_entries]
        if act.log_entries is not None else None
    ),
}


def _destination_inventory(act: RestoreActivity) -> dict[str, Any] | None:
    if act.destination_inventory is None:
        return None
    d = act.destination_inventory.to_dict()
    return {key: d[key] for key in ("hostname", "address", "host_type")}


_backup_activity_to_dict: Callable[[BackupActivity], dict[str, Any]] = _dict_function(_ACTIVITY_ADDITIONS)
_restore_activity_to_dict: Callable[[RestoreActivity], dict[str, Any]] = _dict_function({
    **_ACTIVITY_ADDITIONS,
    "version_timestamp": lambda act: fmt_datetime_iso(act.version_timestamp),
    "destination_inventory": _destination_inventory,
})

# Left out when they are None: they do not apply to the activity, or are not set.
_OPTIONAL_ACTIVITY_KEYS = (
    "backup_scope", "verify_status", "log_entries",
    "restore_type", "restore_destination", "operator", "version_timestamp", "restore_from_info",
    "destination_path", "destination_inventory",
)
_PROCESSED_COUNT_KEYS = ("processed_success_count", "processed_warning_count", "processed_error_count")


def activity_to_dict(act: BackupActivity | RestoreActivity) -> dict[str, Any]:
    """Serialize a BackupActivity or RestoreActivity to a JSON-safe dict.

    Local time; fields not applicable to this activity's type, or left unset, are omitted
    rather than shown as null (e.g. a BackupActivity never has a restore_type key).
    """
    d = _backup_activity_to_dict(act) if isinstance(act, BackupActivity) else _restore_activity_to_dict(act)
    omitted = {key for key in _OPTIONAL_ACTIVITY_KEYS if d.get(key) is None}
    if act.processed_success_count is None:
        omitted.update(_PROCESSED_COUNT_KEYS)
    return {key: value for key, value in d.items() if key not in omitted}


m365_export_activity_to_dict: Callable[[M365ExportActivity], dict[str, Any]] = _dict_function(
    {
        "item": lambda a: a.source_name,
        "started_at": lambda a: fmt_datetime_iso(a.started_at),
        "finished_at": lambda a: fmt_datetime_iso(a.finished_at),
        "version_timestamp": lambda a: fmt_datetime_iso(a.version_timestamp),
    },
    removed=("source_name",),
)


# ── Server logs ───────────────────────────────────────────────────────────

_LOG_ADDITIONS: Mapping[str, Callable[[APMActivityLog | DriveLog | ConnectionLog | SystemLog], Any]] = {
    "timestamp": lambda e: fmt_datetime_iso(e.timestamp),
}

log_to_dict = _dict_function(_LOG_ADDITIONS)
"""For the drive, connection and system logs."""

activity_log_to_dict: Callable[[APMActivityLog], dict[str, Any]] = _dict_function(
    {**_LOG_ADDITIONS, "type": lambda e: e.log_type.value if e.log_type else None}, removed=("log_type",),
)
