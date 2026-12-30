"""Unit tests for synology_apm.cli.errors: APM exception → message and exit code, missing-settings hint."""
from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
import typer

from synology_apm.cli.errors import (
    EXIT_AUTH,
    EXIT_CANCEL,
    EXIT_CONNECT,
    EXIT_ERROR,
    EXIT_NOT_SUPPORTED,
    handle_apm_error,
    missing_config_hint,
)
from synology_apm.sdk import AppConfig, ProfileConfig
from synology_apm.sdk.exceptions import (
    ERROR_CODES,
    APIError,
    APMError,
    AuthenticationError,
    BackupServerDisconnectedError,
    ConnectionTimeoutError,
    DuplicateWorkloadError,
    InvalidOperationError,
    NotManagementServerError,
    NotSupportedError,
    OTPIncorrectError,
    OTPRequiredError,
    PermissionDeniedError,
    PlanInUseError,
    PlanNameConflictError,
    RemoteStorageAuthenticationError,
    RemoteStorageConflictError,
    RemoteStorageEncryptionMismatchError,
    RemoteStorageInUseError,
    RemoteStorageUnmanagedCatalogError,
    ResourceNotFoundError,
    ResourceNotReadyError,
)
from tests.unit.cli.conftest import invoke_cli
from tests.unit.client_double import make_mock_client

# ── Exit code constants ────────────────────────────────────────────────────


def test_exit_constants_values() -> None:
    assert EXIT_AUTH == 2
    assert EXIT_CONNECT == 3
    assert EXIT_CANCEL == 4
    assert EXIT_NOT_SUPPORTED == 5
    assert EXIT_ERROR == 1


# ── handle_apm_error exit code mapping ───────────────────────────────────────

# Every SDK exception type sdk.ERROR_CODES individually classifies, one instance each —
# used for both the exit-code table and the "never falls to the generic fallback" check.
_CLASSIFIED_INSTANCES: list[APMError] = [
    AuthenticationError("bad password"),
    OTPRequiredError("two-step verification required"),
    OTPIncorrectError("two-step verification code incorrect"),
    NotManagementServerError("not primary node"),
    BackupServerDisconnectedError("server offline"),
    ConnectionTimeoutError("timed out"),
    InvalidOperationError("not allowed", resource_type="Workload", resource_id="wl-001"),
    ResourceNotReadyError("not ready"),
    ResourceNotFoundError("not found", resource_type="Workload", resource_id="wl-001"),
    PlanNameConflictError("dup name", resource_type="Plan", resource_id="plan-001"),
    PlanInUseError("in use", resource_type="Plan", resource_id="plan-001"),
    DuplicateWorkloadError("dup", resource_type="Workload", resource_id="wl-001"),
    PermissionDeniedError("access denied"),
    NotSupportedError("feature not available"),
    RemoteStorageConflictError("vault already registered", resource_type="RemoteStorage", resource_id="MyVault"),
    RemoteStorageInUseError("storage still assigned to plans", resource_type="RemoteStorage", resource_id="storage-001"),
    RemoteStorageEncryptionMismatchError("relink key required", resource_type="RemoteStorage", resource_id="MyVault"),
    RemoteStorageAuthenticationError("invalid credentials", resource_type="RemoteStorage", resource_id="MyVault"),
    RemoteStorageUnmanagedCatalogError("unmanaged catalogs found", vault_name="MyVault", catalog_count=3),
]


def test_classified_instances_cover_every_error_code() -> None:
    """Guards the guard: a type added to sdk.ERROR_CODES without a corresponding
    instance here would silently skip both checks below."""
    assert {type(exc) for exc in _CLASSIFIED_INSTANCES} == set(ERROR_CODES)


_EXPECTED_EXIT_BY_TYPE: dict[type, int] = {
    AuthenticationError: EXIT_AUTH,
    OTPRequiredError: EXIT_AUTH,
    OTPIncorrectError: EXIT_AUTH,
    NotManagementServerError: EXIT_CONNECT,
    BackupServerDisconnectedError: EXIT_CONNECT,
    ConnectionTimeoutError: EXIT_CONNECT,
    NotSupportedError: EXIT_NOT_SUPPORTED,
    # everything else classified defaults to EXIT_ERROR
}


