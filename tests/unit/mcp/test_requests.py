"""Tests for _requests.py: laying an update over the current state, and the request converters."""
from __future__ import annotations

import dataclasses
from datetime import time
from typing import Any

import pytest

from synology_apm.mcp._errors import InvalidArgumentError
from synology_apm.mcp._models import (
    BackupCopyPolicyInput,
    FileServerConfigInput,
    GWSAutoBackupRuleInput,
    GWSPlanInput,
    M365AutoBackupRuleInput,
    M365CollabSettingsInput,
    M365PlanInput,
    MachinePlanInput,
    RemoteStorageInput,
    RetirementPlanInput,
    Section,
    SharedDriveSettingInput,
    TieringPlanInput,
    Value,
)
from synology_apm.mcp._requests import (
    backup_copy_config,
    file_server_add_request,
    file_server_update_request,
    gws_plan_request,
    m365_collab_settings,
    m365_plan_request,
    machine_plan_request,
    overlay,
    retirement_plan_request,
    rule_arguments,
    shared_drive_request,
    storage_add_request,
    storage_update_request,
    tiering_plan_request,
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
    FileServerAddRequest,
    FileServerPathSelector,
    FileServerType,
    FileServerUpdateRequest,
    GenericS3StorageAddRequest,
    GFSRetention,
    GWSSharedDriveSetting,
    M365CollabServiceSetting,
    MachineBackupWindow,
    MachineVmConfig,
    ProtectionPlan,
    ProtectionPlanPolicy,
    ProtectionRetentionPolicy,
    ProtectionSchedule,
    RemoteStorage,
    RemoteStorageType,
    RetentionType,
    RetirementPlanCreateRequest,
    RetirementRetentionPolicy,
    ScheduleFrequency,
    TieringPlanCreateRequest,
    WasabiCloudStorageAddRequest,
    WeekDay,
    WorkloadCategory,
)
from tests.unit.factories import (
    make_backup_copy_policy,
    make_backup_server,
    make_file_server_config,
    make_gws_auto_backup_rule,
    make_gws_rule_list,
    make_location,
    make_m365_auto_backup_rule,
    make_m365_rule_list,
    make_machine_plan,
    make_remote_storage,
    make_retirement_plan,
    make_saas_plan,
)
from tests.unit.mcp.conftest import make_tiering_plan, plan_request


class _Counts(Section):
    daily: int = 0
    weekly: int = 0


class _Retention(Section):
    days: int | None = None
    counts: _Counts | None = None


class _Destination(Value):
    identifier: str
    vault: str | None = None


class _Settings(Section):
    name: str
    retention: _Retention
    copy_retention: _Retention | None = None
    destination: _Destination
    weekdays: list[str]
    hours: dict[str, list[int]]


_CURRENT: dict[str, Any] = {
    "name": "Daily",
    "retention": {"days": 30, "counts": {"daily": 7, "weekly": 4}},
    "copy_retention": None,
    "destination": {"identifier": "stor-001", "vault": "MyVault"},
    "weekdays": ["monday", "friday"],
    "hours": {"monday": [1, 2], "friday": [3]},
}


class TestOverlay:
    @pytest.mark.parametrize(("given", "changed"), [
        ({}, {}),
        ({"name": "Weekly"}, {"name": "Weekly"}),
        ({"retention": {"days": 60}}, {"retention": {"days": 60, "counts": {"daily": 7, "weekly": 4}}}),
        (
            {"retention": {"counts": {"daily": 14}}},
            {"retention": {"days": 30, "counts": {"daily": 14, "weekly": 4}}},
        ),
        ({"retention": {"counts": None}}, {"retention": {"days": 30, "counts": None}}),
        ({"copy_retention": {"days": 5}}, {"copy_retention": {"days": 5}}),
        ({"destination": {"identifier": "stor-002"}}, {"destination": {"identifier": "stor-002"}}),
        ({"weekdays": ["sunday"]}, {"weekdays": ["sunday"]}),
        ({"weekdays": []}, {"weekdays": []}),
        ({"hours": {"sunday": [4]}}, {"hours": {"sunday": [4]}}),
    ], ids=[
        "nothing", "scalar", "section", "nested-section", "null", "section-over-null", "reference", "list",
        "empty-list", "map",
    ])
    def test_only_what_is_given_changes(self, given: dict[str, Any], changed: dict[str, Any]) -> None:
        assert overlay(_CURRENT, given, _Settings) == {**_CURRENT, **changed}


