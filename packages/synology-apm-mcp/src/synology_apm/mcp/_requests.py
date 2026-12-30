"""From the objects a write tool is given to the SDK's request objects.

An update is laid over the resource's current state first, so a converter always gets a complete
object. Nothing here awaits or uses the client: a tool fetches what a request needs and hands it over.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import time, timedelta
from typing import Any, TypeVar, get_args

from pydantic import ValidationError
from pydantic.fields import FieldInfo

from synology_apm.mcp._enums import FileServerTypeLiteral, RemoteStorageTypeLiteral, WeekDayLiteral
from synology_apm.mcp._errors import InvalidArgumentError, argument_path, invalid_argument_from
from synology_apm.mcp._helpers import is_given
from synology_apm.mcp._models import (
    BackupCopyPolicyInput,
    BackupCopyScheduleInput,
    BackupWindowInput,
    DbConfigInput,
    EventTriggerInput,
    FileServerConfigInput,
    GWSAutoBackupRuleInput,
    GWSPlanInput,
    M365AutoBackupRuleInput,
    M365CollabSettingsInput,
    M365PlanInput,
    MachinePlanInput,
    PlanInput,
    RemoteStorageInput,
    RetentionInput,
    RetirementPlanInput,
    ScheduleInput,
    Section,
    SharedDriveSettingInput,
    TaskInput,
    TieringPlanInput,
    is_fixed,
    is_read_only,
    section_of,
)
from synology_apm.sdk import (
    AccessKeyStorageUpdateRequest,
    AmazonS3ChinaStorageAddRequest,
    AmazonS3StorageAddRequest,
    APVStorageAddRequest,
    AzureBlobChinaStorageAddRequest,
    AzureBlobStorageAddRequest,
    AzureBlobStorageUpdateRequest,
    BackupCopyConfig,
    BackupServer,
    C2ObjectStorageAddRequest,
    DbActionOnError,
    EventTriggerConfig,
    FileServerAddRequest,
    FileServerPathSelector,
    FileServerType,
    FileServerUpdateRequest,
    GenericS3StorageAddRequest,
    GFSRetention,
    GWSPlanCreateRequest,
    GWSSharedDriveSetting,
    M365CollabServiceSetting,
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
    ProtectionRetentionPolicy,
    ProtectionSchedule,
    RemoteStorage,
    RetentionType,
    RetirementPlanCreateRequest,
    ScheduleFrequency,
    TieringPlanCreateRequest,
    WasabiCloudStorageAddRequest,
    WeekDay,
)

_SectionT = TypeVar("_SectionT", bound=Section)


# ── Updates ───────────────────────────────────────────────────────────────────


def given_fields(parameter: str, changes: Section) -> dict[str, Any]:
    """What the caller put in an update object, or raise InvalidArgumentError if nothing in it can change.

    A section without a field counts here: whether it changes anything depends on the current state, so
    ``updated_input()`` decides that.
    """
    given = changes.model_dump(mode="json", exclude_unset=True)
    if not any(_can_change(field) for name, field in type(changes).model_fields.items() if name in given):
        raise _nothing_to_change(parameter)
    return given


def _nothing_to_change(parameter: str) -> InvalidArgumentError:
    return InvalidArgumentError(parameter, "No field to change was given.")


def _can_change(field: FieldInfo) -> bool:
    """Whether an update can give the field another value; one that is always null has only that."""
    return not (is_read_only(field) or is_fixed(field) or field.annotation is type(None))


def _names_a_change(given: dict[str, Any], current: dict[str, Any], model: type[Section]) -> bool:
    """Whether an update object holds a field that can change, itself or in one of its sections.

    A section laid over null is a change also when it is empty: it sets the section.
    """
    for name, value in given.items():
        field = model.model_fields[name]
        if not _can_change(field):
            continue
        section, current_value = section_of(field.annotation), current.get(name)
        if section is None or not isinstance(value, dict) or not isinstance(current_value, dict):
            return True
        if _names_a_change(value, current_value, section):
            return True
    return False


def check_self_id(parameter: str, given: dict[str, Any], name: str, address: str) -> None:
    """Raise InvalidArgumentError if an update object names another resource than the call addresses.

    An id given as null names none.
    """
    if given.get(name) is not None and given[name] != address:
        argument = f"{parameter}.{name}"
        raise InvalidArgumentError(argument, f"{argument} is {given[name]!r}, but this call addresses {address!r}.")


def check_fixed(
    parameter: str, resource: str, model: type[Section], given: dict[str, Any], current: dict[str, Any]
) -> None:
    """Raise InvalidArgumentError if an update object changes a field that is fixed when the resource is created."""
    for name, value in given.items():
        if is_fixed(model.model_fields[name]) and value != current.get(name):
            argument = f"{parameter}.{name}"
            raise InvalidArgumentError(
                argument, f"{argument} is fixed when the {resource} is created and cannot be changed.",
            )


def _check_known_type(argument: str, value: str, literal: Any) -> None:
    """Raise InvalidArgumentError if a new resource is given the type that stands for one not recognised."""
    if value == "unknown":
        choices = ", ".join(choice for choice in get_args(literal) if choice != value)
        raise InvalidArgumentError(
            argument, f"unknown is reported for a type this server does not recognise. Choose one of: {choices}.",
        )


def overlay(current: dict[str, Any], given: dict[str, Any], model: type[Section]) -> dict[str, Any]:
    """Lay the given fields over the current ones; only a section over a section goes key by key."""
    result = dict(current)
    for name, value in given.items():
        section = section_of(model.model_fields[name].annotation)
        if section is not None and isinstance(value, dict) and isinstance(result.get(name), dict):
            result[name] = overlay(result[name], value, section)
        else:
            result[name] = value
    return result


def updated_input(
    parameter: str, current: dict[str, Any], given: dict[str, Any], model: type[_SectionT]
) -> _SectionT:
    """The complete object an update asks for: the given fields laid over the current state.

    Raises InvalidArgumentError if nothing would change, or if the result is not one the create model accepts.
    """
    if not _names_a_change(given, current, model):
        raise _nothing_to_change(parameter)

    def explain(location: tuple[int | str, ...], problem: str) -> str:
        if _is_given(location, given):
            return problem
        value: Any = current
        for depth, part in enumerate(location[:-1], start=1):
            value = value.get(part) if isinstance(value, dict) else value
            if value is None:
                return _required_to_turn_on(argument_path(parameter, location[:depth]))
        return f"{problem}. This is the current value, which cannot be sent back: give this field."

    try:
        return model.model_validate(overlay(current, given, model))
    except ValidationError as exc:
        raise invalid_argument_from(exc, root=parameter, explain=explain) from None


def _required_to_turn_on(section: str) -> str:
    return f"Field required to turn on {section}, which is null now"


def _is_given(location: tuple[int | str, ...], given: Any) -> bool:
    """Whether the caller gave the value at a path, itself or as part of a value given whole."""
    for part in location:
        if not isinstance(given, dict):
            return True
        if part not in given:
            return False
        given = given[part]
    return True


# ── Protection plans ──────────────────────────────────────────────────────────


def _weekday(name: WeekDayLiteral) -> WeekDay:
    return WeekDay[name.upper()]


def _schedule(schedule: ScheduleInput | BackupCopyScheduleInput) -> ProtectionSchedule:
    weekdays: Sequence[WeekDayLiteral] = schedule.weekdays
    return ProtectionSchedule(
        frequency=ScheduleFrequency(schedule.frequency),
        start_time=time.fromisoformat(schedule.start_time) if schedule.start_time is not None else None,
        weekdays=tuple(sorted(set(map(_weekday, weekdays)), key=lambda day: day.value)),
    )


# The field each of these retention types cannot do without.
_REQUIRED_BY_RETENTION = {"keep_days": "days", "keep_versions": "versions", "keep_advanced": "gfs"}


def _retention(retention: RetentionInput, path: str) -> ProtectionRetentionPolicy:
    required = _REQUIRED_BY_RETENTION.get(retention.retention_type)
    if required is not None:
        value = getattr(retention, required)
        if value is None or value == 0:
            least = "" if value is None else " to be at least 1"
            raise InvalidArgumentError(
                f"{path}.{required}", f"retention_type {retention.retention_type} requires {required}{least}.",
            )
    return ProtectionRetentionPolicy(
        retention_type=RetentionType(retention.retention_type),
        days=retention.days,
        versions=retention.versions,
        gfs=GFSRetention(**retention.gfs.model_dump()) if retention.gfs is not None else None,
    )


def backup_copy_config(policy: BackupCopyPolicyInput, destination: BackupServer | RemoteStorage) -> BackupCopyConfig:
    """``destination`` is what ``policy.destination`` names."""
    return BackupCopyConfig(
        destination=destination,
        retention=_retention(policy.retention, "plan.backup_copy_policy.retention"),
        schedule=_schedule(policy.schedule),
    )


def _db_config(config: DbConfigInput) -> MachineDbConfig:
    return MachineDbConfig(
        action_on_error=DbActionOnError(config.action_on_error),
        mssql_log_setting=MssqlLogSetting(config.mssql_log_setting),
        oracle_log_setting=OracleLogSetting(config.oracle_log_setting),
    )


def check_new_backup_window(given: dict[str, Any], current: dict[str, Any]) -> None:
    """Raise InvalidArgumentError if an update sets a backup window without saying whether it is on.

    The create default, off, would leave the hours that were given without effect.
    """
    window = given.get("backup_window")
    if isinstance(window, dict) and "enabled" not in window and current.get("backup_window") is None:
        argument = "plan.backup_window.enabled"
        raise InvalidArgumentError(argument, f"{argument}: {_required_to_turn_on('plan.backup_window')}")


def _backup_window(window: BackupWindowInput) -> MachineBackupWindow:
    return MachineBackupWindow(
        window.enabled, {_weekday(day): frozenset(hours) for day, hours in window.allowed_hours.items()},
    )


def _event_trigger(trigger: EventTriggerInput, path: str) -> EventTriggerConfig:
    try:
        min_interval = timedelta(seconds=trigger.min_interval_seconds)
    except OverflowError:
        argument = f"{path}.min_interval_seconds"
        raise InvalidArgumentError(argument, f"{argument} is out of range: {trigger.min_interval_seconds}.") from None
    return EventTriggerConfig(
        on_sign_out=trigger.on_sign_out, on_lock=trigger.on_lock, on_startup=trigger.on_startup,
        min_interval=min_interval,
    )


def _task(task: TaskInput, path: str) -> MachineTaskConfig:
    schedule = None
    if task.schedule is not None:
        time_schedule, event_trigger = task.schedule.time_schedule, task.schedule.event_trigger
        schedule = MachineTaskSchedule(
            time_schedule=_schedule(time_schedule) if time_schedule is not None else None,
            event_trigger=(
                _event_trigger(event_trigger, f"{path}.schedule.event_trigger") if event_trigger is not None else None
            ),
        )
    return MachineTaskConfig(
        workload_type=MachineWorkloadType(task.workload_type),
        os_type=MachineOsType(task.os_type),
        scope=MachineTaskScope(task.scope) if task.scope is not None else None,
        custom_volumes=tuple(task.custom_volumes),
        include_external_drives=task.include_external_drives,
        include_boot_partition=task.include_boot_partition,
        use_main_schedule=task.use_main_schedule,
        schedule=schedule,
    )


def _shared_plan_fields(plan: PlanInput) -> dict[str, Any]:
    """What the plan requests of all categories have."""
    return {
        "name": plan.name,
        "retention": _retention(plan.policy.retention, "plan.policy.retention"),
        "schedule": _schedule(plan.policy.schedule),
        "description": plan.description,
        "is_immutable": plan.is_immutable,
        "run_schedule_by_controller_time": plan.run_schedule_by_controller_time,
    }


def machine_plan_request(plan: MachinePlanInput, backup_copy: BackupCopyConfig | None) -> MachinePlanCreateRequest:
    return MachinePlanCreateRequest(
        **_shared_plan_fields(plan),
        vm_config=MachineVmConfig(**plan.vm_config.model_dump()) if plan.vm_config is not None else None,
        pc_config=MachinePcConfig(**plan.pc_config.model_dump()) if plan.pc_config is not None else None,
        ps_config=MachinePsConfig(**plan.ps_config.model_dump()) if plan.ps_config is not None else None,
        db_config=_db_config(plan.db_config) if plan.db_config is not None else None,
        backup_window=_backup_window(plan.backup_window) if plan.backup_window is not None else None,
        tasks=(
            tuple(_task(task, f"plan.tasks[{index}]") for index, task in enumerate(plan.tasks))
            if plan.tasks is not None else None
        ),
        backup_copy=backup_copy,
    )


def m365_plan_request(plan: M365PlanInput, backup_copy: BackupCopyConfig | None) -> M365PlanCreateRequest:
    return M365PlanCreateRequest(**_shared_plan_fields(plan), backup_copy=backup_copy)


def gws_plan_request(plan: GWSPlanInput, backup_copy: BackupCopyConfig | None) -> GWSPlanCreateRequest:
    return GWSPlanCreateRequest(**_shared_plan_fields(plan), backup_copy=backup_copy)


# ── Retirement and tiering plans ──────────────────────────────────────────────


def retirement_plan_request(plan: RetirementPlanInput) -> RetirementPlanCreateRequest:
    return RetirementPlanCreateRequest(
        name=plan.name,
        retention_days=plan.retention.days,
        description=plan.description,
        keep_latest_version=plan.retention.keep_latest_version,
        run_schedule_by_controller_time=plan.run_schedule_by_controller_time,
    )


def tiering_plan_request(plan: TieringPlanInput, destination: RemoteStorage) -> TieringPlanCreateRequest:
    """``destination`` is the storage that ``plan.destination.identifier`` names."""
    return TieringPlanCreateRequest(
        name=plan.name,
        tiering_after_days=plan.tiering_after_days,
        destination=destination,
        daily_check_time=time.fromisoformat(plan.daily_check_time),
        description=plan.description,
        run_schedule_by_controller_time=plan.run_schedule_by_controller_time,
    )


# ── Remote storage ────────────────────────────────────────────────────────────

StorageAddRequest = (
    GenericS3StorageAddRequest
    | APVStorageAddRequest
    | AmazonS3StorageAddRequest
    | AmazonS3ChinaStorageAddRequest
    | C2ObjectStorageAddRequest
    | WasabiCloudStorageAddRequest
    | AzureBlobStorageAddRequest
    | AzureBlobChinaStorageAddRequest
)

_KEYS = ("access_key", "secret_key")
_ENDPOINT = ("endpoint", "trust_self_signed")
_AZURE_CREDENTIALS = ("tenant_id", "client_id", "client_secret")
_BUCKET = (*_KEYS, "vault_name")
_CONTAINER = (*_AZURE_CREDENTIALS, "account_name", "vault_name")

# The request class of each type, and the fields the type uses besides those every type takes.
_STORAGE_TYPES: dict[str, tuple[Callable[..., StorageAddRequest], tuple[str, ...]]] = {
    "s3_compatible": (GenericS3StorageAddRequest, (*_BUCKET, *_ENDPOINT)),
    "active_protect_vault": (APVStorageAddRequest, (*_KEYS, *_ENDPOINT)),
    "amazon_s3": (AmazonS3StorageAddRequest, _BUCKET),
    "amazon_s3_china": (AmazonS3ChinaStorageAddRequest, _BUCKET),
    "c2_object_storage": (C2ObjectStorageAddRequest, _BUCKET),
    "wasabi": (WasabiCloudStorageAddRequest, _BUCKET),
    "azure_blob": (AzureBlobStorageAddRequest, _CONTAINER),
    "azure_blob_china": (AzureBlobChinaStorageAddRequest, _CONTAINER),
}
_ENDPOINT_TYPES = ("s3_compatible", "active_protect_vault")
_AZURE_TYPES = ("azure_blob", "azure_blob_china")
_ONLY_WHEN_ADDED = ("relink_encryption_key", "unmanaged_retirement_plan_id")


def _storage_paths(names: Sequence[str]) -> str:
    return ", ".join(f"storage.{name}" for name in names)


def _reject_unused(
    storage_type: str, used: Sequence[str], given: Mapping[str, Any], current: Mapping[str, Any]
) -> None:
    """Raise InvalidArgumentError if a field the storage type does not use is given.

    One that repeats the storage's current value asks for no change, and neither does false.
    """
    unused = [
        name for name, value in given.items()
        if name not in used and is_given(value) and value is not False and value != current.get(name)
    ]
    if unused:
        raise InvalidArgumentError(
            f"storage.{unused[0]}",
            f"{_storage_paths(unused)}: no effect on {storage_type} storage, "
            f"which takes {_storage_paths(sorted(used))}.",
        )


def _blank(fields: Mapping[str, str]) -> list[str]:
    """The names of these fields that are empty or blank."""
    return [name for name, value in fields.items() if not value.strip()]


def _missing_error(prefix: str, missing: Sequence[str], reasons: Sequence[str] = ()) -> InvalidArgumentError:
    """The error that names every missing field, followed by why each kind of them is needed."""
    message = f"{prefix} storage requires: {_storage_paths(missing)}."
    return InvalidArgumentError(f"storage.{missing[0]}", " ".join([message, *reasons]))


def storage_add_request(storage: RemoteStorageInput) -> StorageAddRequest:
    """The request without its retirement plan, which the tool looks up once the rest is known to be valid."""
    storage_type = storage.storage_type
    _check_known_type("storage.storage_type", storage_type, RemoteStorageTypeLiteral)
    request_class, used = _STORAGE_TYPES[storage_type]
    values = {name: getattr(storage, name) for names in (_BUCKET, _ENDPOINT, _CONTAINER) for name in names}
    _reject_unused(storage_type, used, values, current={})
    if missing := _blank({name: values[name] for name in used if name != "trust_self_signed"}):
        raise _missing_error(storage_type, missing)
    return request_class(
        **{"secret" if name == "client_secret" else name: values[name] for name in used},
        encryption_enabled=storage.encryption_enabled,
        relink_encryption_key=storage.relink_encryption_key,
    )


def storage_update_request(
    storage: RemoteStorage, given: dict[str, Any]
) -> AccessKeyStorageUpdateRequest | AzureBlobStorageUpdateRequest:
    """The request that applies the given fields; the storage's current type decides which it uses."""
    current, storage_type = storage.to_dict(), storage.storage_type.value
    check_fixed("storage", "storage", RemoteStorageInput, given, current)
    for name in _ONLY_WHEN_ADDED:
        if is_given(given.get(name)):
            raise InvalidArgumentError(
                f"storage.{name}", f"storage.{name} applies only when a storage is added.",
            )
    is_azure = storage_type in _AZURE_TYPES
    required = _AZURE_CREDENTIALS if is_azure else _KEYS
    used = (*required, *_ENDPOINT) if storage_type in _ENDPOINT_TYPES else required
    changeable = (*_KEYS, *_ENDPOINT, *_AZURE_CREDENTIALS)
    _reject_unused(storage_type, used, {name: given.get(name) for name in changeable}, current)
    values: dict[str, str] = {name: given.get(name) or current.get(name) or "" for name in required}
    endpoint = storage.endpoint if given.get("endpoint") is None else given["endpoint"]
    missing, reasons = _blank(values), []
    if missing:
        reasons.append("Credentials cannot be read back, so they are given on every update.")
    if storage_type in _ENDPOINT_TYPES:
        if _blank({"endpoint": endpoint}):
            missing.append("endpoint")
            reasons.append(
                "Omit endpoint to keep the current one." if storage.endpoint else "The storage has no current endpoint."
            )
        if given.get("trust_self_signed") is None:
            missing.append("trust_self_signed")
            reasons.append(
                "trust_self_signed cannot be read back, so it is given on every update: true if the endpoint's "
                "certificate is self-signed, else false."
            )
    if missing:
        raise _missing_error(f"Updating {storage_type}", missing, reasons)
    if is_azure:
        return AzureBlobStorageUpdateRequest(
            tenant_id=values["tenant_id"], client_id=values["client_id"], secret=values["client_secret"],
        )
    if storage_type not in _ENDPOINT_TYPES:
        return AccessKeyStorageUpdateRequest(access_key=values["access_key"], secret_key=values["secret_key"])
    return AccessKeyStorageUpdateRequest(
        access_key=values["access_key"],
        secret_key=values["secret_key"],
        endpoint=endpoint,
        trust_self_signed=given["trust_self_signed"],
    )


