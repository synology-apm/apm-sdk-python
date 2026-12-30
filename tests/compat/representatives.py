"""Representative instances of every SDK class that has a ``to_dict()``.

``representative_models()`` names one or more instances of each class. Together the instances of a
class give every one of its fields a value other than its default, and cover the states its output
or the CLI's rendering depends on. All values are fixed, so that what is rendered from them is too.
"""
from __future__ import annotations

import dataclasses
from collections.abc import Iterable
from datetime import UTC, datetime, time, timedelta
from typing import Any

from synology_apm.sdk import (
    Activity,
    ActivityLogEntry,
    ActivityWorkloadType,
    APIError,
    APMActivityLog,
    APMActivityLogType,
    APMError,
    AuthenticationError,
    BackupActivity,
    BackupActivityStatus,
    BackupCopyPolicy,
    BackupScope,
    BackupServerDisconnectedError,
    BackupServerRole,
    BackupServerType,
    ConnectionLog,
    ConnectionTimeoutError,
    CopyReason,
    DbActionOnError,
    DriveLog,
    DuplicateWorkloadError,
    EventTriggerConfig,
    FileServerConfig,
    FileServerPathSelector,
    FileServerType,
    GFSRetention,
    GWSAutoBackupRule,
    GWSAutoBackupRuleListResult,
    GWSSharedDriveInfo,
    GWSSharedDriveSetting,
    GWSUserInfo,
    GWSWorkload,
    GWSWorkloadType,
    HypervisorType,
    InvalidOperationError,
    LocationInfo,
    LogLevel,
    M365AutoBackupRule,
    M365AutoBackupRuleListResult,
    M365CollabServiceSetting,
    M365ExportActivity,
    M365ExportStartResult,
    M365ExportStatus,
    M365GroupInfo,
    M365SiteInfo,
    M365TeamInfo,
    M365UserInfo,
    M365Workload,
    M365WorkloadType,
    MachineBackupWindow,
    MachineDbConfig,
    MachineOsType,
    MachinePcConfig,
    MachinePsConfig,
    MachineTaskConfig,
    MachineTaskSchedule,
    MachineTaskScope,
    MachineVmConfig,
    MachineWorkload,
    MachineWorkloadType,
    MssqlLogSetting,
    NotManagementServerError,
    NotSupportedError,
    OracleLogSetting,
    OTPIncorrectError,
    OTPRequiredError,
    PermissionDeniedError,
    PlanBackupCopyStatus,
    PlanInUseError,
    PlanNameConflictError,
    ProtectionPlan,
    ProtectionPlanPolicy,
    ProtectionRetentionPolicy,
    ProtectionSchedule,
    RemoteStorageAddResult,
    RemoteStorageAuthenticationError,
    RemoteStorageConflictError,
    RemoteStorageEncryptionMismatchError,
    RemoteStorageInUseError,
    RemoteStorageStatus,
    RemoteStorageType,
    RemoteStorageUnmanagedCatalogError,
    ResourceNotFoundError,
    ResourceNotReadyError,
    RestoreActivity,
    RestoreActivityStatus,
    RestoreType,
    RetentionType,
    RetirementPlan,
    RetirementRetentionPolicy,
    SaasApplication,
    SandboxAdapterModel,
    SandboxDisk,
    SandboxDiskController,
    SandboxMachineType,
    SandboxNetworkAdapter,
    SandboxSettingsError,
    SandboxVideoCard,
    SandboxVncEndpoint,
    ScheduleFrequency,
    ServerStatus,
    SiteInfo,
    SiteStorageStats,
    SystemLog,
    TieringPlan,
    TieringStatus,
    VerifyStatus,
    VersionCopyStatus,
    VersionLocation,
    VersionStatus,
    WeekDay,
    Workload,
    WorkloadCategory,
    WorkloadStatType,
    WorkloadStatus,
    WorkloadTypeStat,
    WorkloadUsageSummary,
    WorkloadVersion,
)
from tests.unit.factories import (
    make_backup_server,
    make_exchange_workload,
    make_gmail_workload,
    make_gws_domain_info,
    make_hypervisor,
    make_m365_tenant_info,
    make_remote_storage,
    make_retirement_plan,
)
from tests.unit.sandbox_builders import (
    make_sandbox_activity,
    make_sandbox_location,
    make_sandbox_resources,
    make_sandbox_settings,
)

Instances = dict[str, Any]
"""The instances of one class, by a name that says what is particular about each."""

GIB = 1024**3


def uuid(number: int) -> str:
    return f"123e4567-e89b-12d3-a456-4266141740{number:02d}"


def at(hour: int, minute: int = 0, second: int = 0, microsecond: int = 0, *, day: int = 21) -> datetime:
    """A time in April 2026 (UTC)."""
    return datetime(2026, 4, day, hour, minute, second, microsecond, tzinfo=UTC)


# ── Locations ─────────────────────────────────────────────────────────────────

APPLIANCE = LocationInfo(
    is_remote_storage=False, identifier=uuid(1), name="apm-server-01", endpoint="192.0.2.1", vault=None,
)
VAULT = LocationInfo(
    is_remote_storage=True, identifier=uuid(2), name="DSM-Storage", endpoint="192.0.2.20:8444", vault="MyVault",
)

# ── Plans ─────────────────────────────────────────────────────────────────────

GFS = GFSRetention(daily_versions=7, weekly_versions=4, monthly_versions=12, yearly_versions=1)

RETENTIONS: dict[str, ProtectionRetentionPolicy] = {
    "all": ProtectionRetentionPolicy(RetentionType.KEEP_ALL),
    "days": ProtectionRetentionPolicy(RetentionType.KEEP_DAYS, days=30),
    "one day": ProtectionRetentionPolicy(RetentionType.KEEP_DAYS, days=1),
    "versions": ProtectionRetentionPolicy(RetentionType.KEEP_VERSIONS, versions=10),
    "advanced": ProtectionRetentionPolicy(RetentionType.KEEP_ADVANCED, days=14, versions=3, gfs=GFS),
    "none": ProtectionRetentionPolicy(RetentionType.NONE),
}

