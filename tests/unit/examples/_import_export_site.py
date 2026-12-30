"""Two example sites for the end-to-end tests of examples/apm_import_export.py.

``source_client()`` is an APM that has at least one of everything the script exports.
``target_client()`` is the APM the exported file is imported into: it has the same two backup
servers under other IDs and the one storage that cannot be imported, and optionally everything else.
Both are the strict client double, so the script can only use SDK methods that exist, with arguments
their signatures accept.
"""
from __future__ import annotations

import dataclasses
import inspect
import itertools
from datetime import datetime, time, timedelta
from enum import Enum
from typing import Any

from synology_apm.sdk import (
    BackupCopyPolicy,
    DbActionOnError,
    EventTriggerConfig,
    FileServerPathSelector,
    FileServerType,
    GFSRetention,
    GWSAutoBackupRule,
    GWSAutoBackupRuleListResult,
    GWSSharedDriveSetting,
    M365AutoBackupRule,
    M365AutoBackupRuleListResult,
    M365CollabServiceSetting,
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
    OracleLogSetting,
    ProtectionPlan,
    ProtectionPlanPolicy,
    ProtectionRetentionPolicy,
    ProtectionSchedule,
    RemoteStorage,
    RemoteStorageAddResult,
    RemoteStorageType,
    ResourceNotFoundError,
    RetentionType,
    RetirementPlan,
    RetirementRetentionPolicy,
    ScheduleFrequency,
    TieringPlan,
    WeekDay,
    WorkloadCategory,
)
from tests.unit.client_double import make_mock_client
from tests.unit.examples._fixtures import (
    make_backup_server,
    make_file_server_config,
    make_gws_domain_info,
    make_location_info,
    make_m365_tenant_info,
    make_machine_workload,
    make_protection_plan,
    make_remote_storage,
)

TENANT_ID = "123e4567-e89b-12d3-a456-426614174060"
SECOND_TENANT_ID = "123e4567-e89b-12d3-a456-426614174061"
DOMAIN = "gwsdemo.example.com"


def uuid(number: int) -> str:
    return f"123e4567-e89b-12d3-a456-4266141740{number:02d}"


def _keep_days(days: int) -> ProtectionRetentionPolicy:
    return ProtectionRetentionPolicy(RetentionType.KEEP_DAYS, days=days)


def _servers(first_id: int, namespace_prefix: str) -> list[Any]:
    return [
        make_backup_server(
            backup_server_id=uuid(first_id), name="apm-server-01", namespace=f"{namespace_prefix}-01",
            description="Head office",
        ),
        make_backup_server(
            backup_server_id=uuid(first_id + 1), name="apm-server-02", hostname="192.0.2.2",
            namespace=f"{namespace_prefix}-02", description="",
        ),
    ]


def _storages(first_id: int) -> list[RemoteStorage]:
    """One remote storage of every type."""
    named: dict[RemoteStorageType, dict[str, Any]] = {
        RemoteStorageType.S3_COMPATIBLE: dict(name="tiering-remote", encryption_enabled=True),
        RemoteStorageType.ACTIVE_PROTECT_VAULT: dict(
            name="APV Vault", endpoint="apv.example.com:8444", vault_name="my-vault",
        ),
        RemoteStorageType.AZURE_BLOB: dict(
            name="azure-remote", vault_name="my-container", account_name="azurestorage01",
        ),
        RemoteStorageType.AZURE_BLOB_CHINA: dict(
            name="azure-china-remote", vault_name="my-container", account_name="azurestorage01",
        ),
    }
    return [
        make_remote_storage(**{
            "storage_id": uuid(first_id + index),
            "name": f"{storage_type.value}-remote",
            "storage_type": storage_type,
            **named.get(storage_type, {}),
        })
        for index, storage_type in enumerate(RemoteStorageType)
    ]