@pytest.mark.parametrize(("exc", "expected_exit"), [
    *[(exc, _EXPECTED_EXIT_BY_TYPE.get(type(exc), EXIT_ERROR)) for exc in _CLASSIFIED_INSTANCES],
    (APMError("SSL certificate verification failed"), EXIT_CONNECT),
    (APIError("Cannot connect to https://apm.corp.com: refused"), EXIT_CONNECT),
    (APIError("The connection was refused (HTTP 403)."), EXIT_CONNECT),
    (APIError("The sandbox console refused the connection: busy"), EXIT_CONNECT),
    (APIError("The sandbox console connection closed unexpectedly."), EXIT_CONNECT),
    (APIError("The workload is disconnected"),         EXIT_ERROR),
    (APIError("Rejected: Cannot connect to the agent"), EXIT_ERROR),
    (APIError("Rejected: SSL certificate verification failed"), EXIT_ERROR),
    (APMError("some unexpected error"),                EXIT_ERROR),
])
def test_handle_apm_error_exit_code(exc: APMError, expected_exit: int) -> None:
    with pytest.raises(typer.Exit) as exc_info:
        handle_apm_error(exc)
    assert exc_info.value.exit_code == expected_exit


@pytest.mark.parametrize("exc", _CLASSIFIED_INSTANCES)
def test_classified_exceptions_never_hit_generic_fallback(exc: APMError, capsys: pytest.CaptureFixture[str]) -> None:
    """Every type in sdk.ERROR_CODES must be handled by handle_apm_error()'s classify
    step, not silently fall through to the generic "API error: ..." substring-matching
    tail."""
    with pytest.raises(typer.Exit):
        handle_apm_error(exc)
    captured = capsys.readouterr()
    assert "API error:" not in captured.err


# The exception, the message, the detail line ("" for none) and a text that must not appear ("" for none).
_MESSAGE_TEXT_CASES: list[tuple[APMError, str, str, str]] = [
    (AuthenticationError("bad password"), "Authentication failed: bad password", "", ""),
    (
        OTPRequiredError("two-step verification required"),
        "Two-factor authentication required: two-step verification required",
        "",
        "",
    ),
    (
        OTPIncorrectError("two-step verification code incorrect"),
        "Two-factor authentication failed: two-step verification code incorrect",
        "",
        "",
    ),
    (
        ResourceNotFoundError("not found", resource_type="Workload", resource_id="wl-001"),
        "Workload not found: wl-001",
        "",
        "",
    ),
    (
        # resource_type="unknown" is the sentinel _transport/collections use when no
        # specific resource type is known (e.g. an empty API response) — must fall
        # back to exc.message instead of printing "unknown not found: ".
        ResourceNotFoundError("empty response", resource_type="unknown", resource_id=""),
        "empty response",
        "",
        "unknown",
    ),
    (PermissionDeniedError("access denied"), "Permission denied: access denied", "", ""),
    (NotSupportedError("feature not available"), "Not supported: feature not available", "", ""),
    (
        BackupServerDisconnectedError("server offline"),
        "Unable to perform this operation because the designated backup server is disconnected",
        "",
        "",
    ),
    (ConnectionTimeoutError("timed out"), "Connection timed out", "timed out", "cannot connect"),
    # Plain passthrough: no _MESSAGE_BUILDERS entry.
    (PlanInUseError("plan in use", resource_type="Plan", resource_id="plan-001"), "plan in use", "", ""),
]