def _copy_config(plan: ProtectionPlan, destination: BackupServer | RemoteStorage) -> BackupCopyConfig:
    return backup_copy_config(
        BackupCopyPolicyInput.model_validate(plan.to_dict()["backup_copy_policy"]), destination,
    )


_WEEKLY = ProtectionPlanPolicy(
    retention=ProtectionRetentionPolicy(retention_type=RetentionType.KEEP_DAYS, days=30),
    schedule=ProtectionSchedule(
        frequency=ScheduleFrequency.WEEKLY, start_time=time(3, 0), weekdays=(WeekDay.SUNDAY, WeekDay.SATURDAY),
    ),
)


class TestProtectionPlanRequests:
    """`to_dict()` of a plan, converted, gives the request that has the plan's settings."""

    def test_machine_round_trip_with_every_setting(self) -> None:
        plan, storage = make_machine_plan(), make_remote_storage()

        request = machine_plan_request(MachinePlanInput.model_validate(plan.to_dict()), _copy_config(plan, storage))

        assert request == plan_request(plan, storage)

    def test_machine_round_trip_with_a_copy_to_a_backup_server(self) -> None:
        server = make_backup_server(backup_server_id="srv-002", namespace="ns-server-002", name="apm-server-02")
        plan = make_machine_plan(
            db_config=None,
            backup_window=MachineBackupWindow(enabled=False),
            backup_copy_policy=make_backup_copy_policy(
                destination=make_location(is_remote_storage=False, identifier="ns-server-002", vault=None),
                schedule=ProtectionSchedule(frequency=ScheduleFrequency.DAILY, start_time=time(23, 0)),
            ),
        )

        request = machine_plan_request(MachinePlanInput.model_validate(plan.to_dict()), _copy_config(plan, server))

        assert request == plan_request(plan, server)

    @pytest.mark.parametrize("copy", [True, False], ids=["copy", "no-copy"])
    @pytest.mark.parametrize("category", [WorkloadCategory.M365, WorkloadCategory.GWS])
    def test_saas_round_trip(self, category: WorkloadCategory, copy: bool) -> None:
        plan = make_saas_plan(
            category=category, policy=_WEEKLY, description="All mailboxes", is_immutable=True,
            run_schedule_by_controller_time=True, backup_copy_policy=make_backup_copy_policy() if copy else None,
        )
        storage = make_remote_storage() if copy else None
        config = _copy_config(plan, storage) if storage is not None else None

        request = (
            m365_plan_request(M365PlanInput.model_validate(plan.to_dict()), config)
            if category is WorkloadCategory.M365
            else gws_plan_request(GWSPlanInput.model_validate(plan.to_dict()), config)
        )

        assert request == plan_request(plan, storage)

    def test_defaults(self) -> None:
        request = machine_plan_request(MachinePlanInput(name="Daily Backup"), None)

        assert request.retention == ProtectionRetentionPolicy(retention_type=RetentionType.KEEP_DAYS, days=30)
        assert request.schedule == ProtectionSchedule(frequency=ScheduleFrequency.DAILY, start_time=time(2, 0))
        assert (request.description, request.is_immutable, request.run_schedule_by_controller_time) == ("", False, False)
        settings = ("vm_config", "pc_config", "ps_config", "db_config", "backup_window", "tasks", "backup_copy")
        assert [getattr(request, name) for name in settings] == [None] * len(settings)

    @staticmethod
    def _converted(**settings: Any) -> dict[str, Any]:
        """The request for a plan with these settings, as its fields."""
        request = machine_plan_request(MachinePlanInput.model_validate({"name": "Daily Backup", **settings}), None)
        return {field.name: getattr(request, field.name) for field in dataclasses.fields(request)}

    @pytest.mark.parametrize(("retention", "expected"), [
        ({"retention_type": "keep_all", "days": None}, ProtectionRetentionPolicy(RetentionType.KEEP_ALL)),
        ({"retention_type": "keep_days", "days": 30}, ProtectionRetentionPolicy(RetentionType.KEEP_DAYS, days=30)),
        (
            {"retention_type": "keep_versions", "versions": 10, "days": None},
            ProtectionRetentionPolicy(RetentionType.KEEP_VERSIONS, versions=10),
        ),
        (
            {
                "retention_type": "keep_days", "days": 30,
                "gfs": {"daily_versions": 7, "weekly_versions": 4, "monthly_versions": 12, "yearly_versions": 5},
            },
            ProtectionRetentionPolicy(RetentionType.KEEP_DAYS, days=30, gfs=GFSRetention(7, 4, 12, 5)),
        ),
    ], ids=["all", "days", "versions", "gfs-with-days"])
    def test_retention(self, retention: dict[str, Any], expected: ProtectionRetentionPolicy) -> None:
        assert self._converted(policy={"retention": retention})["retention"] == expected

    @pytest.mark.parametrize(("retention_type", "missing"), [
        ("keep_days", "days"), ("keep_versions", "versions"), ("keep_advanced", "gfs"),
    ])
    def test_retention_without_what_its_type_needs(self, retention_type: str, missing: str) -> None:
        retention = {"retention_type": retention_type, "days": None}
        copy = {
            "destination": {"is_remote_storage": True, "identifier": "stor-001"}, "retention": retention,
            "schedule": {"frequency": "after_backup"},
        }

        with pytest.raises(InvalidArgumentError) as of_plan:
            self._converted(policy={"retention": retention})
        with pytest.raises(InvalidArgumentError) as of_copy:
            backup_copy_config(BackupCopyPolicyInput.model_validate(copy), make_remote_storage())

        assert of_plan.value.argument == f"plan.policy.retention.{missing}"
        assert of_copy.value.argument == f"plan.backup_copy_policy.retention.{missing}"
        assert str(of_plan.value) == str(of_copy.value) == f"retention_type {retention_type} requires {missing}."

    @pytest.mark.parametrize(("retention_type", "field"), [("keep_days", "days"), ("keep_versions", "versions")])
    def test_retention_that_keeps_nothing(self, retention_type: str, field: str) -> None:
        with pytest.raises(InvalidArgumentError) as exc_info:
            self._converted(policy={"retention": {"retention_type": retention_type, field: 0}})

        assert exc_info.value.argument == f"plan.policy.retention.{field}"
        assert str(exc_info.value) == f"retention_type {retention_type} requires {field} to be at least 1."

    @pytest.mark.parametrize(("schedule", "expected"), [
        ({"frequency": "manual", "start_time": None}, ProtectionSchedule(ScheduleFrequency.MANUAL, None)),
        ({"frequency": "daily", "start_time": "03:00"}, ProtectionSchedule(ScheduleFrequency.DAILY, time(3, 0))),
        (
            {"frequency": "weekly", "start_time": None, "weekdays": ["friday", "sunday", "friday"]},
            ProtectionSchedule(ScheduleFrequency.WEEKLY, None, (WeekDay.SUNDAY, WeekDay.FRIDAY)),
        ),
    ], ids=["manual", "daily", "weekly"])
    def test_schedule(self, schedule: dict[str, Any], expected: ProtectionSchedule) -> None:
        assert self._converted(policy={"schedule": schedule})["schedule"] == expected

    def test_a_section_given_in_part_takes_the_defaults(self) -> None:
        converted = self._converted(vm_config={"enable_verification": True}, db_config={})

        assert converted["vm_config"] == MachineVmConfig(enable_verification=True)
        assert converted["db_config"].to_dict() == {
            "action_on_error": "continue", "mssql_log_setting": "do_not_truncate", "oracle_log_setting": "do_not_delete",
        }

    def test_an_interval_that_is_no_duration_is_named(self) -> None:
        interval = 10**15
        tasks = make_machine_plan().to_dict()["tasks"]
        tasks[0]["schedule"]["event_trigger"]["min_interval_seconds"] = interval

        with pytest.raises(InvalidArgumentError) as exc_info:
            self._converted(tasks=tasks)

        argument = "plan.tasks[0].schedule.event_trigger.min_interval_seconds"
        assert (exc_info.value.argument, str(exc_info.value)) == (argument, f"{argument} is out of range: {interval}.")