def _tasks() -> tuple[MachineTaskConfig, ...]:
    def task(workload_type: MachineWorkloadType, os_type: MachineOsType, **overrides: Any) -> MachineTaskConfig:
        has_scope = workload_type in (MachineWorkloadType.PC, MachineWorkloadType.PS)
        return MachineTaskConfig(**{
            "workload_type": workload_type,
            "os_type": os_type,
            "scope": MachineTaskScope.ENTIRE_MACHINE if has_scope else None,
            "custom_volumes": (),
            "include_external_drives": False,
            "include_boot_partition": True,
            "use_main_schedule": True,
            "schedule": None,
            **overrides,
        })

    return (
        task(
            MachineWorkloadType.PC, MachineOsType.WINDOWS,
            scope=MachineTaskScope.CUSTOM_VOLUME, custom_volumes=("C:", "D:"),
            use_main_schedule=False,
            schedule=MachineTaskSchedule(
                time_schedule=ProtectionSchedule(ScheduleFrequency.DAILY, start_time=time(12, 30)),
                event_trigger=EventTriggerConfig(on_lock=True, min_interval=timedelta(minutes=90)),
            ),
        ),
        task(MachineWorkloadType.PC, MachineOsType.MAC, include_external_drives=True),
        task(MachineWorkloadType.PS, MachineOsType.WINDOWS),
        task(MachineWorkloadType.PS, MachineOsType.LINUX),
        task(MachineWorkloadType.FS, MachineOsType.NONE),
        task(MachineWorkloadType.VM, MachineOsType.NONE),
    )


def machine_plan(plan_id: str, copy_frequency: ScheduleFrequency = ScheduleFrequency.AFTER_BACKUP) -> ProtectionPlan:
    """A plan with every machine setting, copied to the tiering-remote storage."""
    return make_protection_plan(
        plan_id=plan_id,
        name="Daily Backup",
        description="All machines: weekdays",
        policy=ProtectionPlanPolicy(
            retention=ProtectionRetentionPolicy(
                RetentionType.KEEP_ADVANCED, days=30, versions=10, gfs=GFSRetention(7, 4, 12, 3),
            ),
            schedule=ProtectionSchedule(
                ScheduleFrequency.WEEKLY, start_time=time(2, 0), weekdays=(WeekDay.MONDAY, WeekDay.FRIDAY),
            ),
        ),
        backup_copy_policy=BackupCopyPolicy(
            destination=make_location_info(is_remote_storage=True, name="tiering-remote"),
            retention=ProtectionRetentionPolicy(RetentionType.KEEP_VERSIONS, versions=5),
            schedule=ProtectionSchedule(
                copy_frequency, start_time=None if copy_frequency is ScheduleFrequency.AFTER_BACKUP else time(0, 15),
            ),
        ),
        run_schedule_by_controller_time=True,
        vm_config=MachineVmConfig(enable_verification=True, enable_datastore_usage_detection=True),
        pc_config=MachinePcConfig(wake_for_backup=True),
        ps_config=MachinePsConfig(shutdown_after_backup=True),
        db_config=MachineDbConfig(
            action_on_error=DbActionOnError.STOP,
            mssql_log_setting=MssqlLogSetting.TRUNCATE,
            oracle_log_setting=OracleLogSetting.DELETE,
        ),
        backup_window=MachineBackupWindow(
            enabled=True, allowed_hours={WeekDay.SATURDAY: frozenset({3, 1, 2}), WeekDay.SUNDAY: frozenset()},
        ),
        tasks=_tasks(),
    )