SCHEDULES: dict[str, ProtectionSchedule] = {
    "weekly": ProtectionSchedule(
        ScheduleFrequency.WEEKLY, time(22, 5), weekdays=(WeekDay.SATURDAY, WeekDay.SUNDAY, WeekDay.WEDNESDAY),
    ),
    "daily": ProtectionSchedule(ScheduleFrequency.DAILY, time(2, 0)),
    "hourly": ProtectionSchedule(ScheduleFrequency.HOURLY, time(0, 15)),
    "manual": ProtectionSchedule(ScheduleFrequency.MANUAL, None),
    "after backup": ProtectionSchedule(ScheduleFrequency.AFTER_BACKUP, None),
    "every weekday": ProtectionSchedule(ScheduleFrequency.WEEKLY, time(6, 30), weekdays=tuple(WeekDay)),
}

EVENT_TRIGGERS: dict[str, EventTriggerConfig] = {
    "every event": EventTriggerConfig(
        on_sign_out=True, on_lock=True, on_startup=True, min_interval=timedelta(hours=2, minutes=30),
    ),
    "one event": EventTriggerConfig(on_lock=True, min_interval=timedelta(minutes=45)),
    "default interval": EventTriggerConfig(on_startup=True),
}

TASK_SCHEDULES: dict[str, MachineTaskSchedule] = {
    "both": MachineTaskSchedule(time_schedule=SCHEDULES["weekly"], event_trigger=EVENT_TRIGGERS["every event"]),
    "events only": MachineTaskSchedule(event_trigger=EVENT_TRIGGERS["one event"]),
    "time only": MachineTaskSchedule(time_schedule=SCHEDULES["hourly"]),
    "on demand": MachineTaskSchedule(),
}

TASKS: dict[str, MachineTaskConfig] = {
    "custom volumes": MachineTaskConfig(
        MachineWorkloadType.PC, MachineOsType.WINDOWS, scope=MachineTaskScope.CUSTOM_VOLUME,
        custom_volumes=("C:", "Volume_1"), use_main_schedule=False, schedule=TASK_SCHEDULES["both"],
    ),
    "custom volume without boot partition": MachineTaskConfig(
        MachineWorkloadType.PC, MachineOsType.MAC, scope=MachineTaskScope.CUSTOM_VOLUME,
        custom_volumes=("$System_Volume",), include_boot_partition=False,
        use_main_schedule=False, schedule=TASK_SCHEDULES["events only"],
    ),
    "entire machine with external drives": MachineTaskConfig(
        MachineWorkloadType.PS, MachineOsType.WINDOWS, scope=MachineTaskScope.ENTIRE_MACHINE,
        include_external_drives=True, use_main_schedule=False, schedule=TASK_SCHEDULES["time only"],
    ),
    "system volume": MachineTaskConfig(
        MachineWorkloadType.PS, MachineOsType.LINUX, scope=MachineTaskScope.SYSTEM_VOLUME,
        use_main_schedule=False, schedule=TASK_SCHEDULES["on demand"],
    ),
    "entire machine": MachineTaskConfig(
        MachineWorkloadType.PC, MachineOsType.MAC, scope=MachineTaskScope.ENTIRE_MACHINE,
        use_main_schedule=False, schedule=MachineTaskSchedule(event_trigger=EVENT_TRIGGERS["default interval"]),
    ),
    "no scope": MachineTaskConfig(MachineWorkloadType.VM, MachineOsType.NONE),
    "file server": MachineTaskConfig(MachineWorkloadType.FS, MachineOsType.NONE),
}

BACKUP_WINDOWS: dict[str, MachineBackupWindow] = {
    "restricted": MachineBackupWindow(
        enabled=True,
        allowed_hours={
            WeekDay.SUNDAY: frozenset(range(24)),
            WeekDay.FRIDAY: frozenset({22, 23, 0, 1, 2, 12}),
            WeekDay.MONDAY: frozenset({9}),
        },
    ),
    "unrestricted": MachineBackupWindow(enabled=False),
}

COPY_STATUSES: dict[str, PlanBackupCopyStatus] = {
    "failed": PlanBackupCopyStatus(
        VersionCopyStatus.FAILED, CopyReason.STORAGE_FULL,
        pending_version_count=3, remaining_bytes=5 * GIB, skipped_workload_count=1,
    ),
    "skipped": PlanBackupCopyStatus(
        VersionCopyStatus.SKIPPED, CopyReason.SKIPPED_NAS_ENCRYPTED, skipped_workload_count=2,
    ),
    "nothing to copy": PlanBackupCopyStatus(VersionCopyStatus.COMPLETED, CopyReason.NO_VERSIONS_TO_COPY),
    "waiting": PlanBackupCopyStatus(VersionCopyStatus.WAITING, None, pending_version_count=4),
    "not enabled": PlanBackupCopyStatus(VersionCopyStatus.NOT_ENABLED, None),
}

COPY_POLICIES: dict[str, BackupCopyPolicy] = {
    "vault": BackupCopyPolicy(VAULT, RETENTIONS["advanced"], SCHEDULES["weekly"]),
    "appliance": BackupCopyPolicy(APPLIANCE, RETENTIONS["days"], SCHEDULES["after backup"]),
}

VM_CONFIG = MachineVmConfig(
    enable_app_aware_bkp=False, enable_verification=True, verification_video_duration_seconds=300,
    enable_datastore_usage_detection=True, datastore_min_free_space_percent=25,
)
PC_CONFIG = MachinePcConfig(shutdown_after_backup=True, wake_for_backup=True, prevent_sleep_during_backup=True)
PS_CONFIG = MachinePsConfig(
    enable_app_aware_bkp=False, enable_verification=True, verification_video_duration_seconds=60,
    shutdown_after_backup=True, wake_for_backup=True, prevent_sleep_during_backup=True,
)
DB_CONFIG = MachineDbConfig(DbActionOnError.STOP, MssqlLogSetting.TRUNCATE, OracleLogSetting.DELETE)