class TestRetirementPlanRequest:
    @pytest.mark.parametrize("days", [365, None])
    def test_round_trip(self, days: int | None) -> None:
        plan = make_retirement_plan(
            description="Kept for audits", run_schedule_by_controller_time=True,
            retention=RetirementRetentionPolicy(days=days, keep_latest_version=False),
        )

        assert retirement_plan_request(RetirementPlanInput.model_validate(plan.to_dict())) == (
            RetirementPlanCreateRequest(
                name="Compliance Retention", retention_days=days, description="Kept for audits",
                keep_latest_version=False, run_schedule_by_controller_time=True,
            )
        )


class TestTieringPlanRequest:
    def test_round_trip(self) -> None:
        plan = make_tiering_plan(
            description="Move old versions", destination=make_location(), run_schedule_by_controller_time=True,
            daily_check_time=time(22, 5),
        )
        storage = make_remote_storage()

        assert tiering_plan_request(TieringPlanInput.model_validate(plan.to_dict()), storage) == (
            TieringPlanCreateRequest(
                name="30-Day Tiering", tiering_after_days=30, destination=storage, daily_check_time=time(22, 5),
                description="Move old versions", run_schedule_by_controller_time=True,
            )
        )


_KEYS: dict[str, Any] = {"access_key": "key", "secret_key": "secret"}
_AZURE: dict[str, Any] = {"tenant_id": "tenant-001", "client_secret": "secret"}
_S3_URL = "https://s3.example.com:443"
_BUCKET: dict[str, Any] = {"vault_name": "MyVault"}
_CONTAINER: dict[str, Any] = {"vault_name": "my-container", "account_name": "azurestorage01", "client_id": "client-1"}
_AZURE_REQUEST: dict[str, Any] = {"tenant_id": "tenant-001", "client_id": "client-1", "secret": "secret"}