def _plans(first_id: int) -> dict[WorkloadCategory, list[ProtectionPlan]]:
    return {
        WorkloadCategory.MACHINE: [
            machine_plan(uuid(first_id)),
            # Neither a schedule nor any workload settings.
            make_protection_plan(
                plan_id=uuid(first_id + 1), name="On Demand", is_immutable=True,
                policy=ProtectionPlanPolicy(retention=_keep_days(7), schedule=None),
            ),
        ],
        WorkloadCategory.M365: [
            make_protection_plan(
                plan_id=uuid(first_id + 2), name="M365 Daily Backup", category=WorkloadCategory.M365,
                policy=ProtectionPlanPolicy(
                    retention=_keep_days(90),
                    schedule=ProtectionSchedule(ScheduleFrequency.DAILY, start_time=time(3, 0)),
                ),
                backup_copy_policy=BackupCopyPolicy(
                    destination=make_location_info(name="apm-server-02"),
                    retention=_keep_days(14),
                    schedule=ProtectionSchedule(
                        ScheduleFrequency.WEEKLY, start_time=time(4, 0), weekdays=(WeekDay.SUNDAY,),
                    ),
                ),
            ),
        ],
        WorkloadCategory.GWS: [
            make_protection_plan(
                plan_id=uuid(first_id + 3), name="GWS Hourly Backup", category=WorkloadCategory.GWS,
                policy=ProtectionPlanPolicy(
                    retention=ProtectionRetentionPolicy(RetentionType.KEEP_ALL),
                    schedule=ProtectionSchedule(ScheduleFrequency.HOURLY, start_time=time(0, 45)),
                ),
            ),
        ],
    }


def _retirement_plans(first_id: int) -> list[RetirementPlan]:
    return [
        RetirementPlan(
            plan_id=uuid(first_id), name="Compliance Retention", description="Seven years",
            retention=RetirementRetentionPolicy(days=2555, keep_latest_version=False),
        ),
        RetirementPlan(plan_id=uuid(first_id + 1), name="Keep Forever", run_schedule_by_controller_time=True),
    ]


def _tiering_plans(plan_id: int) -> list[TieringPlan]:
    return [TieringPlan(
        plan_id=uuid(plan_id), name="Tier Old Versions", description="", tiering_after_days=30,
        daily_check_time=time(20, 0), server_count=1,
        destination=make_location_info(is_remote_storage=True, name="tiering-remote"),
    )]


def _file_servers(servers: list[Any], plan: ProtectionPlan) -> list[Any]:
    location = make_location_info(name=servers[0].name)
    return [
        make_machine_workload(
            workload_id=uuid(90), name="Corp Share", workload_type=MachineWorkloadType.FS,
            namespace=servers[0].namespace, backup_server=location, plan=plan,
            fs_config=make_file_server_config(
                enable_vss=True,
                selectors=(FileServerPathSelector(path="/projects", excluded_paths=("/projects/tmp",)),),
            ),
        ),
        make_machine_workload(
            workload_id=uuid(91), name="Old Share", workload_type=MachineWorkloadType.FS, is_retired=True,
            namespace=servers[0].namespace, backup_server=location, plan=plan,
            fs_config=make_file_server_config(host_ip="10.0.0.11", server_type=FileServerType.SMB),
        ),
    ]


def _m365_rules(server: Any, plan_id: str) -> M365AutoBackupRuleListResult:
    disabled = M365CollabServiceSetting(plan_id="", namespace="")
    enabled = M365CollabServiceSetting(plan_id=plan_id, namespace=server.namespace)
    return M365AutoBackupRuleListResult(
        rules=(M365AutoBackupRule(
            uid=uuid(80), namespace=server.namespace, tenant_id=TENANT_ID, plan_id=plan_id,
            exchange_group_ids=(uuid(70), uuid(71)), onedrive_group_ids=(uuid(70),), chat_group_ids=(),
        ),),
        group_exchange=enabled, mysite=disabled, sharepoint=enabled, teams=disabled,
    )


def _gws_rules(server: Any, plan_id: str) -> GWSAutoBackupRuleListResult:
    return GWSAutoBackupRuleListResult(
        rules=(GWSAutoBackupRule(
            uid=uuid(81), namespace=server.namespace, domain=DOMAIN, plan_id=plan_id,
            mail_group_ids=(uuid(72),), calendar_group_ids=(), contact_group_ids=(uuid(72),), drive_group_ids=(),
        ),),
        shared_drive_setting=GWSSharedDriveSetting(
            plan_id=plan_id, namespace=server.namespace, backup_user_id=uuid(73),
        ),
        include_unlicensed_accounts=True, include_archived_accounts=False,
    )


def _no_m365_rules() -> M365AutoBackupRuleListResult:
    disabled = M365CollabServiceSetting(plan_id="", namespace="")
    return M365AutoBackupRuleListResult(
        rules=(), group_exchange=disabled, mysite=disabled, sharepoint=disabled, teams=disabled,
    )