PROTECTION_PLANS: dict[str, ProtectionPlan] = {
    "machine with backup copy": ProtectionPlan(
        plan_id=uuid(10),
        name="Daily Backup",
        category=WorkloadCategory.MACHINE,
        policy=ProtectionPlanPolicy(RETENTIONS["days"], SCHEDULES["weekly"]),
        workload_count=12,
        description="Default Machine Plan",
        successful_workload_count=9,
        unsuccessful_workload_count=3,
        is_immutable=True,
        backup_copy_policy=COPY_POLICIES["vault"],
        backup_copy_status=COPY_STATUSES["failed"],
        run_schedule_by_controller_time=True,
        vm_config=VM_CONFIG,
        pc_config=PC_CONFIG,
        ps_config=PS_CONFIG,
        db_config=DB_CONFIG,
        backup_window=BACKUP_WINDOWS["restricted"],
        tasks=tuple(TASKS.values()),
    ),
    "saas without backup copy": ProtectionPlan(
        plan_id=uuid(11),
        name="M365 Daily",
        category=WorkloadCategory.M365,
        policy=ProtectionPlanPolicy(RETENTIONS["advanced"], None),
        workload_count=0,
    ),
    "skipped copy to an appliance": ProtectionPlan(
        plan_id=uuid(12),
        name="Copied Backup",
        category=WorkloadCategory.GWS,
        policy=ProtectionPlanPolicy(RETENTIONS["versions"], SCHEDULES["hourly"]),
        workload_count=2,
        successful_workload_count=2,
        backup_copy_policy=COPY_POLICIES["appliance"],
        backup_copy_status=COPY_STATUSES["skipped"],
        backup_window=BACKUP_WINDOWS["unrestricted"],
    ),
}
PLAN = PROTECTION_PLANS["machine with backup copy"]

RETIREMENT_PLANS: dict[str, RetirementPlan] = {
    "every field": make_retirement_plan(
        plan_id=uuid(15), description="Kept for audits", run_schedule_by_controller_time=True,
    ),
    "keep all": make_retirement_plan(
        plan_id=uuid(16), name="Keep Forever",
        retention=RetirementRetentionPolicy(days=None, keep_latest_version=False), workload_count=0,
    ),
}
RETIREMENT_PLAN = RETIREMENT_PLANS["every field"]

TIERING_STATUSES: dict[str, TieringStatus] = {
    "retry": TieringStatus(
        VersionCopyStatus.RETRY, CopyReason.DESTINATION_DISCONNECTED, pending_version_count=5,
        remaining_bytes=3 * GIB,
    ),
    "in progress": TieringStatus(VersionCopyStatus.IN_PROGRESS, None, pending_version_count=1),
    "nothing to copy": TieringStatus(VersionCopyStatus.COMPLETED, CopyReason.NO_VERSIONS_TO_COPY),
    "not enabled": TieringStatus(VersionCopyStatus.NOT_ENABLED, None),
}

TIERING_PLANS: dict[str, TieringPlan] = {
    "every field": TieringPlan(
        plan_id=uuid(20),
        name="30-Day Tiering",
        description="Move old versions to the vault",
        tiering_after_days=30,
        daily_check_time=time(1, 30),
        destination=VAULT,
        server_count=2,
        tiering_status=TIERING_STATUSES["retry"],
        run_schedule_by_controller_time=True,
    ),
    "no destination or status": TieringPlan(
        plan_id=uuid(21),
        name="Unused Tiering",
        description="",
        tiering_after_days=90,
        daily_check_time=time(20, 0),
        destination=None,
        server_count=0,
    ),
    "nothing to copy": TieringPlan(
        plan_id=uuid(22),
        name="Quiet Tiering",
        description="",
        tiering_after_days=7,
        daily_check_time=time(0, 0),
        destination=APPLIANCE,
        server_count=1,
        tiering_status=TIERING_STATUSES["nothing to copy"],
    ),
}

# ── Infrastructure ────────────────────────────────────────────────────────────

BACKUP_SERVERS = {
    "primary with tiering plan": make_backup_server(
        backup_server_id=uuid(1),
        namespace=uuid(3),
        description="Head office rack 4",
        tiering_plan_name="30-Day Tiering",
        tiering_plan_destination=VAULT,
        tiering_status=TIERING_STATUSES["retry"],
    ),
    "updating secondary nas without storage data": make_backup_server(
        backup_server_id=uuid(4),
        namespace=uuid(5),
        server_type=BackupServerType.NAS,
        name="nas-server-01",
        hostname="10.0.0.10",
        model="DS720+",
        status=ServerStatus.SYNCING,
        is_updating=True,
        serial="SN002",
        storage_total_bytes=None,
        storage_used_bytes=None,
        logical_backup_data_bytes=None,
        physical_backup_data_bytes=None,
        role=BackupServerRole.SECONDARY,
    ),
    "nearly full without version or role": make_backup_server(
        backup_server_id=uuid(6),
        namespace=uuid(7),
        name="apm-server-03",
        hostname="192.0.2.3",
        system_version="",
        status=ServerStatus.WARNING,
        serial="SN003",
        storage_used_bytes=9_500_000_000,
        logical_backup_data_bytes=0,
        role=None,
        tiering_plan_name="Unused Tiering",
        tiering_status=TIERING_STATUSES["not enabled"],
    ),
}

REMOTE_STORAGES = {
    "encrypted azure": make_remote_storage(
        storage_id=uuid(30),
        name="my-container",
        storage_type=RemoteStorageType.AZURE_BLOB,
        device_model="",
        endpoint="azurestorage01.blob.example.com:443",
        encryption_enabled=True,
        vault_name="my-container",
        account_name="azurestorage01",
        client_id=uuid(31),
    ),
    "vault without usage": make_remote_storage(
        storage_id=uuid(32),
        name="APV Vault",
        storage_type=RemoteStorageType.ACTIVE_PROTECT_VAULT,
        device_model="DP320",
        endpoint="apv.example.com",
        status=RemoteStorageStatus.AUTH_FAILED,
        used_bytes=None,
        remaining_bytes=None,
        vault_name="my-bucket",
    ),
    "unknown remaining space": make_remote_storage(storage_id=uuid(33), remaining_bytes=None),
}