# ── Auto-backup rules and collaboration settings ──────────────────────────────


def rule_arguments(rule: M365AutoBackupRuleInput | GWSAutoBackupRuleInput) -> dict[str, Any]:
    """What a new rule holds, as the arguments of the SDK call, which also takes the rule's owner."""
    return {
        name: getattr(rule, name) for name, field in type(rule).model_fields.items() if not is_read_only(field)
    }


def rule_changes(
    model: type[M365AutoBackupRuleInput] | type[GWSAutoBackupRuleInput], given: dict[str, Any]
) -> dict[str, Any]:
    """The arguments of the SDK call that changes a rule: None keeps the current value."""
    return {
        name: given.get(name) for name, field in model.model_fields.items()
        if not is_read_only(field) and not is_fixed(field)
    }


def _is_service_on(
    path: str, plan_id: str, namespace: str, given: Mapping[str, Any], current: Mapping[str, Any]
) -> bool:
    """Whether a service has a plan, or raise InvalidArgumentError if its settings disagree on that.

    ``given`` is what the caller put in the service's object, ``current`` what the service has now; the
    other values are the resulting ones. A given value that repeats the current one asks for no change.
    """
    if given.get("enabled") is not None and given["enabled"] not in (bool(plan_id), bool(current.get("plan_id"))):
        raise InvalidArgumentError(
            f"{path}.enabled",
            "enabled is read-only and follows plan_id: give plan_id and namespace to turn the service on, "
            'or plan_id "" to turn it off.',
        )
    if not plan_id:
        for name in ("namespace", "backup_user_id"):
            if given.get(name) and given[name] != current.get(name):
                raise InvalidArgumentError(
                    f"{path}.{name}", f"{path}.{name} has no effect while plan_id is empty: the service is off.",
                )
    elif not namespace and (plan_id, namespace) != (current.get("plan_id"), current.get("namespace")):
        raise InvalidArgumentError(f"{path}.namespace", "namespace is required with plan_id.")
    return bool(plan_id)