def _no_gws_rules() -> GWSAutoBackupRuleListResult:
    return GWSAutoBackupRuleListResult(
        rules=(), shared_drive_setting=None, include_unlicensed_accounts=False, include_archived_accounts=False,
    )


def _serve(collection: Any, items: list[Any]) -> None:
    """Answer the collection's list(), get() and get_by_name() from *items*."""
    collection.list.return_value = (items, len(items))

    def find(field: str) -> Any:
        async def lookup(value: str) -> Any:
            for item in items:
                if getattr(item, field) == value:
                    return item
            raise ResourceNotFoundError(f"{value} not found", resource_type="Plan", resource_id=value)
        return lookup

    if hasattr(collection, "get_by_name"):
        collection.get.side_effect = find("plan_id")
        collection.get_by_name.side_effect = find("name")


def _client(*, first_id: int, namespace_prefix: str, populated: bool) -> Any:
    apm = make_mock_client()
    servers = _servers(first_id, namespace_prefix)
    plans = _plans(first_id + 2) if populated else {category: [] for category in WorkloadCategory}
    # The script does not import a storage of an unknown type, so the target must have it already.
    storages = [s for s in _storages(30) if populated or s.storage_type is RemoteStorageType.UNKNOWN]
    file_servers = _file_servers(servers, plans[WorkloadCategory.MACHINE][0]) if populated else []

    apm.my_server = servers[0]
    apm.backup_servers.list.return_value = (servers, len(servers))
    apm.remote_storages.list.return_value = (storages, len(storages))
    apm.machine.workloads.list.return_value = (file_servers, len(file_servers))
    _serve(apm.machine.plans, plans[WorkloadCategory.MACHINE])
    _serve(apm.m365.plans, plans[WorkloadCategory.M365])
    _serve(apm.gws.plans, plans[WorkloadCategory.GWS])
    _serve(apm.retirement_plans, _retirement_plans(first_id + 6) if populated else [])
    _serve(apm.tiering_plans, _tiering_plans(first_id + 8) if populated else [])
    saas = [
        make_m365_tenant_info(tenant_id=TENANT_ID),
        make_m365_tenant_info(tenant_id=SECOND_TENANT_ID, name="Contoso Labs"),
        make_gws_domain_info(),
    ]
    apm.saas.list.return_value = (saas, len(saas))

    async def list_m365_rules(tenant_id: str) -> M365AutoBackupRuleListResult:
        if populated and tenant_id == TENANT_ID:
            return _m365_rules(servers[0], plans[WorkloadCategory.M365][0].plan_id)
        return _no_m365_rules()

    async def list_gws_rules(domain: str) -> GWSAutoBackupRuleListResult:
        return _gws_rules(servers[1], plans[WorkloadCategory.GWS][0].plan_id) if populated else _no_gws_rules()

    apm.m365.auto_backup_rules.list.side_effect = list_m365_rules
    apm.gws.auto_backup_rules.list.side_effect = list_gws_rules
    return apm


def source_client() -> Any:
    """The APM whose configuration is exported."""
    return _client(first_id=1, namespace_prefix="ns-source", populated=True)


def target_client(*, populated: bool = False) -> Any:
    """The APM the file is imported into; it has only what the file refers to unless *populated*."""
    apm = _client(first_id=41, namespace_prefix="ns-target", populated=populated)
    new_ids = itertools.count(60)

    async def add_storage(request: Any) -> RemoteStorageAddResult:
        storage_type = {
            "GenericS3StorageAddRequest": RemoteStorageType.S3_COMPATIBLE,
            "APVStorageAddRequest": RemoteStorageType.ACTIVE_PROTECT_VAULT,
        }.get(type(request).__name__, RemoteStorageType.AMAZON_S3)
        return RemoteStorageAddResult(
            storage=make_remote_storage(
                storage_id=uuid(next(new_ids)), name=getattr(request, "vault_name", "my-vault"),
                storage_type=storage_type,
            ),
            encryption_key="NEWKEY123" if request.encryption_enabled else None,
            relink_warning="catalog is being rebuilt" if storage_type is RemoteStorageType.ACTIVE_PROTECT_VAULT
            else None,
        )

    def create_plan(category: WorkloadCategory) -> Any:
        async def create(request: Any) -> ProtectionPlan:
            return make_protection_plan(plan_id=f"new-{category.value}-plan", name=request.name, category=category)
        return create

    apm.remote_storages.add.side_effect = add_storage
    apm.machine.plans.create.side_effect = create_plan(WorkloadCategory.MACHINE)
    apm.m365.plans.create.side_effect = create_plan(WorkloadCategory.M365)
    apm.gws.plans.create.side_effect = create_plan(WorkloadCategory.GWS)
    return apm