HYPERVISORS = {
    "every field": make_hypervisor(hypervisor_id=uuid(35), description="Head office"),
    "cloud inventory": make_hypervisor(
        hypervisor_id=uuid(36), hostname="aws-account-01", address="", host_type=HypervisorType.AWS,
        account="", port=0, version="",
    ),
}

WORKLOAD_TYPE_STATS = {
    kind.value: WorkloadTypeStat(kind, total_count=number * 3, protected_data_bytes=number * 7 * GIB)
    for number, kind in enumerate(WorkloadStatType)  # the first type has no workload
}
WORKLOAD_USAGES = {
    "every type": WorkloadUsageSummary(by_type=tuple(WORKLOAD_TYPE_STATS.values())),
    "empty": WorkloadUsageSummary(by_type=()),
}
SITE_STORAGES = {
    "reduced": SiteStorageStats(logical_backup_data_bytes=9 * GIB, physical_backup_data_bytes=4 * GIB),
    "empty": SiteStorageStats(logical_backup_data_bytes=0, physical_backup_data_bytes=0),
}
SITES = {
    "every field": SiteInfo(
        site_uuid=uuid(40),
        external_address="apm.corp.com",
        port="8443",
        primary_management_server=BACKUP_SERVERS["primary with tiering plan"],
        secondary_management_server=BACKUP_SERVERS["updating secondary nas without storage data"],
        site_storage=SITE_STORAGES["reduced"],
        workload_usage=WORKLOAD_USAGES["every type"],
    ),
    "no servers or address": SiteInfo(
        site_uuid=uuid(41),
        external_address="",
        port="",
        primary_management_server=None,
        secondary_management_server=None,
        site_storage=SITE_STORAGES["empty"],
        workload_usage=WORKLOAD_USAGES["empty"],
    ),
    "primary without version, default port": SiteInfo(
        site_uuid=uuid(42),
        external_address="apm2.corp.com",
        port="443",
        primary_management_server=BACKUP_SERVERS["updating secondary nas without storage data"],
        secondary_management_server=BACKUP_SERVERS["nearly full without version or role"],
        site_storage=SITE_STORAGES["reduced"],
        workload_usage=WORKLOAD_USAGES["every type"],
    ),
}

# ── Workloads ─────────────────────────────────────────────────────────────────

# What a workload with Backup Copy, backing up right now, has in common with the others like it.
_COPIED: dict[str, Any] = dict(
    backup_server=APPLIANCE, backup_copy_destination=VAULT, backup_copy_data_bytes=2 * GIB,
)
_NEVER_BACKED_UP: dict[str, Any] = dict(
    last_backup_at=None, protected_data_bytes=0, status=WorkloadStatus.NO_BACKUPS, backup_server=None,
)
_RETIRED: dict[str, Any] = dict(is_retired=True, status=WorkloadStatus.RETIRED, plan=RETIREMENT_PLAN)

PATH_SELECTORS = {
    "with exclusions": FileServerPathSelector("/Corp Share", excluded_paths=("/Corp Share/tmp", "/Corp Share/cache")),
    "whole server": FileServerPathSelector(""),
}
FILE_SERVER_CONFIG = FileServerConfig(
    host_ip="10.0.0.20",
    host_port=445,
    server_type=FileServerType.SMB,
    login_user="admin",
    enable_vss=True,
    connection_timeout_seconds=180,
    selectors=tuple(PATH_SELECTORS.values()),
)

_VM = MachineWorkload(
    workload_id=uuid(50),
    name="vm-web-01",
    category=WorkloadCategory.MACHINE,
    namespace=uuid(3),
    last_backup_at=at(21, 45, 30),
    is_retired=False,
    protected_data_bytes=50 * GIB,
    status=WorkloadStatus.BACKING_UP,
    plan=PLAN,
    backup_progress=45,
    workload_type=MachineWorkloadType.VM,
    agent_version=None,
    verify_status=VerifyStatus.SUCCESS,
    device_uuid=uuid(51),
    inventory_name="esxi1.example.com",
    inventory_type=HypervisorType.VSPHERE_ESXI,
    **_COPIED,
)
MACHINE_WORKLOADS: dict[str, MachineWorkload] = {
    "vm": _VM,
    "never backed up pc": MachineWorkload(
        workload_id=uuid(52),
        name="CORP-PC-001",
        category=WorkloadCategory.MACHINE,
        namespace=uuid(3),
        is_retired=False,
        plan=PROTECTION_PLANS["saas without backup copy"],
        workload_type=MachineWorkloadType.PC,
        agent_version="1.2.0-1234",
        ip_address="192.0.2.50",
        device_uuid=uuid(53),
        **_NEVER_BACKED_UP,
    ),
    "file server": MachineWorkload(
        workload_id=uuid(54),
        name="Corp Share",
        category=WorkloadCategory.MACHINE,
        namespace=uuid(3),
        last_backup_at=at(3),
        is_retired=False,
        protected_data_bytes=700,
        status=WorkloadStatus.BACKING_UP,
        plan=PLAN,
        items_backed_up=1234,
        backup_server=APPLIANCE,
        backup_copy_destination=APPLIANCE,
        workload_type=MachineWorkloadType.FS,
        agent_version=None,
        fs_config=FILE_SERVER_CONFIG,
    ),
}
RETIRED_MACHINE_WORKLOAD = MachineWorkload(
    workload_id=uuid(55),
    name="old-laptop",
    category=WorkloadCategory.MACHINE,
    namespace=uuid(3),
    last_backup_at=at(8, 30, day=1),
    protected_data_bytes=3 * GIB,
    workload_type=MachineWorkloadType.PS,
    agent_version="1.0.0-1000",
    verify_status=VerifyStatus.FAILED,
    ip_address="192.0.2.51",
    **_COPIED,
    **_RETIRED,
)

