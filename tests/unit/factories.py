"""Model builders and sample models shared by the SDK, CLI, MCP and example unit tests.

Each ``make_*()`` builder returns a complete, valid model, so a test states only what it cares
about; keyword overrides are applied with ``dataclasses.replace()``. The constants are the plans
the CLI plan command tests list and show.
"""
from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, time, timedelta
from typing import Any

from synology_apm.sdk import (
    BackupCopyPolicy,
    BackupServer,
    BackupServerRole,
    BackupServerType,
    DbActionOnError,
    EventTriggerConfig,
    FileServerConfig,
    FileServerPathSelector,
    FileServerType,
    GFSRetention,
    GWSAutoBackupRule,
    GWSAutoBackupRuleListResult,
    GWSDomainInfo,
    GWSSharedDriveSetting,
    GWSUserInfo,
    GWSWorkload,
    GWSWorkloadType,
    Hypervisor,
    HypervisorType,
    LocationInfo,
    M365AutoBackupRule,
    M365AutoBackupRuleListResult,
    M365CollabServiceSetting,
    M365TenantInfo,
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
    MachineWorkloadType,
    MssqlLogSetting,
    ProtectionPlan,
    ProtectionPlanPolicy,
    ProtectionRetentionPolicy,
    ProtectionSchedule,
    RemoteStorage,
    RemoteStorageStatus,
    RemoteStorageType,
    RetentionType,
    RetirementPlan,
    RetirementRetentionPolicy,
    ScheduleFrequency,
    ServerStatus,
    TieringPlan,
    WeekDay,
    WorkloadCategory,
    WorkloadStatus,
)

# ── Infrastructure ────────────────────────────────────────────────────────────


def make_backup_server(**overrides: Any) -> BackupServer:
    """The healthy primary management server apm-server-01."""
    base = BackupServer(
        backup_server_id="srv-001",
        namespace="default",
        server_type=BackupServerType.DP,
        name="apm-server-01",
        hostname="192.0.2.1",
        model="DP320",
        system_version="APM 1.2-71845",
        status=ServerStatus.HEALTHY,
        is_updating=False,
        serial="SN001",
        storage_total_bytes=10_000_000_000,
        storage_used_bytes=3_000_000_000,
        logical_backup_data_bytes=8_000_000_000,
        physical_backup_data_bytes=3_000_000_000,
        role=BackupServerRole.PRIMARY,
    )
    return dataclasses.replace(base, **overrides)


def make_hypervisor(**overrides: Any) -> Hypervisor:
    """The ESXi host esxi1.example.com."""
    base = Hypervisor(
        hypervisor_id="hyp-001",
        hostname="esxi1.example.com",
        address="192.0.2.40",
        host_type=HypervisorType.VSPHERE_ESXI,
        account="root",
        description="",
        port=443,
        version="7.0.0",
    )
    return dataclasses.replace(base, **overrides)


def make_remote_storage(**overrides: Any) -> RemoteStorage:
    """The connected, unencrypted remote storage DSM-Storage."""
    base = RemoteStorage(
        storage_id="stor-001",
        name="DSM-Storage",
        storage_type=RemoteStorageType.S3_COMPATIBLE,
        device_model="DS720+",
        endpoint="192.0.2.20:8444",
        status=RemoteStorageStatus.CONNECTED,
        used_bytes=1_000_000_000,
        remaining_bytes=9_000_000_000,
        vault_name="MyVault",
    )
    return dataclasses.replace(base, **overrides)


def make_location(**overrides: Any) -> LocationInfo:
    """A reference to the remote storage make_remote_storage() returns, as a plan holds it."""
    base = LocationInfo(
        is_remote_storage=True, identifier="stor-001", name="DSM-Storage", endpoint="192.0.2.20:8444", vault="MyVault",
    )
    return dataclasses.replace(base, **overrides)


# ── SaaS applications and workloads ───────────────────────────────────────────