WRITES = (
    "remote_storages.add", "remote_storages.update",
    "machine.plans.create", "machine.plans.update",
    "m365.plans.create", "m365.plans.update",
    "gws.plans.create", "gws.plans.update",
    "retirement_plans.create", "retirement_plans.update",
    "tiering_plans.create", "tiering_plans.update",
    "machine.workloads.add_file_server", "machine.workloads.update_file_server",
    "m365.auto_backup_rules.create", "m365.auto_backup_rules.update",
    "m365.auto_backup_rules.update_collab_settings",
    "gws.auto_backup_rules.create", "gws.auto_backup_rules.update",
    "gws.auto_backup_rules.update_collab_settings",
    "gws.auto_backup_rules.update_protected_account_types",
)


def method(apm: Any, path: str) -> Any:
    """The double's method at a dotted path such as ``machine.plans.create``."""
    for name in path.split("."):
        apm = getattr(apm, name)
    return apm


def describe_calls(apm: Any) -> tuple[list[str], list[str]]:
    """(reads, writes) made through the double, one line for each value passed.

    The writes are in the order they were made. The reads are sorted, as they run concurrently.
    Arguments are named after the SDK's parameters however the script passed them.
    """
    reads: list[str] = []
    writes: list[str] = []
    for path, args, kwargs in apm.mock_calls:
        if path.startswith("__"):
            continue
        bound = inspect.signature(method(apm, path)).bind(*args, **kwargs)
        if path in WRITES:
            writes.append(path)
            for name, value in bound.arguments.items():
                writes.extend(f"    {line}" for line in _describe(name, value))
        else:
            reads.append(f"{path}({', '.join(f'{k}={_plain(v)}' for k, v in bound.arguments.items())})")
    return sorted(reads), writes


def _describe(name: str, value: Any) -> list[str]:
    if type(value).__name__.endswith("Request"):
        lines = [f"{name}: {type(value).__name__}"]
        for field in dataclasses.fields(value):
            lines.extend(f"    {line}" for line in _describe(field.name, getattr(value, field.name)))
        return lines
    if isinstance(value, tuple) and value and dataclasses.is_dataclass(value[0]):
        return [f"{name}:", *(f"    - {_plain(item)}" for item in value)]
    return [f"{name}: {_plain(value)}"]


def _plain(value: Any) -> str:
    """repr(), except that an object of the target is shown by its identity."""
    for id_field in ("backup_server_id", "storage_id", "workload_id", "uid"):
        if hasattr(value, id_field):
            return f"<{type(value).__name__} {getattr(value, id_field)}>"
    if isinstance(value, Enum):
        return str(value)
    if isinstance(value, frozenset):
        return f"{{{', '.join(map(_plain, sorted(value)))}}}"
    if isinstance(value, dict):
        return f"{{{', '.join(f'{_plain(k)}: {_plain(v)}' for k, v in value.items())}}}"
    if isinstance(value, (list, tuple)):
        return f"[{', '.join(map(_plain, value))}]"
    if isinstance(value, (datetime, time)):
        return value.isoformat()
    if dataclasses.is_dataclass(value):
        fields = ", ".join(f"{f.name}={_plain(getattr(value, f.name))}" for f in dataclasses.fields(value))
        return f"{type(value).__name__}({fields})"
    return repr(value)