_M365_ACCOUNTS: dict[M365WorkloadType, tuple[str, Any]] = {
    M365WorkloadType.EXCHANGE: ("Alice", M365UserInfo("alice@contoso.com")),
    M365WorkloadType.ONEDRIVE: ("Alice", M365UserInfo("alice@contoso.com")),
    M365WorkloadType.CHAT: ("Alice", M365UserInfo("alice@contoso.com")),
    M365WorkloadType.GROUP: ("Marketing", M365GroupInfo(uuid(60), "Marketing", "marketing@contoso.com")),
    M365WorkloadType.SHAREPOINT: (
        "Marketing", M365SiteInfo("https://contoso.sharepoint.com/sites/Marketing", "Marketing"),
    ),
    M365WorkloadType.TEAMS: (
        "Engineering",
        M365TeamInfo(uuid(61), "Engineering", "https://teams.example.com/l/team/engineering"),
    ),
}
_GWS_ACCOUNTS: dict[GWSWorkloadType, tuple[str, Any]] = {
    GWSWorkloadType.MAIL: ("Alice", GWSUserInfo("alice@gwsdemo.example.com")),
    GWSWorkloadType.DRIVE: ("Alice", GWSUserInfo("alice@gwsdemo.example.com")),
    GWSWorkloadType.CONTACT: ("Alice", GWSUserInfo("alice@gwsdemo.example.com")),
    GWSWorkloadType.CALENDAR: ("Alice", GWSUserInfo("alice@gwsdemo.example.com")),
    GWSWorkloadType.SHARED_DRIVE: ("Marketing Drive", GWSSharedDriveInfo("drive-001", "Marketing Drive")),
}


def m365_workloads(kind: M365WorkloadType) -> dict[str, M365Workload]:
    """The workloads of one service: with Backup Copy, never backed up, and retired."""
    name, info = _M365_ACCOUNTS[kind]
    base = make_exchange_workload(
        workload_id=uuid(62), namespace=uuid(3), name=name, workload_type=kind, info=info, plan=PLAN,
        status=WorkloadStatus.BACKING_UP, items_backed_up=321, last_backup_at=at(21, 45, 30), **_COPIED,
    )
    return _in_each_state(base)


def gws_workloads(kind: GWSWorkloadType) -> dict[str, GWSWorkload]:
    """The workloads of one service: with Backup Copy, never backed up, and retired."""
    name, info = _GWS_ACCOUNTS[kind]
    shared_drive: dict[str, Any] = (
        dict(backup_user="evelyn.test@gwsdemo.example.com", is_anomaly=True)
        if kind == GWSWorkloadType.SHARED_DRIVE else {}
    )
    base = make_gmail_workload(
        workload_id=uuid(63), namespace=uuid(3), name=name, workload_type=kind, info=info, plan=PLAN,
        status=WorkloadStatus.BACKING_UP, items_backed_up=321, last_backup_at=at(21, 45, 30),
        **_COPIED, **shared_drive,
    )
    states = _in_each_state(base)
    if shared_drive:
        states["never backed up"] = dataclasses.replace(states["never backed up"], backup_user=None, is_anomaly=False)
    return states


def _in_each_state(backing_up: Any) -> dict[str, Any]:
    return {
        "backing up": backing_up,
        "never backed up": dataclasses.replace(
            backing_up, workload_id=uuid(64), items_backed_up=None, backup_copy_destination=None,
            backup_copy_data_bytes=0, plan=PROTECTION_PLANS["saas without backup copy"], **_NEVER_BACKED_UP,
        ),
        "retired": dataclasses.replace(backing_up, workload_id=uuid(65), items_backed_up=None, **_RETIRED),
    }


# ── Versions ──────────────────────────────────────────────────────────────────

VERSION_LOCATIONS = {
    "appliance": VersionLocation(namespace=uuid(3), location_info=APPLIANCE, location_id=uuid(70)),
    "vault": VersionLocation(
        namespace=uuid(3), location_info=VAULT, location_id=uuid(71), connection_id=uuid(72),
    ),
}
VERSIONS: dict[str, WorkloadVersion] = {
    "locked with failed copy": WorkloadVersion(
        version_id=uuid(73),
        workload_id=uuid(50),
        namespace=uuid(3),
        created_at=at(21, 45, 30, 250_000),
        status=VersionStatus.SUCCESS,
        execution_id=uuid(74),
        locked=True,
        changed_size_bytes=3 * GIB,
        portal_version_id="portal-001",
        snapshot_id="snapshot-001",
        verify_status=VerifyStatus.PARTIAL,
        locations=list(VERSION_LOCATIONS.values()),
        copy_status=VersionCopyStatus.FAILED,
        copy_reason=CopyReason.STORAGE_FULL,
    ),
    "failed without locations": WorkloadVersion(
        version_id=uuid(75),
        workload_id=uuid(50),
        namespace=uuid(3),
        created_at=at(2),
        status=VersionStatus.FAILED,
        execution_id=uuid(76),
        locked=False,
        changed_size_bytes=0,
    ),
}

# ── Activities ────────────────────────────────────────────────────────────────