@pytest.mark.parametrize(("exc", "expected_message", "expected_detail", "absent"), _MESSAGE_TEXT_CASES)
def test_handle_apm_error_message_text(
    exc: APMError,
    expected_message: str,
    expected_detail: str,
    absent: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The text printed to stderr for each classified type with a custom message builder, the
    not_found resource_type=="unknown" fallback and one plain-passthrough type. A typo'd or
    stale _MESSAGE_BUILDERS key fails here."""
    with pytest.raises(typer.Exit):
        handle_apm_error(exc)
    captured = capsys.readouterr()
    # rich wraps long lines to the terminal width, inserting its own newlines —
    # normalize before substring-matching so wrapping doesn't split the expected text.
    normalized_err = " ".join(captured.err.split())
    assert expected_message in normalized_err
    if expected_detail:
        assert expected_detail in normalized_err
    if absent:
        assert absent not in normalized_err.lower()


def test_invalid_operation_uses_exception_message(capsys: pytest.CaptureFixture[str]) -> None:
    """InvalidOperationError should display exc.message directly (not resource_type/id)."""
    exc = InvalidOperationError(
        "Cannot apply a protection plan to retired workload 'MyPC'.",
        resource_type="Workload",
        resource_id="wl-123",
    )
    with pytest.raises(typer.Exit):
        handle_apm_error(exc)
    captured = capsys.readouterr()
    assert "Cannot apply a protection plan to retired workload 'MyPC'." in captured.err


def test_handle_apm_error_prints_api_text_literally(capsys: pytest.CaptureFixture[str]) -> None:
    """Text from the API is not read as Rich markup."""
    with pytest.raises(typer.Exit):
        handle_apm_error(APIError("Volume [bold]vol1[/bold] is full"))
    assert "Volume [bold]vol1[/bold] is full" in " ".join(capsys.readouterr().err.split())


# ── missing_config_hint() ─────────────────────────────────────────────────


def test_missing_config_hint_default_profile_no_other_profiles(capsys: pytest.CaptureFixture[str]) -> None:
    """With only the default profile attempted and no other profiles configured, the hint
    names the default profile, also in the `config set` command, and lists env vars including
    APM_NO_VERIFY_SSL — but never mentions APM_PROFILE, since selecting a profile that
    doesn't exist wouldn't fix anything."""
    with (
        patch("synology_apm.cli.errors.load_config", return_value=AppConfig()),
        pytest.raises(typer.Exit) as exc_info,
    ):
        missing_config_hint()
    assert exc_info.value.exit_code == EXIT_ERROR

    captured = capsys.readouterr().err
    assert "for profile 'default'" in captured
    assert "Configured profiles found" not in captured
    assert "synology-apm-cli config set --profile default\n" in captured
    assert "APM_PROFILE" not in captured
    assert "export APM_NO_VERIFY_SSL=true" in captured


def test_missing_config_hint_lists_other_configured_profiles(capsys: pytest.CaptureFixture[str]) -> None:
    """When other profiles already exist in config.toml, the hint surfaces them as a
    real, working fix (--profile <name> / APM_PROFILE=<name>)."""
    cfg = AppConfig(profiles={"prod": ProfileConfig(host="apm.corp.com", username="admin")})
    with patch("synology_apm.cli.errors.load_config", return_value=cfg), pytest.raises(typer.Exit):
        missing_config_hint()

    captured = capsys.readouterr().err
    assert "Configured profiles found: prod" in captured
    assert "--profile <name> or APM_PROFILE=<name>" in captured


def test_missing_config_hint_non_default_profile_requested(capsys: pytest.CaptureFixture[str]) -> None:
    """The config set command names the profile that was requested, so the user configures the right one."""
    with (
        patch("synology_apm.cli.errors.load_config", return_value=AppConfig()),
        pytest.raises(typer.Exit) as exc_info,
    ):
        missing_config_hint("prod")
    assert exc_info.value.exit_code == EXIT_ERROR

    captured = capsys.readouterr().err
    assert "for profile 'prod'" in captured
    assert "synology-apm-cli config set --profile prod" in captured


# ── Command-level error path tests ────────────────────────────────────────────
# These verify that apm_error_handler() correctly funnels SDK exceptions
# through handle_apm_error() to the right exit code.  One or two
# representative errors per command are sufficient — the exhaustive
# subclass→exit-code mapping is already covered above.


def _make_machine_mock() -> Any:
    mock = make_mock_client()
    mock.machine.workloads.list.return_value = ([], 0)
    mock.machine.workloads.get_by_name.return_value = None
    return mock


def test_machine_list_auth_error_exits_2() -> None:
    mock_apm = _make_machine_mock()
    mock_apm.machine.workloads.list.side_effect = AuthenticationError("bad password")
    result = invoke_cli(mock_apm, ["machine", "list"])
    assert result.exit_code == EXIT_AUTH


def test_machine_get_not_found_exits_1() -> None:
    mock_apm = _make_machine_mock()
    mock_apm.machine.workloads.get_by_name.side_effect = ResourceNotFoundError(
        "not found", resource_type="Workload", resource_id="vm-web-01"
    )
    result = invoke_cli(mock_apm, ["machine", "get", "vm-web-01"])
    assert result.exit_code == EXIT_ERROR


def test_infra_server_list_connection_timeout_exits_3(mock_apm: AsyncMock) -> None:
    mock_apm.backup_servers.list.side_effect = ConnectionTimeoutError("connection timed out")
    result = invoke_cli(mock_apm, ["infra", "server", "list"])
    assert result.exit_code == EXIT_CONNECT


def test_plan_protection_list_not_supported_exits_5(mock_apm: AsyncMock) -> None:
    mock_apm.plans.list.side_effect = NotSupportedError("feature not available")
    result = invoke_cli(mock_apm, ["plan", "protection", "list"])
    assert result.exit_code == EXIT_NOT_SUPPORTED