def make_file_server_config(**overrides: Any) -> FileServerConfig:
    """An SMB file server with two paths, one of them with an excluded folder."""
    base = FileServerConfig(
        host_ip="192.0.2.50",
        host_port=8445,
        server_type=FileServerType.SMB,
        login_user="admin",
        enable_vss=True,
        connection_timeout_seconds=60,
        selectors=(
            FileServerPathSelector(path="share1"),
            FileServerPathSelector(path="share2", excluded_paths=("tmp",)),
        ),
    )
    return dataclasses.replace(base, **overrides)


def make_m365_tenant_info(**overrides: Any) -> M365TenantInfo:
    """The Contoso tenant."""
    base = M365TenantInfo(
        tenant_id="tenant-001",
        name="Contoso",
        domain="contoso.onmicrosoft.com",
        category=WorkloadCategory.M365,
        protected_data_bytes=5_000_000_000,
    )
    return dataclasses.replace(base, **overrides)


def make_gws_domain_info(**overrides: Any) -> GWSDomainInfo:
    """The gwsdemo.example.com domain."""
    base = GWSDomainInfo(
        domain="gwsdemo.example.com",
        name="gwsdemo.example.com",
        domain_admin="evelyn.test@gwsdemo.example.com",
        category=WorkloadCategory.GWS,
        protected_data_bytes=5_000_000_000,
    )
    return dataclasses.replace(base, **overrides)


def make_m365_auto_backup_rule(**overrides: Any) -> M365AutoBackupRule:
    """A rule of the Contoso tenant with a group for each service."""
    base = M365AutoBackupRule(
        uid="rule-001", namespace="default", tenant_id="tenant-001", plan_id="plan-001",
        exchange_group_ids=("group-1", "group-2"), onedrive_group_ids=("group-3",), chat_group_ids=("group-4",),
    )
    return dataclasses.replace(base, **overrides)


def make_m365_rule_list(**overrides: Any) -> M365AutoBackupRuleListResult:
    """The Contoso tenant's configuration: one rule, and every collaboration service on but mysite."""
    base = M365AutoBackupRuleListResult(
        rules=(make_m365_auto_backup_rule(),),
        group_exchange=M365CollabServiceSetting(plan_id="plan-002", namespace="default"),
        mysite=M365CollabServiceSetting(plan_id="", namespace=""),
        sharepoint=M365CollabServiceSetting(plan_id="plan-003", namespace="default"),
        teams=M365CollabServiceSetting(plan_id="plan-004", namespace="ns-server-002"),
    )
    return dataclasses.replace(base, **overrides)


def make_gws_auto_backup_rule(**overrides: Any) -> GWSAutoBackupRule:
    """A rule of the gwsdemo.example.com domain with a group for each service."""
    base = GWSAutoBackupRule(
        uid="rule-001", namespace="default", domain="gwsdemo.example.com", plan_id="plan-001",
        mail_group_ids=("group-1", "group-2"), calendar_group_ids=("group-3",), contact_group_ids=("group-4",),
        drive_group_ids=("group-5",),
    )
    return dataclasses.replace(base, **overrides)


def make_gws_rule_list(**overrides: Any) -> GWSAutoBackupRuleListResult:
    """The gwsdemo.example.com domain's configuration: one rule, shared drives and archived accounts."""
    base = GWSAutoBackupRuleListResult(
        rules=(make_gws_auto_backup_rule(),),
        shared_drive_setting=GWSSharedDriveSetting(
            plan_id="plan-002", namespace="default", backup_user_id="backup-user-001",
        ),
        include_unlicensed_accounts=False,
        include_archived_accounts=True,
    )
    return dataclasses.replace(base, **overrides)


# What the two mailbox workloads have in common.
_BACKED_UP_MAILBOX: dict[str, Any] = dict(
    last_backup_at=datetime(2026, 4, 21, 9, 0, tzinfo=UTC),
    is_retired=False,
    protected_data_bytes=1024 * 1024 * 100,
    status=WorkloadStatus.SUCCESS,
    backup_server=LocationInfo(
        is_remote_storage=False,
        identifier="ns-server-001",
        name="apm-server-01",
        endpoint="192.0.2.1",
        vault=None,
    ),
)


