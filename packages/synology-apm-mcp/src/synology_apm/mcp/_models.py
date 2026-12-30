"""Pydantic models of the object parameters MCP tools take.

A model's docstring and its fields' descriptions are part of the tool schema agents see, so they
follow the same rules as a tool's ``description=``.
"""
from __future__ import annotations

from types import UnionType
from typing import TYPE_CHECKING, Annotated, Any, Literal, TypeAlias, Union, get_args, get_origin

from pydantic import BaseModel, ConfigDict, Field, create_model
from pydantic.fields import FieldInfo
from pydantic_core import PydanticUndefined

from synology_apm.mcp._enums import (
    BackupCopyFrequencyLiteral,
    DbActionOnErrorLiteral,
    FileServerTypeLiteral,
    GWSWorkloadTypeLiteral,
    M365WorkloadTypeLiteral,
    MachineOsTypeLiteral,
    MachineTaskScopeLiteral,
    MachineWorkloadTypeLiteral,
    MssqlLogSettingLiteral,
    OracleLogSettingLiteral,
    RemoteStorageTypeLiteral,
    RetentionTypeLiteral,
    ScheduleFrequencyLiteral,
    WeekDayLiteral,
)


class Input(BaseModel):
    """Base of every input object: unknown keys are rejected."""

    model_config = ConfigDict(extra="forbid")


class Section(Input):
    """An object of settings. An update lays a given section over the current one, key by key."""


class Value(Input):
    """An object that an update replaces whole when it is given: a list item or a reference."""


