"""Response parsers and enum codecs for backup/restore activity collections.

Private module backing collections/activities.py; converts raw activity API response
objects into SDK models. The codecs defined here also give the collection classes the filter
and workload type values their list() and cancel() requests send.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from .._codec import EnumCodec, FallbackEnumCodec
from ..enums import (
    ActivityWorkloadType,
    BackupActivityStatus,
    BackupScope,
    GWSWorkloadType,
    M365WorkloadType,
    MachineWorkloadType,
    RestoreActivityStatus,
    RestoreType,
    VerifyStatus,
    WorkloadCategory,
)
from ..models.activity import ActivityLogEntry, BackupActivity, RestoreActivity
from ..models.hypervisor import Hypervisor
from ..models.location import LocationInfo
from ._copy_status import _parse_verify_status_core
from ._fields import _parse_int_or_none, _parse_ts_optional, _parse_ts_or_now
from .hypervisors import _HOST_TYPE_CODEC
from .logs import _LOG_LEVEL_CODEC

_BACKUP_SCOPE_CODEC = EnumCodec({
    "ENTIRE_DEVICE_WITH_EXT_DRIVES": BackupScope.ENTIRE_DEVICE_WITH_EXT_DRIVES,
    "ENTIRE_DEVICE":                 BackupScope.ENTIRE_DEVICE,
    "VOLUME":                        BackupScope.VOLUME,
    "FILE":                          BackupScope.FILE,
})

_BACKUP_STATUS_CODEC = FallbackEnumCodec({
    "QUEUING":           BackupActivityStatus.QUEUING,
    "BACKUPING":         BackupActivityStatus.BACKING_UP,
    "CANCELING":         BackupActivityStatus.CANCELING,
    "SUCCESS":           BackupActivityStatus.SUCCESS,
    "FAILED":            BackupActivityStatus.FAILED,
    "ERROR":             BackupActivityStatus.FAILED,
    "UNKNOWN":           BackupActivityStatus.FAILED,
    "WARNING":           BackupActivityStatus.PARTIAL,
    "CANCELED":          BackupActivityStatus.CANCELED,
    "NOT_BACKED_UP_YET": BackupActivityStatus.QUEUING,
}, filters={
    # The backupStatus filter takes no "FAILED".
    BackupActivityStatus.FAILED: ("ERROR", "UNKNOWN"),
}, fallback=BackupActivityStatus.BACKING_UP)

_RESTORE_STATUS_CODEC = FallbackEnumCodec({
    "PREPARING":           RestoreActivityStatus.PREPARING,
    "RESTORING":           RestoreActivityStatus.RESTORING,
    "CANCELING":           RestoreActivityStatus.CANCELING,
    "READY_FOR_MIGRATE":   RestoreActivityStatus.READY_FOR_MIGRATE,
    "MIGRATE_VM_MANUALLY": RestoreActivityStatus.MIGRATE_VM_MANUALLY,
    "MIGRATING":           RestoreActivityStatus.MIGRATING,
    "SUCCESS":             RestoreActivityStatus.SUCCESS,
    "FAILED":              RestoreActivityStatus.FAILED,
    "ERROR":               RestoreActivityStatus.FAILED,
    "DEVICE_MISSING":      RestoreActivityStatus.FAILED,
    "MIGRATE_FAILED":      RestoreActivityStatus.FAILED,
    "WARNING":             RestoreActivityStatus.PARTIAL,
    "PARTIAL_SUCCESS":     RestoreActivityStatus.PARTIAL,
    "CANCELED":            RestoreActivityStatus.CANCELED,
}, filters={
    # The restoreStatus filter takes no "ERROR".
    RestoreActivityStatus.FAILED: ("FAILED", "DEVICE_MISSING", "MIGRATE_FAILED"),
}, aliases={
    # Told apart from READY_FOR_MIGRATE by the restore type; see _parse_restore_activity().
    RestoreActivityStatus.SANDBOX_READY: "READY_FOR_MIGRATE",
}, fallback=RestoreActivityStatus.RESTORING)

_RESTORE_TYPE_CODEC = FallbackEnumCodec({
    "FILE_LEVEL_RESTORE":         RestoreType.FILE_LEVEL,
    "FULL_RESTORE":               RestoreType.FULL,
    "RESTORE_SYSTEM_VOLUME":      RestoreType.SYSTEM_VOLUME,
    "RESTORE_CUSTOMIZED_VOLUME":  RestoreType.CUSTOMIZED_VOLUME,
    "VM_FULL_RESTORE":            RestoreType.VM_FULL,
    "INSTANT_RESTORE_AEM":        RestoreType.INSTANT_SANDBOX,
    "INSTANT_RESTORE_VMWARE":     RestoreType.INSTANT_VMWARE,
    "INSTANT_RESTORE_HYPERV":     RestoreType.INSTANT_HYPERV,
    "ORACLE_DATABASE_RESTORE":    RestoreType.ORACLE_DATABASE,
    "MSSQL_DATABASE_RESTORE":     RestoreType.MSSQL_DATABASE,
    "INSTANT_RESTORE_NUTANIX":    RestoreType.INSTANT_NUTANIX,
    "INSTANT_RESTORE_PROXMOX":    RestoreType.INSTANT_PROXMOX,
}, fallback=RestoreType.UNKNOWN)


def _restore_type_filter(
    status: list[RestoreActivityStatus] | None,
    restore_types: list[RestoreType] | None,
) -> tuple[list[str], list[str]]:
    """Map RestoreActivityCollection.list()'s status and restore_types filters to
    (restoreStatus, restoreType) values.

    Rule and rationale: BEHAVIOR_REFERENCE.md, "RestoreActivityCollection.list() status and
    restore_types filters".

    Raises:
        ValueError: A filter combination that the single restoreType filter cannot express,
            or RestoreType.UNKNOWN in restore_types.
    """
    requested = list(dict.fromkeys(status or []))
    status_api = list(dict.fromkeys(api for s in requested for api in _RESTORE_STATUS_CODEC.filter_values(s)))
    if RestoreType.UNKNOWN in (restore_types or []):
        raise ValueError("restore_types: unknown is not a restore type that can be filtered on.")
    type_api = list(dict.fromkeys(
        api for t in restore_types or [] for api in _RESTORE_TYPE_CODEC.filter_values(t)
    ))
    if (
        RestoreActivityStatus.SANDBOX_READY not in requested
        or RestoreActivityStatus.READY_FOR_MIGRATE in requested
    ):
        return status_api, type_api
    sandbox_api = _RESTORE_TYPE_CODEC.encode(RestoreType.INSTANT_SANDBOX)
    if restore_types is None:
        if len(requested) > 1:
            raise ValueError(
                "sandbox_ready can only be combined with ready_for_migrate in one status filter, "
                "unless restore_types is [instant_sandbox]."
            )
        return status_api, [sandbox_api]
    if type_api != [sandbox_api]:
        raise ValueError(
            "sandbox_ready matches only instant_sandbox restores: restore_types must then be "
            "[instant_sandbox], or include ready_for_migrate in the status filter."
        )
    return status_api, type_api


# The backup activity list filters by workload sub-type through two params: categoryService
# for devices, saasServiceType for M365 and GWS.
_CATEGORY_SERVICE_CODEC = EnumCodec({
    "MACHINE_PC": MachineWorkloadType.PC,
    "MACHINE_PS": MachineWorkloadType.PS,
    "MACHINE_VM": MachineWorkloadType.VM,
    "MACHINE_FS": MachineWorkloadType.FS,
})

_M365_SAAS_SERVICE_CODEC = EnumCodec({
    "M365_USER_EXCHANGE":  M365WorkloadType.EXCHANGE,
    "M365_USER_DRIVE":     M365WorkloadType.ONEDRIVE,
    "M365_USER_CHAT":      M365WorkloadType.CHAT,
    "M365_SITE":           M365WorkloadType.SHAREPOINT,
    "M365_TEAMS":          M365WorkloadType.TEAMS,
    "M365_GROUP_EXCHANGE": M365WorkloadType.GROUP,
})

_GWS_SAAS_SERVICE_CODEC = EnumCodec({
    "GW_DRIVE":      GWSWorkloadType.DRIVE,
    "GW_MAIL":       GWSWorkloadType.MAIL,
    "GW_CONTACT":    GWSWorkloadType.CONTACT,
    "GW_CALENDAR":   GWSWorkloadType.CALENDAR,
    "GW_TEAM_DRIVE": GWSWorkloadType.SHARED_DRIVE,
})

# spec.workloadType of an activity, and workloadType of a restore cancel request.
_ACTIVITY_WORKLOAD_TYPE_CODEC = FallbackEnumCodec({
    "MACHINE_PC":         ActivityWorkloadType.MACHINE_PC,
    "MACHINE_PS":         ActivityWorkloadType.MACHINE_PS,
    "MACHINE_VM":         ActivityWorkloadType.MACHINE_VM,
    "MACHINE_FS":         ActivityWorkloadType.MACHINE_FS,
    "MACHINE_CLOUDVM":    ActivityWorkloadType.MACHINE_CLOUDVM,
    "APPLICATION_M365":   ActivityWorkloadType.M365,
    "APPLICATION_GW":     ActivityWorkloadType.GWS,
    "APPLICATION_ORACLE": ActivityWorkloadType.ORACLE,
    "APPLICATION_MSSQL":  ActivityWorkloadType.MSSQL,
}, fallback=ActivityWorkloadType.UNKNOWN)

# ActivityWorkloadType → WorkloadCategory
_ACTIVITY_TYPE_TO_CATEGORY: dict[ActivityWorkloadType, WorkloadCategory] = {
    ActivityWorkloadType.MACHINE_PC:      WorkloadCategory.MACHINE,
    ActivityWorkloadType.MACHINE_PS:      WorkloadCategory.MACHINE,
    ActivityWorkloadType.MACHINE_VM:      WorkloadCategory.MACHINE,
    ActivityWorkloadType.MACHINE_FS:      WorkloadCategory.MACHINE,
    ActivityWorkloadType.MACHINE_CLOUDVM: WorkloadCategory.MACHINE,
    ActivityWorkloadType.M365:            WorkloadCategory.M365,
    ActivityWorkloadType.GWS:             WorkloadCategory.GWS,
    ActivityWorkloadType.ORACLE:          WorkloadCategory.MACHINE,
    ActivityWorkloadType.MSSQL:           WorkloadCategory.MACHINE,
    ActivityWorkloadType.UNKNOWN:         WorkloadCategory.MACHINE,
}

# Subtypes whose activities track per-item processed counts (FS, M365, and GWS)
_ITEM_BASED_SUBTYPES: frozenset[ActivityWorkloadType] = frozenset({
    ActivityWorkloadType.MACHINE_FS,
    ActivityWorkloadType.M365,
    ActivityWorkloadType.GWS,
})

# Subtypes that support backup verification (PS and VM only)
_VERIFY_SUPPORTED_SUBTYPES: frozenset[ActivityWorkloadType] = frozenset({
    ActivityWorkloadType.MACHINE_PS,
    ActivityWorkloadType.MACHINE_VM,
})

def _parse_data_sizes(status: dict[str, Any]) -> tuple[int | None, int | None]:
    """Parse changeDataSize / dedupedDataSize. "-1" becomes None; 0 and positive values are kept as-is."""
    return (
        _parse_int_or_none(status.get("changeDataSize")),
        _parse_int_or_none(status.get("dedupedDataSize")),
    )


def _parse_log_entries(raw_logs: list[dict[str, Any]]) -> tuple[ActivityLogEntry, ...]:
    entries = []
    for log in raw_logs:
        dt = _parse_ts_or_now(log.get("timestamp"))
        level = _LOG_LEVEL_CODEC.decode(log.get("level"))
        entries.append(ActivityLogEntry(timestamp=dt, level=level, message=log.get("description") or ""))
    return tuple(entries)


def _parse_restore_from_info(raw: dict[str, Any] | None) -> LocationInfo | None:
    """Build a LocationInfo from spec.restoreFromInfo.

    Returns None when raw is missing or empty. `identifier` is always ""
    -- restoreFromInfo has no namespace/uid equivalent.
    """
    if not raw:
        return None
    return LocationInfo(
        is_remote_storage=(raw.get("destinationType") or "APPLIANCE") != "APPLIANCE",
        identifier="",
        name=raw.get("hostname") or "",
        endpoint=raw.get("address") or "",
        vault=raw.get("containerName") or None,
    )


def _parse_destination_inventory(machine_info: dict[str, Any] | None) -> Hypervisor | None:
    """Build a Hypervisor from spec.machineInfo.additionalInfo (a JSON-encoded string).

    Only hostname, address, and host_type are populated (from inventory_name,
    inventory_addr, inventory_type via the existing _HOST_TYPE_CODEC); the
    remaining Hypervisor fields have no equivalent in additionalInfo and are
    left empty/zero. Returns None when machineInfo/additionalInfo is missing,
    not valid JSON, or inventory_name is empty.
    """
    if not machine_info:
        return None
    raw_info = machine_info.get("additionalInfo")
    if not raw_info:
        return None
    try:
        info = json.loads(raw_info)
    except (TypeError, ValueError):
        return None
    if not isinstance(info, dict):
        return None
    name = info.get("inventory_name") or ""
    if not name:
        return None
    return Hypervisor(
        hypervisor_id="",
        hostname=name,
        address=info.get("inventory_addr") or "",
        host_type=_HOST_TYPE_CODEC.decode(info.get("inventory_type")),
        account="",
        description="",
        port=0,
        version="",
    )


def _parse_activity_common(raw: dict[str, Any]) -> dict[str, Any]:
    """Parse the constructor fields shared by backup and restore activities."""
    spec: dict[str, Any] = raw.get("spec") or {}
    status_raw: dict[str, Any] = raw.get("status") or {}

    subtype = _ACTIVITY_WORKLOAD_TYPE_CODEC.decode(spec.get("workloadType"))
    workload_ref = spec.get("workload") or {}

    processed_success_count = processed_warning_count = processed_error_count = None
    if subtype in _ITEM_BASED_SUBTYPES:
        processed_success_count = int(status_raw.get("processedSuccessCount") or 0)
        processed_warning_count = int(status_raw.get("processedWarningCount") or 0)
        processed_error_count   = int(status_raw.get("processedErrorCount") or 0)

    return {
        "activity_id": raw.get("uid") or "",
        "workload_id": workload_ref.get("uid") or "",
        "workload_name": spec.get("workloadName") or "",
        "category": _ACTIVITY_TYPE_TO_CATEGORY[subtype],
        "workload_type": subtype,
        "namespace": raw.get("namespace") or "",
        "plan_name": spec.get("planName") or "",
        "started_at": _parse_ts_or_now(status_raw.get("startTime")),
        "finished_at": _parse_ts_optional(status_raw.get("endTime")),
        "progress": int(status_raw.get("progress") or 0),
        "processed_success_count": processed_success_count,
        "processed_warning_count": processed_warning_count,
        "processed_error_count": processed_error_count,
        "workload_namespace": workload_ref.get("namespace") or "",
    }


def _parse_restore_activity(raw: dict[str, Any]) -> RestoreActivity:
    """Convert a restore activity object from an API response to the SDK RestoreActivity model."""
    spec: dict[str, Any] = raw.get("spec") or {}
    status_raw: dict[str, Any] = raw.get("status") or {}
    common = _parse_activity_common(raw)

    # Restore API does not return durationTime; compute from start/end if available.
    duration_raw = status_raw.get("durationTime")
    finished_at: datetime | None = common["finished_at"]
    # Not routed through _parse_int_or_none(): that helper's "-1" sentinel doesn't apply here,
    # and this keeps only positive values rather than mapping a sentinel to None.
    if duration_raw not in (None, ""):
        _d = int(duration_raw)
        duration_seconds: int | None = _d if _d > 0 else None
    elif finished_at is not None:
        delta = int(finished_at.timestamp()) - int(common["started_at"].timestamp())
        duration_seconds = delta if delta > 0 else None
    else:
        duration_seconds = None

    status = _RESTORE_STATUS_CODEC.decode(status_raw.get("restoreStatus"))
    raw_restore_type = spec.get("restoreType")
    restore_type = _RESTORE_TYPE_CODEC.decode(raw_restore_type) if raw_restore_type else None
    sandbox_vm_id: str | None = None
    if restore_type == RestoreType.INSTANT_SANDBOX:
        sandbox_vm_id = (spec.get("machineInfo") or {}).get("vmmGuestId") or None
        if status == RestoreActivityStatus.READY_FOR_MIGRATE:
            status = RestoreActivityStatus.SANDBOX_READY

    return RestoreActivity(
        **common,
        execution_id=spec.get("executionId") or "",
        status=status,
        duration_seconds=duration_seconds,
        data_transferred_bytes=_parse_int_or_none(status_raw.get("transferredSize")),
        restore_type=restore_type,
        restore_destination=spec.get("destination"),
        operator=spec.get("operator"),
        version_timestamp=_parse_ts_optional(spec.get("versionTimestamp")),
        restore_from_info=_parse_restore_from_info(spec.get("restoreFromInfo")),
        destination_path=spec.get("destinationPath") or None,
        destination_inventory=_parse_destination_inventory(spec.get("machineInfo")),
        sandbox_vm_id=sandbox_vm_id,
    )


def _parse_backup_activity(raw: dict[str, Any]) -> BackupActivity:
    """Convert an activity object from an API response to the SDK BackupActivity model."""
    status_raw: dict[str, Any] = raw.get("status") or {}
    common = _parse_activity_common(raw)

    _duration_int = int(status_raw.get("durationTime") or 0)
    duration_seconds = _duration_int if _duration_int > 0 else None

    data_change, data_deduped = _parse_data_sizes(status_raw)

    machine_status_info: dict[str, Any] | None = status_raw.get("machineStatusInfo")
    verify_status: VerifyStatus | None = None
    if machine_status_info is not None:
        subtype: ActivityWorkloadType = common["workload_type"]
        verify_status = _parse_verify_status_core(
            machine_status_info.get("verifyStatus"), verify_supported=subtype in _VERIFY_SUPPORTED_SUBTYPES
        )

    return BackupActivity(
        **common,
        execution_id=status_raw.get("executionId") or "",
        status=_BACKUP_STATUS_CODEC.decode(status_raw.get("backupStatus")),
        duration_seconds=duration_seconds,
        data_transferred_bytes=_parse_int_or_none(status_raw.get("transferredDataSize")),
        verify_status=verify_status,
        data_change_bytes=data_change,
        data_deduped_bytes=data_deduped,
    )