def make_exchange_workload(**overrides: Any) -> M365Workload:
    """Alice's Exchange mailbox in Contoso, backed up successfully."""
    base = M365Workload(
        workload_id="m365-wl-id-001",
        name="alice@contoso.com",
        category=WorkloadCategory.M365,
        namespace="ns-m365-001",
        plan=ProtectionPlan(plan_id="plan-m365-001", name="M365 Daily", category=WorkloadCategory.M365),
        workload_type=M365WorkloadType.EXCHANGE,
        tenant_id="tenant-001",
        info=M365UserInfo(user_principal_name="alice@contoso.com"),
        **_BACKED_UP_MAILBOX,
    )
    return dataclasses.replace(base, **overrides)


def make_gmail_workload(**overrides: Any) -> GWSWorkload:
    """Alice's mailbox in gwsdemo.example.com, backed up successfully."""
    base = GWSWorkload(
        workload_id="gws-wl-id-001",
        name="alice@gwsdemo.example.com",
        category=WorkloadCategory.GWS,
        namespace="ns-gws-001",
        plan=ProtectionPlan(plan_id="plan-gws-001", name="GWS Daily", category=WorkloadCategory.GWS),
        workload_type=GWSWorkloadType.MAIL,
        domain="gwsdemo.example.com",
        info=GWSUserInfo(email="alice@gwsdemo.example.com"),
        **_BACKED_UP_MAILBOX,
    )
    return dataclasses.replace(base, **overrides)


# ── Plans ─────────────────────────────────────────────────────────────────────


def make_saas_plan(**overrides: Any) -> ProtectionPlan:
    """An M365 plan that keeps 30 days and has no schedule; override category for GWS."""
    base = ProtectionPlan(
        plan_id="m365-plan-001",
        name="M365 Daily",
        category=WorkloadCategory.M365,
        policy=ProtectionPlanPolicy(
            retention=ProtectionRetentionPolicy(retention_type=RetentionType.KEEP_DAYS, days=30),
            schedule=None,
        ),
        workload_count=5,
    )
    return dataclasses.replace(base, **overrides)


def make_backup_copy_policy(**overrides: Any) -> BackupCopyPolicy:
    """A copy to the storage make_remote_storage() returns, after each backup, that keeps 10 versions."""
    base = BackupCopyPolicy(
        destination=make_location(),
        retention=ProtectionRetentionPolicy(retention_type=RetentionType.KEEP_VERSIONS, versions=10),
        schedule=ProtectionSchedule(frequency=ScheduleFrequency.AFTER_BACKUP, start_time=None),
    )
    return dataclasses.replace(base, **overrides)


def make_machine_plan(**overrides: Any) -> ProtectionPlan:
    """A machine plan as get() returns it, with every setting set and none at its default."""
    base = ProtectionPlan(
        plan_id="machine-plan-003",
        name="Weekly Servers",
        category=WorkloadCategory.MACHINE,
        policy=ProtectionPlanPolicy(
            retention=ProtectionRetentionPolicy(
                retention_type=RetentionType.KEEP_ADVANCED, days=14, versions=3,
                gfs=GFSRetention(daily_versions=7, weekly_versions=4, monthly_versions=12, yearly_versions=5),
            ),
            schedule=ProtectionSchedule(
                frequency=ScheduleFrequency.WEEKLY, start_time=time(3, 30), weekdays=(WeekDay.MONDAY, WeekDay.FRIDAY),
            ),
        ),
        workload_count=3,
        description="Servers in the main office",
        successful_workload_count=2,
        unsuccessful_workload_count=1,
        backup_copy_policy=make_backup_copy_policy(),
        run_schedule_by_controller_time=True,
        vm_config=MachineVmConfig(enable_app_aware_bkp=False, datastore_min_free_space_percent=20),
        pc_config=MachinePcConfig(wake_for_backup=True),
        ps_config=MachinePsConfig(enable_verification=True, verification_video_duration_seconds=60),
        db_config=MachineDbConfig(
            action_on_error=DbActionOnError.STOP, mssql_log_setting=MssqlLogSetting.TRUNCATE,
        ),
        backup_window=MachineBackupWindow(
            enabled=True, allowed_hours={WeekDay.MONDAY: frozenset(range(9)), WeekDay.TUESDAY: frozenset({22, 23})},
        ),
        tasks=(
            MachineTaskConfig(
                MachineWorkloadType.PC, MachineOsType.WINDOWS, scope=MachineTaskScope.CUSTOM_VOLUME,
                custom_volumes=("C:", "D:"), include_boot_partition=False, use_main_schedule=False,
                schedule=MachineTaskSchedule(
                    time_schedule=ProtectionSchedule(
                        frequency=ScheduleFrequency.WEEKLY, start_time=time(22, 5), weekdays=(WeekDay.SUNDAY,),
                    ),
                    event_trigger=EventTriggerConfig(on_lock=True, min_interval=timedelta(minutes=30)),
                ),
            ),
            MachineTaskConfig(
                MachineWorkloadType.PC, MachineOsType.MAC, scope=MachineTaskScope.ENTIRE_MACHINE,
                include_external_drives=True,
            ),
            MachineTaskConfig(MachineWorkloadType.PS, MachineOsType.WINDOWS, scope=MachineTaskScope.SYSTEM_VOLUME),
            MachineTaskConfig(MachineWorkloadType.PS, MachineOsType.LINUX, scope=MachineTaskScope.ENTIRE_MACHINE),
            MachineTaskConfig(MachineWorkloadType.FS, MachineOsType.NONE),
            MachineTaskConfig(MachineWorkloadType.VM, MachineOsType.NONE),
        ),
    )
    return dataclasses.replace(base, **overrides)