Id = Annotated[str, Field(min_length=1)]
ClockTime = Annotated[str, Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")]
Hour = Annotated[int, Field(ge=0, le=23)]

_READ_ONLY = {"readOnly": True}


def read_only(text: str) -> Any:
    """A server-owned field: any value is accepted, so that a get result can be sent back, and none is sent."""
    return Field(default=None, description=f"Read-only. {text}", json_schema_extra=dict(_READ_ONLY))


def write_only(text: str, default: Any = PydanticUndefined) -> Any:
    """A field that is sent and that no get result shows."""
    return Field(default=default, description=f"Write-only. {text}", json_schema_extra={"writeOnly": True})


def is_read_only(field: FieldInfo) -> bool:
    return field.json_schema_extra == _READ_ONLY


_FIXED_PREFIX = "Fixed when created."


def fixed(text: str, default: Any = PydanticUndefined) -> Any:
    """A field that is set when the resource is created. An update accepts it with its current value only."""
    return Field(default=default, description=f"{_FIXED_PREFIX} {text}")


def is_fixed(field: FieldInfo) -> bool:
    return (field.description or "").startswith(_FIXED_PREFIX)


def section_of(annotation: Any) -> type[Section] | None:
    """The section a field of this type holds, also when it can be null; None for any other type."""
    if get_origin(annotation) in (Union, UnionType):
        return next(filter(None, map(section_of, get_args(annotation))), None)
    return annotation if isinstance(annotation, type) and issubclass(annotation, Section) else None


def changes_of(model: type[Section]) -> type[Section]:
    """The update form of a create model: the same fields, none required, none with a default.

    A field that holds a section takes that section's update form; one that holds a Value keeps its
    type. ``model_dump(exclude_unset=True)`` of an instance is what the caller sent. Validators are
    not carried over: the models have none.
    """
    fields: dict[str, Any] = {}
    for name, info in model.model_fields.items():
        if is_read_only(info):
            fields[name] = Annotated[info.annotation, info]
            continue
        annotation: Any = info.annotation
        section = section_of(annotation)
        if section is not None:
            annotation = changes_of(section) | None if annotation is not section else changes_of(section)
        # A factory, because a plain default would be shown in the schema as the value an omitted
        # field takes.
        omitted = Field(
            default_factory=lambda: None, description=info.description, json_schema_extra=info.json_schema_extra,
        )
        fields[name] = Annotated[(annotation, *info.metadata, omitted)]
    return create_model(
        model.__name__.replace("Input", "Changes"), __base__=Section, __doc__=model.__doc__, **fields,
    )


# ── Workload keys ─────────────────────────────────────────────────────────────


class MachineWorkloadKey(Input):
    """Key of a machine workload, as given in `key` by list_machine_workloads and get_workload."""

    category: Literal["machine"]
    workload_id: Id
    namespace: Id


class M365WorkloadKey(Input):
    """Key of a Microsoft 365 workload, as given in `key` by list_m365_workloads and get_workload."""

    category: Literal["m365"]
    workload_id: Id
    namespace: Id
    tenant_id: Id
    workload_type: M365WorkloadTypeLiteral


class GWSWorkloadKey(Input):
    """Key of a Google Workspace workload, as given in `key` by list_gws_workloads and get_workload."""

    category: Literal["gws"]
    workload_id: Id
    namespace: Id
    domain: Id
    workload_type: GWSWorkloadTypeLiteral


WorkloadKey: TypeAlias = Annotated[
    MachineWorkloadKey | M365WorkloadKey | GWSWorkloadKey, Field(discriminator="category")
]


# ── Protection plans ──────────────────────────────────────────────────────────


class GfsRetentionInput(Section):
    daily_versions: int = Field(ge=0)
    weekly_versions: int = Field(ge=0)
    monthly_versions: int = Field(ge=0)
    yearly_versions: int = Field(ge=0)


_DAYS_DESC = "Days to keep versions. Required, at least 1, for keep_days; used by keep_advanced."


class RetentionInput(Section):
    retention_type: RetentionTypeLiteral
    days: int | None = Field(default=None, ge=0, description=_DAYS_DESC)
    versions: int | None = Field(
        default=None, ge=0,
        description="Versions to keep. Required, at least 1, for keep_versions; used by keep_advanced.",
    )
    gfs: GfsRetentionInput | None = Field(default=None, description="Required for keep_advanced.")


class PolicyRetentionInput(RetentionInput):
    retention_type: RetentionTypeLiteral = "keep_days"
    days: int | None = Field(default=30, ge=0, description=_DAYS_DESC)


_WEEKDAYS_DESC = "Days a weekly schedule runs; at least one for weekly."
_START_TIME_DESC = "HH:MM. For hourly only the minute counts. null for manual."


class ScheduleInput(Section):
    frequency: ScheduleFrequencyLiteral
    weekdays: list[WeekDayLiteral] = Field(default_factory=list, description=_WEEKDAYS_DESC)
    start_time: ClockTime | None = Field(default=None, description=_START_TIME_DESC)


class PolicyScheduleInput(ScheduleInput):
    frequency: ScheduleFrequencyLiteral = "daily"
    start_time: ClockTime | None = Field(default="02:00", description=_START_TIME_DESC)


class BackupCopyScheduleInput(Section):
    frequency: BackupCopyFrequencyLiteral
    weekdays: list[WeekDayLiteral] = Field(default_factory=list, description=_WEEKDAYS_DESC)
    start_time: ClockTime | None = Field(default=None, description="HH:MM. null for after_backup.")


class PolicyInput(Section):
    retention: PolicyRetentionInput = Field(default_factory=PolicyRetentionInput)
    schedule: PolicyScheduleInput = Field(
        default_factory=PolicyScheduleInput,
        description="Never null.",
    )


class BackupCopyDestinationInput(Value):
    """Where copies go. Replaced whole on update."""

    is_remote_storage: bool = Field(description="true: a remote storage. false: a backup server.")
    identifier: Id = Field(
        description="A remote storage's storage_id (list_remote_storages), or a backup server's namespace "
                    "(list_backup_servers).",
    )
    name: Any = read_only("Name of the destination.")
    endpoint: Any = read_only("Address of the destination.")
    vault: Any = read_only("Vault of the destination.")


class BackupCopyPolicyInput(Section):
    destination: BackupCopyDestinationInput
    retention: RetentionInput
    schedule: BackupCopyScheduleInput


class PlanInput(Section):
    plan_id: str | None = read_only("The plan's id. On update it must equal plan_id when given.")
    name: Id
    description: str = ""
    is_immutable: bool = Field(default=False, description="Immutable backups; requires retention_type keep_days.")
    run_schedule_by_controller_time: bool = False
    policy: PolicyInput = Field(default_factory=PolicyInput)
    backup_copy_policy: BackupCopyPolicyInput | None = Field(default=None, description="null: no Backup Copy.")
    workload_count: Any = read_only("Workloads the plan is applied to.")
    successful_workload_count: Any = read_only("Workloads whose last backup succeeded.")
    unsuccessful_workload_count: Any = read_only(
        "Workloads without a successful last backup, including those never backed up."
    )
    backup_copy_status: Any = read_only("State of Backup Copy.")


class VmConfigInput(Section):
    enable_app_aware_bkp: bool = True
    enable_verification: bool = False
    verification_video_duration_seconds: int = Field(default=120, gt=0)
    enable_datastore_usage_detection: bool = False
    datastore_min_free_space_percent: int = Field(default=10, ge=0, le=100)


class PcConfigInput(Section):
    shutdown_after_backup: bool = False
    wake_for_backup: bool = False
    prevent_sleep_during_backup: bool = False


class PsConfigInput(Section):
    enable_app_aware_bkp: bool = True
    enable_verification: bool = False
    verification_video_duration_seconds: int = Field(default=120, gt=0)
    shutdown_after_backup: bool = False
    wake_for_backup: bool = False
    prevent_sleep_during_backup: bool = False


class DbConfigInput(Section):
    action_on_error: DbActionOnErrorLiteral = "continue"
    mssql_log_setting: MssqlLogSettingLiteral = "do_not_truncate"
    oracle_log_setting: OracleLogSettingLiteral = "do_not_delete"


class BackupWindowInput(Section):
    enabled: bool = Field(
        default=False, description="Whether allowed_hours applies. Required when an update sets a window over null.",
    )
    allowed_hours: dict[WeekDayLiteral, list[Hour]] = Field(
        default_factory=dict,
        description="Hours (0-23) in which backups may start, per day. A day that is absent allows none. "
                    "Replaced whole on update. Ignored while enabled is false.",
    )


class EventTriggerInput(Value):
    on_sign_out: bool = False
    on_lock: bool = False
    on_startup: bool = False
    min_interval_seconds: int = Field(
        default=3600, gt=0, description="Least time between two event backups; whole minutes count.",
    )


class TaskScheduleInput(Value):
    time_schedule: ScheduleInput | None = None
    event_trigger: EventTriggerInput | None = Field(
        default=None, description="PC tasks only. At least one of its three events is true.",
    )


class TaskInput(Value):
    """One task of a machine plan. A task list is complete: omitted keys of a task take the defaults shown."""

    workload_type: MachineWorkloadTypeLiteral
    os_type: MachineOsTypeLiteral = Field(description="pc: windows or mac. ps: windows or linux. vm, fs: none.")
    scope: MachineTaskScopeLiteral | None = Field(
        default=None,
        description="What a pc or ps task backs up. Give it for every pc and ps task: omitted or null, the task "
                    "names no scope, not even entire_machine. vm and fs tasks take none.",
    )
    custom_volumes: list[str] = Field(default_factory=list, description="Only with scope custom_volume.")
    include_external_drives: bool = False
    include_boot_partition: bool = True
    use_main_schedule: bool = True
    schedule: TaskScheduleInput | None = Field(
        default=None, description="Required when use_main_schedule is false; null otherwise.",
    )


class MachinePlanInput(PlanInput):
    """A machine protection plan, in the shape get_protection_plan returns."""

    category: Literal["machine"] = fixed("Always machine for this tool.", default="machine")
    vm_config: VmConfigInput | None = Field(default=None, description="null: the default VM settings.")
    pc_config: PcConfigInput | None = Field(default=None, description="null: the default PC settings.")
    ps_config: PsConfigInput | None = Field(default=None, description="null: the default physical server settings.")
    db_config: DbConfigInput | None = Field(default=None, description="null: database backup is off.")
    backup_window: BackupWindowInput | None = Field(
        default=None, description="null: backups may start at any time.",
    )
    tasks: list[TaskInput] | None = Field(
        default=None,
        description="null: the default tasks, one per machine type and OS, each on the plan's schedule. A list is "
                    "replaced whole on update and holds at least one task for each of pc/windows, pc/mac, "
                    "ps/windows, ps/linux, fs/none, vm/none (exactly one for fs and for vm).",
    )


_MACHINE_ONLY = "Machine plans only; always null."


class _SaasPlanInput(PlanInput):
    vm_config: None = Field(default=None, description=_MACHINE_ONLY)
    pc_config: None = Field(default=None, description=_MACHINE_ONLY)
    ps_config: None = Field(default=None, description=_MACHINE_ONLY)
    db_config: None = Field(default=None, description=_MACHINE_ONLY)
    backup_window: None = Field(default=None, description=_MACHINE_ONLY)
    tasks: None = Field(default=None, description=_MACHINE_ONLY)


class M365PlanInput(_SaasPlanInput):
    """A Microsoft 365 protection plan, in the shape get_protection_plan returns."""

    category: Literal["m365"] = fixed("Always m365 for this tool.", default="m365")


class GWSPlanInput(_SaasPlanInput):
    """A Google Workspace protection plan, in the shape get_protection_plan returns."""

    category: Literal["gws"] = fixed("Always gws for this tool.", default="gws")


# ── Retirement and tiering plans ──────────────────────────────────────────────


class RetirementRetentionInput(Section):
    days: int | None = Field(
        default=None, description="Days to keep versions after retirement. null: keep all versions.",
    )
    keep_latest_version: bool = Field(default=True, description="Keep the newest version even after days have passed.")


class RetirementPlanInput(Section):
    """A retirement plan, in the shape get_retirement_plan returns."""

    plan_id: str | None = read_only("The plan's id. On update it must equal plan_id when given.")
    name: Id
    description: str = ""
    retention: RetirementRetentionInput = Field(default_factory=RetirementRetentionInput)
    workload_count: Any = read_only("Workloads the plan is applied to.")
    run_schedule_by_controller_time: bool = False


class TieringDestinationInput(Value):
    """The remote storage versions are moved to. Replaced whole on update."""

    identifier: Id = Field(description="The remote storage's storage_id (list_remote_storages).")
    is_remote_storage: Any = read_only("Always true for a tiering plan.")
    name: Any = read_only("Name of the storage.")
    endpoint: Any = read_only("Address of the storage.")
    vault: Any = read_only("Vault of the storage.")


class TieringPlanInput(Section):
    """A tiering plan, in the shape get_tiering_plan returns."""

    plan_id: str | None = read_only("The plan's id. On update it must equal plan_id when given.")
    name: Id
    description: str = ""
    tiering_after_days: int = Field(description="Versions older than this many days are moved.")
    destination: TieringDestinationInput
    server_count: Any = read_only("Backup servers the plan is applied to.")
    tiering_status: Any = read_only("State of tiering.")
    run_schedule_by_controller_time: bool = False
    daily_check_time: ClockTime = Field(default="20:00", description="Time of the daily check, HH:MM.")


if TYPE_CHECKING:  # a type checker cannot follow a model built at run time
    MachinePlanChanges: TypeAlias = Section
    M365PlanChanges: TypeAlias = Section
    GWSPlanChanges: TypeAlias = Section
    RetirementPlanChanges: TypeAlias = Section
    TieringPlanChanges: TypeAlias = Section
else:
    MachinePlanChanges = changes_of(MachinePlanInput)
    M365PlanChanges = changes_of(M365PlanInput)
    GWSPlanChanges = changes_of(GWSPlanInput)
    RetirementPlanChanges = changes_of(RetirementPlanInput)
    TieringPlanChanges = changes_of(TieringPlanInput)


# ── Remote storage ────────────────────────────────────────────────────────────


class RemoteStorageInput(Section):
    """A remote storage, in the shape get_remote_storage returns, plus its write-only credentials."""

    storage_id: str | None = read_only("The storage's id. On update it must equal storage_id when given.")
    name: Any = read_only("Display name. APM assigns it, and it cannot be changed.")
    storage_type: RemoteStorageTypeLiteral = fixed(
        "unknown is only ever reported, never accepted for a new storage.",
    )
    device_model: Any = read_only("Device model.")
    endpoint: str = Field(
        default="",
        description="s3_compatible: full URL. active_protect_vault: host:port. Not used by other types.",
    )
    status: Any = read_only("Connection status.")
    used_bytes: Any = read_only("Used space.")
    remaining_bytes: Any = read_only("Free space.")
    encryption_enabled: bool = fixed("Client-side encryption.", False)
    vault_name: str = fixed("Bucket; for azure_blob types the container. Not used by active_protect_vault.", "")
    account_name: str = fixed("Storage account; azure_blob types only.", "")
    client_id: str = Field(default="", description="Application (client) ID; azure_blob types only.")
    access_key: str = write_only(
        "Access key; every type except azure_blob types. Required on every update of those types.", "",
    )
    secret_key: str = write_only(
        "Secret key; every type except azure_blob types. Required on every update of those types.", "",
    )
    tenant_id: str = write_only(
        "Directory (tenant) ID; azure_blob types only. Required on every update of those types.", "",
    )
    client_secret: str = write_only(
        "Client secret; azure_blob types only. Required on every update of those types.", "",
    )
    trust_self_signed: bool = write_only(
        "true: fetch and trust the endpoint's self-signed certificate during this call. s3_compatible and "
        "active_protect_vault only. Required on every update of those types.", False,
    )
    relink_encryption_key: str = write_only(
        "Create only. The saved key of a previously encrypted vault that is added again.", "",
    )
    unmanaged_retirement_plan_id: str = write_only(
        "Create only. The plan_id of a retirement plan (list_retirement_plans) for backup catalogs already in "
        "the vault that this APM does not manage.", "",
    )


if TYPE_CHECKING:
    RemoteStorageChanges: TypeAlias = Section
else:
    RemoteStorageChanges = changes_of(RemoteStorageInput)


# ── Auto-backup rules and collaboration settings ──────────────────────────────

_GROUP_IDS_DESC = "Replaced whole on update; [] clears."


class M365AutoBackupRuleInput(Section):
    """An M365 auto-backup rule, in the shape of an entry of list_m365_auto_backup_rules' rules."""

    uid: str | None = read_only("The rule's id. On update it must equal rule_uid when given.")
    namespace: Id = fixed("Namespace of the backup server the rule uses.")
    tenant_id: str | None = read_only("The tenant. It must equal tenant_id when given.")
    plan_id: Id = Field(description="Protection plan applied to matched workloads.")
    exchange_group_ids: list[str] = Field(default_factory=list, description=_GROUP_IDS_DESC)
    onedrive_group_ids: list[str] = Field(default_factory=list, description=_GROUP_IDS_DESC)
    chat_group_ids: list[str] = Field(default_factory=list, description=_GROUP_IDS_DESC)


class GWSAutoBackupRuleInput(Section):
    """A GWS auto-backup rule, in the shape of an entry of list_gws_auto_backup_rules' rules."""

    uid: str | None = read_only("The rule's id. On update it must equal rule_uid when given.")
    namespace: Id = fixed("Namespace of the backup server the rule uses.")
    domain: str | None = read_only("The domain. It must equal domain when given.")
    plan_id: Id = Field(description="Protection plan applied to matched workloads.")
    mail_group_ids: list[str] = Field(default_factory=list, description=_GROUP_IDS_DESC)
    calendar_group_ids: list[str] = Field(default_factory=list, description=_GROUP_IDS_DESC)
    contact_group_ids: list[str] = Field(default_factory=list, description=_GROUP_IDS_DESC)
    drive_group_ids: list[str] = Field(default_factory=list, description=_GROUP_IDS_DESC)


class CollabServiceInput(Section):
    plan_id: str = Field(default="", description='Protection plan for the service. "" turns the service off.')
    namespace: str = Field(default="", description="Namespace of the backup server. Required with plan_id.")
    enabled: bool | None = read_only(
        "true when plan_id is set. Accepted with its current value, or if it agrees with plan_id.",
    )


class M365CollabSettingsInput(Section):
    """The collab_settings object of list_m365_auto_backup_rules."""

    group_exchange: CollabServiceInput = Field(
        default_factory=CollabServiceInput, description="Microsoft 365 Groups.",
    )
    mysite: CollabServiceInput = Field(
        default_factory=CollabServiceInput, description="SharePoint personal sites.",
    )
    sharepoint: CollabServiceInput = Field(default_factory=CollabServiceInput, description="SharePoint sites.")
    teams: CollabServiceInput = Field(default_factory=CollabServiceInput, description="Teams.")


class SharedDriveSettingInput(Section):
    """The shared_drive_setting object of list_gws_auto_backup_rules."""

    plan_id: str = Field(default="", description='Protection plan for shared drives. "" turns the service off.')
    namespace: str = Field(default="", description="Namespace of the backup server. Required with plan_id.")
    backup_user_id: str = Field(
        default="", description='Google user that performs the backup. "": chosen by APM.',
    )
    enabled: bool | None = read_only(
        "true when plan_id is set. Accepted with its current value, or if it agrees with plan_id.",
    )


if TYPE_CHECKING:
    M365AutoBackupRuleChanges: TypeAlias = Section
    GWSAutoBackupRuleChanges: TypeAlias = Section
    M365CollabSettingsChanges: TypeAlias = Section
    SharedDriveSettingChanges: TypeAlias = Section
else:
    M365AutoBackupRuleChanges = changes_of(M365AutoBackupRuleInput)
    GWSAutoBackupRuleChanges = changes_of(GWSAutoBackupRuleInput)
    M365CollabSettingsChanges = changes_of(M365CollabSettingsInput)
    SharedDriveSettingChanges = changes_of(SharedDriveSettingInput)


# ── File servers ──────────────────────────────────────────────────────────────


class FileServerSelectorInput(Value):
    path: str = Field(description='Path to back up. "": the whole file server.')
    excluded_paths: list[str] = Field(default_factory=list)


class FileServerConfigInput(Section):
    """A file server's connection and scope, in the shape of fs_config in get_workload."""

    host_ip: Id
    host_port: int = Field(default=445, ge=1, le=65535)
    server_type: FileServerTypeLiteral = fixed(
        "unknown is only ever reported, never accepted for a new file server.",
    )
    login_user: Id
    login_password: str = write_only(
        "Required when adding. On update, omitted keeps the stored password.", "",
    )
    enable_vss: bool = Field(default=False, description="smb only; ignored for other types.")
    connection_timeout_seconds: int = Field(default=180, gt=0)
    selectors: list[FileServerSelectorInput] = Field(
        default_factory=lambda: [FileServerSelectorInput(path="")], min_length=1,
        description="What to back up. Replaced whole on update.",
    )


if TYPE_CHECKING:
    FileServerConfigChanges: TypeAlias = Section
else:
    FileServerConfigChanges = changes_of(FileServerConfigInput)