def _storage(storage_type: str, **fields: Any) -> RemoteStorage:
    """A storage of a type, with the fields the type does not use empty."""
    empty = {"endpoint": "", "vault_name": ""}
    return make_remote_storage(storage_type=RemoteStorageType(storage_type), **{**empty, **fields})


class TestStorageAddRequest:
    @pytest.mark.parametrize(("storage", "credentials", "expected"), [
        (
            _storage("s3_compatible", endpoint=_S3_URL, **_BUCKET), {**_KEYS, "trust_self_signed": True},
            GenericS3StorageAddRequest(**_KEYS, **_BUCKET, endpoint=_S3_URL, trust_self_signed=True),
        ),
        (
            _storage("active_protect_vault", endpoint="192.0.2.20:8444"), {**_KEYS, "trust_self_signed": True},
            APVStorageAddRequest(**_KEYS, endpoint="192.0.2.20:8444", trust_self_signed=True),
        ),
        (_storage("amazon_s3", **_BUCKET), _KEYS, AmazonS3StorageAddRequest(**_KEYS, **_BUCKET)),
        (_storage("amazon_s3_china", **_BUCKET), _KEYS, AmazonS3ChinaStorageAddRequest(**_KEYS, **_BUCKET)),
        (_storage("c2_object_storage", **_BUCKET), _KEYS, C2ObjectStorageAddRequest(**_KEYS, **_BUCKET)),
        (_storage("wasabi", **_BUCKET), _KEYS, WasabiCloudStorageAddRequest(**_KEYS, **_BUCKET)),
        (
            _storage("azure_blob", **_CONTAINER), _AZURE,
            AzureBlobStorageAddRequest(**_AZURE_REQUEST, vault_name="my-container", account_name="azurestorage01"),
        ),
        (
            _storage("azure_blob_china", **_CONTAINER), _AZURE,
            AzureBlobChinaStorageAddRequest(**_AZURE_REQUEST, vault_name="my-container", account_name="azurestorage01"),
        ),
    ], ids=lambda value: value.storage_type.value if isinstance(value, RemoteStorage) else "")
    @pytest.mark.parametrize("encryption", [
        {}, {"encryption_enabled": True, "relink_encryption_key": "saved-key"},
    ], ids=["plain", "encrypted"])
    def test_round_trip(
        self, storage: RemoteStorage, credentials: dict[str, Any], expected: Any, encryption: dict[str, Any]
    ) -> None:
        given = RemoteStorageInput.model_validate({**storage.to_dict(), **credentials, **encryption})

        assert storage_add_request(given) == dataclasses.replace(expected, **encryption)

    def test_unknown_type(self) -> None:
        with pytest.raises(InvalidArgumentError) as exc_info:
            storage_add_request(RemoteStorageInput(storage_type="unknown", **_KEYS))

        assert exc_info.value.argument == "storage.storage_type"
        assert str(exc_info.value) == (
            "unknown is reported for a type this server does not recognise. Choose one of: s3_compatible, "
            "active_protect_vault, amazon_s3, amazon_s3_china, c2_object_storage, wasabi, azure_blob, azure_blob_china."
        )

    @pytest.mark.parametrize(("storage", "missing"), [
        ({"storage_type": "s3_compatible", "secret_key": "secret", **_BUCKET, "endpoint": _S3_URL}, ["access_key"]),
        ({"storage_type": "s3_compatible", **_KEYS}, ["vault_name", "endpoint"]),
        ({"storage_type": "s3_compatible", **_KEYS, **_BUCKET, "endpoint": " "}, ["endpoint"]),
        ({"storage_type": "active_protect_vault", **_KEYS}, ["endpoint"]),
        ({"storage_type": "amazon_s3", "access_key": "key", **_BUCKET}, ["secret_key"]),
        *(
            ({"storage_type": kind, **_KEYS, "vault_name": vault}, ["vault_name"])
            for kind in ("amazon_s3", "amazon_s3_china", "c2_object_storage", "wasabi") for vault in ("", " ")
        ),
        ({"storage_type": "wasabi"}, ["access_key", "secret_key", "vault_name"]),
        (
            {"storage_type": "azure_blob", "tenant_id": "tenant-001"},
            ["client_id", "client_secret", "account_name", "vault_name"],
        ),
    ])
    def test_only_the_missing_fields_are_named(self, storage: dict[str, str], missing: list[str]) -> None:
        with pytest.raises(InvalidArgumentError) as exc_info:
            storage_add_request(RemoteStorageInput.model_validate(storage))

        paths = [f"storage.{name}" for name in missing]
        assert exc_info.value.argument == paths[0]
        assert str(exc_info.value) == f"{storage['storage_type']} storage requires: {', '.join(paths)}."