LOG_ENTRIES = tuple(
    ActivityLogEntry(at(21, 45, second), level, f"Message at level {level.value} [step {second}].")
    for second, level in enumerate(LogLevel)
)
_FINISHED: dict[str, Any] = dict(
    started_at=at(21, 45, 30),
    finished_at=at(22, 50, 35),
    duration_seconds=3905,
    data_transferred_bytes=2 * GIB,
    progress=100,
    log_entries=LOG_ENTRIES,
    processed_success_count=120,
    processed_warning_count=2,
    processed_error_count=1,
)
_ONGOING: dict[str, Any] = dict(
    started_at=at(3), finished_at=None, duration_seconds=None, data_transferred_bytes=None, progress=40,
)
_MACHINE_ACTIVITY: dict[str, Any] = dict(
    execution_id=uuid(74),
    namespace=uuid(3),
    category=WorkloadCategory.MACHINE,
    workload_type=ActivityWorkloadType.MACHINE_VM,
    workload_id=uuid(50),
    workload_namespace=uuid(3),
    workload_name="vm-web-01",
)
BACKUP_ACTIVITIES: dict[str, BackupActivity] = {
    "finished": BackupActivity(
        activity_id=uuid(80),
        plan_name="Daily Backup",
        status=BackupActivityStatus.PARTIAL,
        verify_status=VerifyStatus.SUCCESS,
        data_change_bytes=3 * GIB,
        data_deduped_bytes=GIB,
        backup_scope=BackupScope.ENTIRE_DEVICE_WITH_EXT_DRIVES,
        **_MACHINE_ACTIVITY, **_FINISHED,
    ),
    "ongoing": BackupActivity(
        activity_id=uuid(81), plan_name="", status=BackupActivityStatus.BACKING_UP, **_MACHINE_ACTIVITY, **_ONGOING,
    ),
}
RESTORE_ACTIVITIES: dict[str, RestoreActivity] = {
    "finished": RestoreActivity(
        activity_id=uuid(82),
        plan_name="Daily Backup",
        status=RestoreActivityStatus.SUCCESS,
        restore_type=RestoreType.VM_FULL,
        restore_destination="vm-web-01-restored",
        operator="admin",
        version_timestamp=at(2, day=20),
        restore_from_info=VAULT,
        destination_path="/restore/vm-web-01",
        destination_inventory=HYPERVISORS["every field"],
        sandbox_vm_id=uuid(83),
        **_MACHINE_ACTIVITY, **_FINISHED,
    ),
    "ongoing": RestoreActivity(
        activity_id=uuid(84), plan_name="", status=RestoreActivityStatus.RESTORING, **_MACHINE_ACTIVITY, **_ONGOING,
    ),
    "to an inventory without address": RestoreActivity(
        activity_id=uuid(85), plan_name="", status=RestoreActivityStatus.MIGRATING,
        restore_type=RestoreType.INSTANT_VMWARE, destination_inventory=HYPERVISORS["cloud inventory"],
        **_MACHINE_ACTIVITY, **_ONGOING,
    ),
    "sandbox": make_sandbox_activity(),
}
EXPORT_ACTIVITIES: dict[str, M365ExportActivity] = {
    "finished": M365ExportActivity(
        activity_id=uuid(86),
        execution_id=uuid(87),
        namespace=uuid(3),
        workload_id=uuid(62),
        workload_namespace=uuid(3),
        source_name="alice_archive.pst",
        is_archive_mail=True,
        status=M365ExportStatus.READY_TO_DOWNLOAD,
        started_at=at(21, 45, 30),
        finished_at=at(22, 0),
        version_timestamp=at(2),
    ),
    "not started": M365ExportActivity(
        activity_id=uuid(88),
        execution_id=uuid(89),
        namespace=uuid(3),
        workload_id=uuid(62),
        workload_namespace=uuid(3),
        source_name="alice.pst",
        is_archive_mail=False,
        status=M365ExportStatus.PREPARING,
        started_at=None,
        finished_at=None,
    ),
}

# ── Server logs ───────────────────────────────────────────────────────────────

ACTIVITY_LOGS = {
    "every field": APMActivityLog(
        LogLevel.WARNING, APMActivityLogType.PROTECTION, at(21, 45, 30), "admin", "Plan [Daily Backup] was changed.",
    ),
    "no type": APMActivityLog(LogLevel.INFO, None, at(3), "SYSTEM", "Backup started."),
}
DRIVE_LOGS = {
    "every field": DriveLog(
        LogLevel.ERROR, at(21, 45, 30), "Bad sector found.", "apm-server-01", "HAT5300-4T", "Drive 1", "SN100",
    ),
    "not applicable": DriveLog(LogLevel.INFO, at(3), "Drive check finished.", "-", "-", "-", "-"),
}
CONNECTION_LOGS = {
    "every field": ConnectionLog(LogLevel.WARNING, at(21, 45, 30), "admin", "Sign-in failed from [192.0.2.60]."),
    "info": ConnectionLog(LogLevel.INFO, at(3), "admin", "Signed in from 192.0.2.60."),
}
SYSTEM_LOGS = {
    "every field": SystemLog(LogLevel.ERROR, at(21, 45, 30), "SYSTEM", "Service stopped."),
    "info": SystemLog(LogLevel.INFO, at(3), "SYSTEM", "Service started."),
}

# ── Sandboxes ─────────────────────────────────────────────────────────────────

SANDBOX_SETTINGS = {
    "adapters and disks": make_sandbox_settings(
        network_adapters=(
            SandboxNetworkAdapter("net-1", SandboxAdapterModel.RTL8139, False),
            SandboxNetworkAdapter("net-2", SandboxAdapterModel.VIRTIO, True),
        ),
        disks=(
            SandboxDisk(SandboxDiskController.SATA, False),
            SandboxDisk(SandboxDiskController.SCSI, True),
        ),
    ),
    "compatibility mode without network": make_sandbox_settings(
        cpu_compatibility_mode=True,
        hyperv_enlightenments=False,
        video_card=SandboxVideoCard.VMVGA,
        machine_type=SandboxMachineType.PC,
        network_adapters=(),
        disks=(SandboxDisk(SandboxDiskController.IDE, True),),
    ),
}
SANDBOX_LOCATIONS = {
    "with networks": make_sandbox_location(),
    "without networks": make_sandbox_location(location_id=uuid(90), name="apm-server-02", networks=()),
}
SANDBOX_RESOURCES = {"two locations": make_sandbox_resources(*SANDBOX_LOCATIONS.values())}

# ── Auto-backup rules ─────────────────────────────────────────────────────────

