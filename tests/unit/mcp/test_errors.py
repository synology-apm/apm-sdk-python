"""Tests for _errors.py: sdk_error_to_dict error-code mapping.

Field correctness (what each exception carries) is the SDK's responsibility and is
covered by tests/unit/sdk/test_exceptions.py — these tests only verify that
sdk_error_to_dict picks the right "error" code per exception type and flattens
exc.to_dict() into the result unchanged.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from pydantic import ValidationError
from pydantic_core import InitErrorDetails

from synology_apm.mcp._errors import InvalidArgumentError
from synology_apm.mcp._models import (
    BackupCopyDestinationInput,
    BackupCopyPolicyInput,
    BackupCopyScheduleInput,
    M365PlanInput,
    MachinePlanInput,
    RetentionInput,
)
from synology_apm.mcp._requests import backup_copy_config, m365_plan_request, machine_plan_request
from synology_apm.sdk import (
    APIError,
    APMClient,
    APMError,
    LocationInfo,
    M365ExportStatus,
    RemoteStorageType,
    ResourceNotReadyError,
    SandboxSettingsError,
    TieringPlanCreateRequest,
    VersionLocation,
    WorkloadVersion,
)
from tests.unit.factories import make_remote_storage
from tests.unit.mcp.conftest import make_export_activity, make_machine_workload, make_workload_version


def _convert(exc: Exception) -> dict[str, Any]:
    from synology_apm.mcp._errors import sdk_error_to_dict
    return sdk_error_to_dict(exc)


class TestSdkErrorToDictCodes:
    @pytest.mark.parametrize(
        ("make_exc", "expected_code"),
        [
            (lambda: _sdk("InvalidOperationError")("cannot do this", "workload", "wl-001"), "invalid_operation"),
            (lambda: _sdk("DuplicateWorkloadError")("already exists", "workload", "wl-dup"), "duplicate_workload"),
            (lambda: _sdk("PlanNameConflictError")("name taken", "plan", "plan-001"), "plan_name_conflict"),
            (lambda: _sdk("PlanInUseError")("plan in use", "plan", "plan-002"), "plan_in_use"),
            (lambda: _sdk("ResourceNotFoundError")("not found", "workload", "wl-001"), "not_found"),
            (lambda: _sdk("RemoteStorageConflictError")("conflict", "storage", "stor-001"), "remote_storage_conflict"),
            (
                lambda: _sdk("RemoteStorageEncryptionMismatchError")("mismatch", "storage", "stor-002"),
                "remote_storage_encryption_mismatch",
            ),
            (lambda: _sdk("RemoteStorageInUseError")("in use", "storage", "stor-003"), "remote_storage_in_use"),
            (lambda: _sdk("ResourceNotReadyError")("not ready yet"), "resource_not_ready"),
            (lambda: _sdk("AuthenticationError")("bad credentials"), "authentication_error"),
            (lambda: _sdk("OTPRequiredError")("two-factor code required"), "otp_required"),
            (lambda: _sdk("OTPIncorrectError")("two-factor code incorrect"), "otp_incorrect"),
            (lambda: _sdk("PermissionDeniedError")("no permission"), "permission_denied"),
            (lambda: _sdk("NotSupportedError")("not supported"), "not_supported"),
            (lambda: _sdk("NotManagementServerError")("not the management server"), "not_management_server"),
            (
                lambda: _sdk("BackupServerDisconnectedError")("backup server disconnected"),
                "backup_server_disconnected",
            ),
            (lambda: _sdk("ConnectionTimeoutError")("timed out"), "connection_timeout"),
            (lambda: _sdk("APMError")("something went wrong"), "apm_error"),
        ],
    )
    def test_error_code(self, make_exc: Callable[[], APMError], expected_code: str) -> None:
        exc = make_exc()
        result = _convert(exc)
        assert result["error"] == expected_code
        assert result["message"] == exc.message

    def test_remote_storage_unmanaged_catalog_error_flattens_to_dict(self) -> None:
        from synology_apm.sdk import RemoteStorageUnmanagedCatalogError
        exc = RemoteStorageUnmanagedCatalogError("unmanaged", vault_name="MyVault", catalog_count=3)
        result = _convert(exc)
        assert result == {"error": "remote_storage_unmanaged_catalog", **exc.to_dict()}

    def test_resource_error_flattens_to_dict(self) -> None:
        from synology_apm.sdk import ResourceNotFoundError
        exc = ResourceNotFoundError("not found", "workload", "wl-001")
        result = _convert(exc)
        assert result == {"error": "not_found", **exc.to_dict()}

    def test_plan_in_use_error_flattens_extra_fields(self) -> None:
        from synology_apm.sdk import PlanInUseError
        exc = PlanInUseError(
            "plan in use", "plan", "plan-002",
            has_workloads=True, has_server_template=False, has_backup_servers=True,
        )
        result = _convert(exc)
        assert result == {"error": "plan_in_use", **exc.to_dict()}
        assert result["has_workloads"] is True

    def test_value_error_maps_to_invalid_argument(self) -> None:
        exc = ValueError("parameter 'host_ip' is required")
        result = _convert(exc)
        assert result["error"] == "invalid_argument"
        assert "host_ip" in result["message"]

    def test_invalid_argument_names_the_argument(self) -> None:
        from synology_apm.mcp._errors import InvalidArgumentError

        assert _convert(InvalidArgumentError("since", "since is not a date.")) == {
            "error": "invalid_argument", "argument": "since", "message": "since is not a date.",
        }

    def test_sandbox_settings_error_names_its_fields(self) -> None:
        from synology_apm.sdk import SandboxSettingsError

        exc = SandboxSettingsError(
            "hyperv_enlightenments must be False when cpu_compatibility_mode is True.",
            field="hyperv_enlightenments", other_field="cpu_compatibility_mode",
        )
        assert _convert(exc) == {
            "error": "invalid_argument",
            "message": "hyperv_enlightenments must be False when cpu_compatibility_mode is True.",
            "field": "hyperv_enlightenments",
            "other_field": "cpu_compatibility_mode",
        }

    def test_unexpected_exception(self) -> None:
        exc = RuntimeError("something completely unexpected")
        result = _convert(exc)
        assert result["error"] == "unexpected_error"
        assert "completely unexpected" in result["message"]

    @pytest.mark.parametrize(("exc", "expected"), [
        (RuntimeError(), {"error": "unexpected_error", "message": "RuntimeError"}),
        (TimeoutError(), {"error": "unexpected_error", "message": "TimeoutError"}),
        (ValueError(), {"error": "invalid_argument", "message": "ValueError"}),
        (APMError("", response_body={"field": "should-not-leak"}), {"error": "apm_error", "message": "APMError"}),
    ], ids=["RuntimeError", "TimeoutError", "ValueError", "APMError"])
    def test_exception_without_a_message_is_named(self, exc: Exception, expected: dict[str, str]) -> None:
        assert _convert(exc) == expected

    @pytest.mark.parametrize(
        ("make_exc", "expected_code"),
        [
            (lambda: _sdk("AuthenticationError")("bad credentials"), "authentication_error"),
            (lambda: _sdk("OTPRequiredError")("two-factor code required"), "otp_required"),
            (lambda: _sdk("OTPIncorrectError")("two-factor code incorrect"), "otp_incorrect"),
            (lambda: _sdk("NotManagementServerError")("not the management server"), "not_management_server"),
            (lambda: _sdk("ConnectionTimeoutError")("timed out"), "connection_timeout"),
        ],
    )
    def test_hint_present_for_connection_codes(
        self, make_exc: Callable[[], APMError], expected_code: str
    ) -> None:
        exc = make_exc()
        result = _convert(exc)
        assert result["error"] == expected_code
        assert "synology-apm-cli config set" in result["hint"]

    @pytest.mark.parametrize("make_exc", [
        lambda: _sdk("OTPRequiredError")("two-factor code required"),
        lambda: _sdk("OTPIncorrectError")("two-factor code incorrect"),
    ])
    def test_hint_mentions_two_factor_config_set_flow(self, make_exc: Callable[[], APMError]) -> None:
        """The hint for otp_required/otp_incorrect names the exact command (`config
        set`) that completes two-factor registration — the only place MCP points a user at,
        since it never handles a two-factor code itself."""
        result = _convert(make_exc())
        assert "two-factor" in result["hint"]
        assert "config set" in result["hint"]

    @pytest.mark.parametrize("make_exc", [
        lambda: _sdk("ConnectionTimeoutError")("timed out"),
        lambda: _sdk("APIError")("Cannot connect to apm.corp.com: Connection refused"),
        lambda: _sdk("APIError")("SSL certificate verification failed for apm.corp.com"),
    ], ids=["timeout", "unreachable", "certificate"])
    def test_hint_of_a_connection_failure_says_to_check_and_call_again(self, make_exc: Callable[[], APMError]) -> None:
        hint = _convert(make_exc())["hint"]
        assert hint.index("reachable") < hint.index("call again") < hint.index("restart")

    @pytest.mark.parametrize("name", [
        "AuthenticationError", "OTPRequiredError", "OTPIncorrectError", "NotManagementServerError",
    ])
    def test_hint_of_a_final_failure_says_to_correct_and_restart(self, name: str) -> None:
        """Calling again cannot help: the server keeps the settings it started with."""
        hint = _convert(_sdk(name)("rejected"))["hint"]
        assert hint.lower().index("correct") < hint.index("restart")
        assert "again" not in hint

    def test_hint_absent_for_non_connection_codes(self) -> None:
        from synology_apm.sdk import ResourceNotFoundError
        exc = ResourceNotFoundError("not found", "workload", "wl-001")
        result = _convert(exc)
        assert "hint" not in result

    @pytest.mark.parametrize(
        ("message", "expected_code"),
        [
            ("SSL certificate verification failed for apm.corp.com", "ssl_error"),
            ("Cannot connect to apm.corp.com: Connection refused", "connection_error"),
            ("The connection was refused (HTTP 403).", "connection_error"),
            ("The sandbox console refused the connection: busy", "connection_error"),
            ("The sandbox console connection closed unexpectedly.", "connection_error"),
        ],
        ids=[
            "ssl_certificate_failure", "cannot_connect", "connection_refused",
            "console_refused", "console_closed",
        ],
    )
    def test_message_pattern_gets_specific_error_code_and_hint(
        self, message: str, expected_code: str
    ) -> None:
        from synology_apm.sdk import APIError
        exc = APIError(message)
        result = _convert(exc)
        assert result["error"] == expected_code
        assert "synology-apm-cli config set" in result["hint"]

    @pytest.mark.parametrize(
        "message",
        [
            "Backup rejected by target",
            "The workload is disconnected",
            "Rejected: Cannot connect to the agent",
            "Rejected: SSL certificate verification failed",
        ],
    )
    def test_unrelated_api_error_falls_back_to_apm_error_without_hint(self, message: str) -> None:
        from synology_apm.sdk import APIError
        exc = APIError(message)
        result = _convert(exc)
        assert result["error"] == "apm_error"
        assert "hint" not in result

    def test_message_excludes_raw_response_body(self) -> None:
        """APMError.__str__ appends the raw response body when set; the "message" field
        must use exc.message (the sanitized description) instead of str(exc), or raw API
        response data would leak into the MCP tool's JSON output.
        """
        from synology_apm.sdk import ResourceNotFoundError

        exc = ResourceNotFoundError(
            "workload not found", "workload", "wl-001",
            response_body={"errorCode": 1002, "internalField": "should-not-leak"},
        )
        result = _convert(exc)
        assert result["message"] == "workload not found"
        assert "Response body" not in result["message"]
        assert "internalField" not in result["message"]


def _sdk(name: str) -> Any:
    import synology_apm.sdk as sdk_module
    return getattr(sdk_module, name)


def _version_at(location_id: str) -> WorkloadVersion:
    server = LocationInfo(
        is_remote_storage=False, identifier="srv-001", name="apm-server-01", endpoint="192.0.2.1", vault=None,
    )
    location = VersionLocation(namespace="default", location_info=server, location_id=location_id, connection_id=None)
    return make_workload_version(locations=[location])


def _task(workload_type: str, os_type: str, **more: Any) -> dict[str, Any]:
    scope = None if workload_type in ("fs", "vm") else "entire_machine"
    return {"workload_type": workload_type, "os_type": os_type, "scope": scope, **more}


_TASKS = [
    _task("pc", "windows"), _task("pc", "mac"), _task("ps", "windows"), _task("ps", "linux"),
    _task("fs", "none"), _task("vm", "none"),
]
_NO_WEEKDAY = {"frequency": "weekly", "start_time": "02:00", "weekdays": []}
_OWN_SCHEDULE = {"use_main_schedule": False}


class TestSdkMessagesInTheTermsOfTheTools:
    """The SDK itself raises each error here, so a message it rewords fails the test. No request is made."""

    @pytest.mark.asyncio
    async def test_a_message_that_names_an_sdk_method_names_the_tool(self) -> None:
        apm = APMClient("apm.corp.com", "admin", "password")

        with pytest.raises(ResourceNotReadyError) as preparing:
            await apm.m365.exchange_export.get_download_url_by_activity(
                make_export_activity(status=M365ExportStatus.PREPARING)
            )
        with pytest.raises(SandboxSettingsError) as unknown_location:
            await apm.machine.sandboxes.get_default_settings(
                make_machine_workload(), _version_at("loc-001"), location_id="loc-009",
            )

        assert _convert(preparing.value) == {
            "error": "resource_not_ready",
            "message": "Export is still being prepared; call list_m365_exports until its status is no longer preparing.",
        }
        assert _convert(unknown_location.value) == {
            "error": "invalid_argument",
            "message": "location_id 'loc-009' is not a backup-server location of version 'ver-001'; "
                       "see get_machine_sandbox_resources.",
            "field": "location_id", "other_field": None,
        }

    @pytest.mark.asyncio
    async def test_an_unsupported_storage_type_has_its_value(self) -> None:
        apm = APMClient("apm.corp.com", "admin", "password")
        request = TieringPlanCreateRequest(
            name="Archive", tiering_after_days=30,
            destination=make_remote_storage(storage_type=RemoteStorageType.UNKNOWN),
        )

        with pytest.raises(ValueError, match="Unsupported") as exc_info:
            await apm.tiering_plans.create(request)

        assert _convert(exc_info.value)["message"] == "Unsupported RemoteStorage type unknown."

    @pytest.mark.parametrize(("plan", "message"), [
        ({"policy": {"schedule": _NO_WEEKDAY}}, "weekly schedule requires at least one weekday."),
        ({"is_immutable": True, "policy": {"retention": {"retention_type": "keep_all"}}},
         "Immutable plans require keep_days retention."),
        ({"tasks": [_task("vm", "windows")]}, "os_type='windows' is not valid for workload_type='vm'."),
        ({"tasks": _TASKS[:-1]},
         "Task list must include at least one entry for (workload_type=vm, os_type=none)."),
        ({"tasks": [*_TASKS, _task("vm", "none")]},
         "Tasks with (workload_type=vm, os_type=none) must have exactly 1 entry."),
        ({"tasks": [*_TASKS[:-1], {**_task("vm", "none"), "scope": "entire_machine"}]},
         "Tasks with workload_type=vm must have scope=null."),
        ({"tasks": [*_TASKS, _task("pc", "windows", custom_volumes=["D:"])]},
         "custom_volumes must be empty when scope != custom_volume."),
        ({"tasks": [*_TASKS, _task("pc", "windows", **_OWN_SCHEDULE)]},
         "Tasks with use_main_schedule=false must provide a schedule (workload_type=pc, os_type=windows)."),
        ({"tasks": [*_TASKS, _task("ps", "windows", **_OWN_SCHEDULE, schedule={"event_trigger": {"on_lock": True}})]},
         "event_trigger is only valid for pc tasks (workload_type=ps, os_type=windows)."),
        ({"tasks": [*_TASKS, _task("pc", "windows", **_OWN_SCHEDULE, schedule={"time_schedule": _NO_WEEKDAY})]},
         "weekly task schedule requires at least one weekday (workload_type=pc, os_type=windows)."),
        ({"tasks": [*_TASKS, _task("pc", "windows")]},
         "Duplicate task: identical task submitted more than once (workload_type=pc, os_type=windows)."),
    ], ids=[
        "weekday", "immutable", "os-type", "missing-task", "repeated-task", "scope", "volumes", "no-schedule",
        "event-trigger", "task-weekday", "duplicate",
    ])
    def test_a_plan_the_sdk_rejects_is_described_with_the_values_of_the_schema(
        self, plan: dict[str, Any], message: str
    ) -> None:
        given = MachinePlanInput.model_validate({"name": "Daily Backup", **plan})

        with pytest.raises(ValueError, match=r"\.$") as exc_info:
            machine_plan_request(given, None)

        assert _convert(exc_info.value) == {"error": "invalid_argument", "message": message}

    def test_a_backup_copy_without_a_weekday(self) -> None:
        schedule = BackupCopyScheduleInput(frequency="weekly", start_time="02:00")
        policy = BackupCopyPolicyInput(
            destination=BackupCopyDestinationInput(identifier="stor-001", is_remote_storage=True), schedule=schedule,
            retention=RetentionInput(retention_type="keep_all"),
        )

        with pytest.raises(ValueError, match="Backup Copy") as exc_info:
            m365_plan_request(M365PlanInput(name="Mail"), backup_copy_config(policy, make_remote_storage()))

        assert _convert(exc_info.value)["message"] == "weekly Backup Copy schedule requires at least one weekday."

    def test_text_that_is_not_the_sdks_own_is_kept(self) -> None:
        assert _convert(InvalidArgumentError("plan.name", "'WEEKLY' is taken."))["message"] == "'WEEKLY' is taken."
        assert _convert(APIError("Plan 'DAILY' failed"))["message"] == "Plan 'DAILY' failed"


class TestInvalidArgumentFrom:
    @staticmethod
    def _error(*locations: tuple[int | str, ...]) -> ValidationError:
        problems = [InitErrorDetails(type="missing", loc=location, input={}) for location in locations]
        return ValidationError.from_exception_data("call", problems)

    @pytest.mark.parametrize("category", ["machine", "m365", "gws"])
    def test_the_category_pydantic_names_in_a_workload_path_is_dropped(self, category: str) -> None:
        from synology_apm.mcp._errors import invalid_argument_from

        error = invalid_argument_from(self._error(("workload", category, "tenant_id"), ("workload", category, "domain")))

        assert error.argument == "workload.tenant_id"
        assert str(error) == "workload.tenant_id: Field required; workload.domain: Field required"

    @pytest.mark.parametrize(("location", "argument"), [
        (("workload",), "workload"),
        (("workload", "tenant_id"), "workload.tenant_id"),
        (("workload", "m365", "m365"), "workload.m365"),
        (("workload", "m365"), "workload.m365"),
        (("plan", "m365", "name"), "plan.m365.name"),
        (("plan", "tasks", 0, "os_type"), "plan.tasks[0].os_type"),
        (("machine",), "machine"),
    ])
    def test_every_other_path_is_kept(self, location: tuple[int | str, ...], argument: str) -> None:
        from synology_apm.mcp._errors import invalid_argument_from

        assert invalid_argument_from(self._error(location)).argument == argument