def make_retirement_plan(**overrides: Any) -> RetirementPlan:
    """The plan Compliance Retention: a year, always keeping the latest version."""
    base = RetirementPlan(
        plan_id="ret-001",
        name="Compliance Retention",
        retention=RetirementRetentionPolicy(days=365, keep_latest_version=True),
        workload_count=2,
    )
    return dataclasses.replace(base, **overrides)


MACHINE_PLAN = ProtectionPlan(
    plan_id="machine-plan-001",
    name="Daily Backup",
    category=WorkloadCategory.MACHINE,
    policy=ProtectionPlanPolicy(
        retention=ProtectionRetentionPolicy(retention_type=RetentionType.KEEP_VERSIONS, versions=10),
        schedule=ProtectionSchedule(frequency=ScheduleFrequency.DAILY, start_time=time(2, 0)),
    ),
    workload_count=3,
    description="Default Machine Plan",
    successful_workload_count=2,
    unsuccessful_workload_count=1,
    is_immutable=False,
)

M365_PLAN = ProtectionPlan(
    plan_id="m365-plan-001",
    name="Daily Backup (M365)",
    category=WorkloadCategory.M365,
    policy=ProtectionPlanPolicy(
        retention=ProtectionRetentionPolicy(retention_type=RetentionType.KEEP_DAYS, days=30),
        schedule=None,
    ),
    workload_count=5,
    description="",
    successful_workload_count=4,
    unsuccessful_workload_count=1,
    is_immutable=True,
)

MACHINE_PLAN_NO_SCHEDULE = ProtectionPlan(
    plan_id="machine-plan-002",
    name="Weekly Backup",
    category=WorkloadCategory.MACHINE,
    policy=ProtectionPlanPolicy(
        retention=ProtectionRetentionPolicy(retention_type=RetentionType.KEEP_DAYS, days=30),
        schedule=None,
    ),
    workload_count=0,
    description="",
    successful_workload_count=0,
    unsuccessful_workload_count=0,
    is_immutable=False,
)

RETIREMENT_PLAN = RetirementPlan(
    plan_id="retire-plan-001",
    name="30-Day Retention",
    description="Default Retirement Plan",
    retention=RetirementRetentionPolicy(days=30, keep_latest_version=False),
    workload_count=1,
)

TIERING_PLAN = TieringPlan(
    plan_id="tiering-plan-001",
    name="30-Day Tiering",
    description="Move old versions to S3",
    tiering_after_days=30,
    daily_check_time=time(1, 30),
    destination=LocationInfo(
        is_remote_storage=True,
        identifier="dest-ns-001",
        name="My S3 Storage",
        endpoint="s3.amazonaws.com",
        vault=None,
    ),
    server_count=2,
)