M365_RULE = M365AutoBackupRule(
    uid=uuid(91), namespace=uuid(3), tenant_id=uuid(92), plan_id=uuid(11),
    exchange_group_ids=("group-1", "group-2"), onedrive_group_ids=("group-3",), chat_group_ids=("group-4",),
)
COLLAB_SETTINGS = {
    "enabled": M365CollabServiceSetting(plan_id=uuid(11), namespace=uuid(3)),
    "disabled": M365CollabServiceSetting(plan_id="", namespace=""),
}
GWS_RULE = GWSAutoBackupRule(
    uid=uuid(93), namespace=uuid(3), domain="gwsdemo.example.com", plan_id=uuid(12),
    mail_group_ids=("group-1", "group-2"), calendar_group_ids=("group-3",), contact_group_ids=("group-4",),
    drive_group_ids=("group-5",),
)
SHARED_DRIVE_SETTINGS = {
    "enabled": GWSSharedDriveSetting(plan_id=uuid(12), namespace=uuid(3), backup_user_id="user-1"),
    "disabled": GWSSharedDriveSetting(plan_id="", namespace="", backup_user_id=""),
}

# ── Exceptions ────────────────────────────────────────────────────────────────

_MESSAGE_ERRORS: tuple[type[APMError], ...] = (
    APMError, APIError, AuthenticationError, BackupServerDisconnectedError, ConnectionTimeoutError,
    NotManagementServerError, NotSupportedError, OTPIncorrectError, OTPRequiredError, PermissionDeniedError,
    ResourceNotReadyError,
)
_RESOURCE_ERRORS: tuple[Any, ...] = (
    DuplicateWorkloadError, InvalidOperationError, PlanNameConflictError, RemoteStorageAuthenticationError,
    RemoteStorageConflictError, RemoteStorageEncryptionMismatchError, RemoteStorageInUseError, ResourceNotFoundError,
)
# Attributes that to_dict() leaves out.
_DEBUG_DETAILS: dict[str, Any] = dict(error_code=1000, response_body={"error": {"code": 1000}})


def _exceptions() -> dict[str, Instances]:
    result: dict[str, Instances] = {
        cls.__name__: {"every attribute": cls("Something failed.", **_DEBUG_DETAILS)} for cls in _MESSAGE_ERRORS
    }
    for cls in _RESOURCE_ERRORS:
        error = cls("Something failed.", resource_type="Workload", resource_id=uuid(50), **_DEBUG_DETAILS)
        result[cls.__name__] = {"every attribute": error}
    result["PlanInUseError"] = {
        "every attribute": PlanInUseError(
            "Still in use.", "ProtectionPlan", uuid(10),
            has_workloads=True, has_server_template=True, has_backup_servers=True, **_DEBUG_DETAILS,
        ),
        "no flags": PlanInUseError("Still in use.", "ProtectionPlan", uuid(10)),
    }
    result["RemoteStorageUnmanagedCatalogError"] = {
        "every attribute": RemoteStorageUnmanagedCatalogError(
            "Unmanaged catalogs found.", vault_name="my-bucket", catalog_count=3,
        ),
    }
    result["SandboxSettingsError"] = {
        "conflicting fields": SandboxSettingsError(
            "disks: the IDE controller is not available.", field="disks", other_field="machine_type",
        ),
        "one field": SandboxSettingsError("name must not be empty.", field="name"),
    }
    return result


# ── Everything ────────────────────────────────────────────────────────────────


def _numbered(instances: Iterable[Any]) -> Instances:
    return {str(number): instance for number, instance in enumerate(instances, 1)}