class TestStorageUpdateRequest:
    @pytest.mark.parametrize(("storage", "credentials", "expected"), [
        *(
            (
                _storage(kind, endpoint=_S3_URL), {**_KEYS, "trust_self_signed": trust},
                AccessKeyStorageUpdateRequest(**_KEYS, endpoint=_S3_URL, trust_self_signed=trust),
            )
            for kind in ("s3_compatible", "active_protect_vault") for trust in (True, False)
        ),
        *(
            (_storage(kind, endpoint=_S3_URL, **_BUCKET), _KEYS, AccessKeyStorageUpdateRequest(**_KEYS))
            for kind in ("amazon_s3", "amazon_s3_china", "c2_object_storage", "wasabi", "unknown")
        ),
        *(
            (_storage(kind, endpoint=_S3_URL, **_CONTAINER), _AZURE, AzureBlobStorageUpdateRequest(**_AZURE_REQUEST))
            for kind in ("azure_blob", "azure_blob_china")
        ),
    ], ids=lambda value: value.storage_type.value if isinstance(value, RemoteStorage) else "")
    @pytest.mark.parametrize("whole", [True, False], ids=["get-result", "credentials-only"])
    def test_round_trip(
        self, storage: RemoteStorage, credentials: dict[str, Any], expected: Any, whole: bool
    ) -> None:
        """A get result with the credentials added asks for the same as the credentials alone."""
        given = {**storage.to_dict(), **credentials} if whole else credentials

        assert storage_update_request(storage, given) == expected