def m365_collab_settings(
    settings: M365CollabSettingsInput, given: Mapping[str, Any], current: Mapping[str, Any]
) -> dict[str, M365CollabServiceSetting | None]:
    """The setting of every service, None for one that is off."""
    services = {name: getattr(settings, name) for name in type(settings).model_fields}
    return {
        name: M365CollabServiceSetting(plan_id=service.plan_id, namespace=service.namespace)
        if _is_service_on(
            f"collab_settings.{name}", service.plan_id, service.namespace, given.get(name, {}), current[name],
        )
        else None
        for name, service in services.items()
    }


def shared_drive_request(
    setting: SharedDriveSettingInput, given: Mapping[str, Any], current: Mapping[str, Any]
) -> GWSSharedDriveSetting | None:
    """The setting of the service, None if it is off."""
    if not _is_service_on("shared_drive_setting", setting.plan_id, setting.namespace, given, current):
        return None
    return GWSSharedDriveSetting(
        plan_id=setting.plan_id, namespace=setting.namespace, backup_user_id=setting.backup_user_id,
    )


# ── File servers ──────────────────────────────────────────────────────────────


def _file_server_scope(config: FileServerConfigInput) -> tuple[FileServerPathSelector, ...]:
    return tuple(
        FileServerPathSelector(path=selector.path, excluded_paths=tuple(selector.excluded_paths))
        for selector in config.selectors
    )