def representative_models() -> dict[str, Instances]:
    """The instances by class name, for every exported class with a ``to_dict()``."""
    exchange = m365_workloads(M365WorkloadType.EXCHANGE)
    plans: Instances = {
        **PROTECTION_PLANS,
        "only id and name": ProtectionPlan(plan_id=uuid(13), name="Reference", category=WorkloadCategory.MACHINE),
    }
    retirement_plans: Instances = {
        **RETIREMENT_PLANS, "only id and name": RetirementPlan(plan_id=uuid(17), name="Reference"),
    }
    models: dict[str, Instances] = {
        "Activity": {
            "finished": Activity(activity_id=uuid(94), plan_name="Daily Backup", **_MACHINE_ACTIVITY, **_FINISHED),
            "ongoing": Activity(activity_id=uuid(95), plan_name="", **_MACHINE_ACTIVITY, **_ONGOING),
        },
        "ActivityLogEntry": _numbered(LOG_ENTRIES),
        "APMActivityLog": ACTIVITY_LOGS,
        "BackupActivity": BACKUP_ACTIVITIES,
        "BackupCopyPolicy": COPY_POLICIES,
        "BackupServer": BACKUP_SERVERS,
        "ConnectionLog": CONNECTION_LOGS,
        "DriveLog": DRIVE_LOGS,
        "EventTriggerConfig": EVENT_TRIGGERS,
        "FileServerConfig": {"every field": FILE_SERVER_CONFIG},
        "FileServerPathSelector": PATH_SELECTORS,
        "GFSRetention": {"every field": GFS},
        "GWSAutoBackupRule": {"every field": GWS_RULE},
        "GWSAutoBackupRuleListResult": {
            "every field": GWSAutoBackupRuleListResult((GWS_RULE,), SHARED_DRIVE_SETTINGS["enabled"], True, True),
            "never configured": GWSAutoBackupRuleListResult((), None, False, False),
        },
        "GWSDomainInfo": {"every field": make_gws_domain_info()},
        "GWSSharedDriveInfo": {"every field": _GWS_ACCOUNTS[GWSWorkloadType.SHARED_DRIVE][1]},
        "GWSSharedDriveSetting": SHARED_DRIVE_SETTINGS,
        "GWSUserInfo": {"every field": _GWS_ACCOUNTS[GWSWorkloadType.MAIL][1]},
        "GWSWorkload": {
            **{
                f"{kind.value} {state}": workload
                for kind in GWSWorkloadType for state, workload in gws_workloads(kind).items()
            },
            "percentage": dataclasses.replace(
                gws_workloads(GWSWorkloadType.MAIL)["backing up"], items_backed_up=None, backup_progress=45,
            ),
        },
        "Hypervisor": HYPERVISORS,
        "LocationInfo": {"appliance": APPLIANCE, "vault": VAULT},
        "M365AutoBackupRule": {"every field": M365_RULE},
        "M365AutoBackupRuleListResult": {
            "every field": M365AutoBackupRuleListResult(
                rules=(M365_RULE,),
                group_exchange=COLLAB_SETTINGS["enabled"],
                mysite=COLLAB_SETTINGS["disabled"],
                sharepoint=M365CollabServiceSetting(plan_id=uuid(96), namespace=uuid(5)),
                teams=M365CollabServiceSetting(plan_id=uuid(97), namespace=uuid(7)),
            ),
        },
        "M365CollabServiceSetting": COLLAB_SETTINGS,
        "M365ExportActivity": EXPORT_ACTIVITIES,
        "M365ExportStartResult": {
            "ready": M365ExportStartResult(
                execution_id=uuid(87),
                ready_to_download=True,
                export_name="alice.pst",
                location=VERSION_LOCATIONS["vault"],
                workload=exchange["backing up"],
                version=VERSIONS["locked with failed copy"],
            ),
        },
        "M365GroupInfo": {"every field": _M365_ACCOUNTS[M365WorkloadType.GROUP][1]},
        "M365SiteInfo": {"every field": _M365_ACCOUNTS[M365WorkloadType.SHAREPOINT][1]},
        "M365TeamInfo": {"every field": _M365_ACCOUNTS[M365WorkloadType.TEAMS][1]},
        "M365TenantInfo": {"every field": make_m365_tenant_info(tenant_id=uuid(92))},
        "M365UserInfo": {"every field": _M365_ACCOUNTS[M365WorkloadType.EXCHANGE][1]},
        "M365Workload": {
            **{
                f"{kind.value} {state}": workload
                for kind in M365WorkloadType for state, workload in m365_workloads(kind).items()
            },
            "percentage": dataclasses.replace(exchange["backing up"], items_backed_up=None, backup_progress=45),
        },
        "MachineBackupWindow": BACKUP_WINDOWS,
        "MachineDbConfig": {"every field": DB_CONFIG, "defaults": MachineDbConfig()},
        "MachinePcConfig": {"every field": PC_CONFIG, "defaults": MachinePcConfig()},
        "MachinePsConfig": {"every field": PS_CONFIG, "defaults": MachinePsConfig()},
        "MachineTaskConfig": TASKS,
        "MachineTaskSchedule": TASK_SCHEDULES,
        "MachineVmConfig": {"every field": VM_CONFIG, "defaults": MachineVmConfig()},
        "MachineWorkload": {**MACHINE_WORKLOADS, "retired": RETIRED_MACHINE_WORKLOAD},
        "PlanBackupCopyStatus": COPY_STATUSES,
        "ProtectionPlan": plans,
        "ProtectionPlanPolicy": {
            "scheduled": ProtectionPlanPolicy(RETENTIONS["advanced"], SCHEDULES["daily"]),
            "no schedule": ProtectionPlanPolicy(RETENTIONS["all"], None),
        },
        "ProtectionRetentionPolicy": RETENTIONS,
        "ProtectionSchedule": SCHEDULES,
        "RemoteStorage": REMOTE_STORAGES,
        "RemoteStorageAddResult": {
            "every field": RemoteStorageAddResult(
                REMOTE_STORAGES["encrypted azure"], encryption_key="example-key", relink_warning="Relinking failed.",
            ),
            "not encrypted": RemoteStorageAddResult(REMOTE_STORAGES["vault without usage"], encryption_key=None),
        },
        "RestoreActivity": RESTORE_ACTIVITIES,
        "RetirementPlan": retirement_plans,
        "RetirementRetentionPolicy": {
            name: plan.retention for name, plan in RETIREMENT_PLANS.items()
        },
        "SaasApplication": {"every field": SaasApplication("Contoso", WorkloadCategory.M365, 5 * GIB)},
        "SandboxDisk": _numbered(SANDBOX_SETTINGS["adapters and disks"].disks),
        "SandboxLocation": SANDBOX_LOCATIONS,
        "SandboxNetwork": _numbered(SANDBOX_LOCATIONS["with networks"].networks),
        "SandboxNetworkAdapter": _numbered(SANDBOX_SETTINGS["adapters and disks"].network_adapters),
        "SandboxResources": SANDBOX_RESOURCES,
        "SandboxSettings": SANDBOX_SETTINGS,
        "SandboxVncEndpoint": {"every field": SandboxVncEndpoint("127.0.0.1", 5900)},
        "SiteInfo": SITES,
        "SiteStorageStats": SITE_STORAGES,
        "SystemLog": SYSTEM_LOGS,
        "TieringPlan": TIERING_PLANS,
        "TieringStatus": TIERING_STATUSES,
        "VersionLocation": VERSION_LOCATIONS,
        "Workload": {
            "percentage": Workload(
                workload_id=uuid(98), name="MyPC", category=WorkloadCategory.MACHINE, namespace=uuid(3),
                last_backup_at=at(21, 45, 30), is_retired=False, protected_data_bytes=GIB,
                status=WorkloadStatus.BACKING_UP, plan=PLAN, backup_progress=45, items_backed_up=7, **_COPIED,
            ),
            "retired": Workload(
                workload_id=uuid(99), name="MyPC", category=WorkloadCategory.MACHINE, namespace=uuid(3),
                last_backup_at=None, protected_data_bytes=0, **_RETIRED,
            ),
        },
        "WorkloadTypeStat": WORKLOAD_TYPE_STATS,
        "WorkloadUsageSummary": WORKLOAD_USAGES,
        "WorkloadVersion": VERSIONS,
        **_exceptions(),
    }
    return models