class TestAutoBackupRules:
    def test_m365_rule_round_trip(self) -> None:
        rule = M365AutoBackupRuleInput.model_validate(make_m365_auto_backup_rule().to_dict())

        assert rule_arguments(rule) == {
            "namespace": "default", "plan_id": "plan-001", "exchange_group_ids": ["group-1", "group-2"],
            "onedrive_group_ids": ["group-3"], "chat_group_ids": ["group-4"],
        }

    def test_gws_rule_round_trip(self) -> None:
        rule = GWSAutoBackupRuleInput.model_validate(make_gws_auto_backup_rule().to_dict())

        assert rule_arguments(rule) == {
            "namespace": "default", "plan_id": "plan-001", "mail_group_ids": ["group-1", "group-2"],
            "calendar_group_ids": ["group-3"], "contact_group_ids": ["group-4"], "drive_group_ids": ["group-5"],
        }


class TestCollabSettings:
    def test_m365_round_trip(self) -> None:
        current = make_m365_rule_list().to_dict()["collab_settings"]

        assert m365_collab_settings(M365CollabSettingsInput.model_validate(current), current, current) == {
            "group_exchange": M365CollabServiceSetting(plan_id="plan-002", namespace="default"),
            "mysite": None,
            "sharepoint": M365CollabServiceSetting(plan_id="plan-003", namespace="default"),
            "teams": M365CollabServiceSetting(plan_id="plan-004", namespace="ns-server-002"),
        }

    @pytest.mark.parametrize("setting", [
        GWSSharedDriveSetting(plan_id="plan-002", namespace="default", backup_user_id="backup-user-001"),
        GWSSharedDriveSetting(plan_id="", namespace="", backup_user_id=""),
    ], ids=["on", "off"])
    def test_shared_drive_round_trip(self, setting: GWSSharedDriveSetting) -> None:
        current = make_gws_rule_list(shared_drive_setting=setting).to_dict()["shared_drive_setting"]

        request = shared_drive_request(SharedDriveSettingInput.model_validate(current), current, current)

        assert request == (setting if setting.plan_id else None)


class TestFileServerRequests:
    _SCOPE = (FileServerPathSelector("share1"), FileServerPathSelector("share2", ("tmp",)))

    def test_add_round_trip(self) -> None:
        config = FileServerConfigInput.model_validate(
            {**make_file_server_config().to_dict(), "login_password": "secret"},
        )

        assert file_server_add_request(config, "default", "plan-001", True) == FileServerAddRequest(
            namespace="default", host_ip="192.0.2.50", server_type=FileServerType.SMB, plan_id="plan-001",
            login_user="admin", login_password="secret", host_port=8445, enable_vss=True,
            connection_timeout_seconds=60, trigger_backup=True, selectors=self._SCOPE,
        )

    def test_add_defaults_are_the_sdks(self) -> None:
        required: dict[str, Any] = {"host_ip": "192.0.2.50", "login_user": "admin", "login_password": "secret"}
        config = FileServerConfigInput.model_validate({**required, "server_type": "nas"})

        assert file_server_add_request(config, "default", "plan-001", False) == FileServerAddRequest(
            namespace="default", plan_id="plan-001", server_type=FileServerType("nas"), **required,
        )

    @pytest.mark.parametrize(("given", "password"), [
        ({}, None), ({"login_password": ""}, None), ({"login_password": "secret"}, "secret"),
    ], ids=["omitted", "empty", "given"])
    def test_update_round_trip(self, given: dict[str, str], password: str | None) -> None:
        config = FileServerConfigInput.model_validate({**make_file_server_config().to_dict(), **given})

        assert file_server_update_request(config) == FileServerUpdateRequest(
            host_ip="192.0.2.50", login_user="admin", login_password=password, host_port=8445, enable_vss=True,
            connection_timeout_seconds=60, selectors=self._SCOPE,
        )