def file_server_add_request(
    config: FileServerConfigInput, namespace: str, plan_id: str, trigger_backup: bool
) -> FileServerAddRequest:
    _check_known_type("fs_config.server_type", config.server_type, FileServerTypeLiteral)
    if not config.login_password.strip():
        raise InvalidArgumentError(
            "fs_config.login_password", "login_password is required when a file server is added.",
        )
    return FileServerAddRequest(
        namespace=namespace,
        host_ip=config.host_ip,
        server_type=FileServerType(config.server_type),
        plan_id=plan_id,
        login_user=config.login_user,
        login_password=config.login_password,
        host_port=config.host_port,
        enable_vss=config.enable_vss,
        connection_timeout_seconds=config.connection_timeout_seconds,
        trigger_backup=trigger_backup,
        selectors=_file_server_scope(config),
    )


def file_server_update_request(config: FileServerConfigInput) -> FileServerUpdateRequest:
    """An empty password stands for the stored one, which the current state does not show."""
    if config.login_password and not config.login_password.strip():
        raise InvalidArgumentError(
            "fs_config.login_password", "login_password cannot be blank. Omit it to keep the stored password.",
        )
    return FileServerUpdateRequest(
        host_ip=config.host_ip,
        login_user=config.login_user,
        login_password=config.login_password or None,
        host_port=config.host_port,
        enable_vss=config.enable_vss,
        connection_timeout_seconds=config.connection_timeout_seconds,
        selectors=_file_server_scope(config),
    )
