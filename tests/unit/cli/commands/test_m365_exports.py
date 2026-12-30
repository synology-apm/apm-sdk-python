"""Unit tests for apm m365 exchange/group export commands: list/cancel/download."""
from __future__ import annotations

import asyncio
import dataclasses
import json
import signal
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from synology_apm.sdk import APIError, M365ExportStartResult, ResourceNotReadyError
from synology_apm.sdk.enums import M365WorkloadType, WorkloadCategory, WorkloadStatus
from synology_apm.sdk.models.protection_plan import ProtectionPlan
from synology_apm.sdk.models.workload import M365GroupInfo, M365Workload
from tests.compat import representatives
from tests.unit.cli.commands._m365_fixtures import (
    NAMESPACE,
    SAMPLE_TENANT,
    SAMPLE_WL,
    TENANT_ID,
    WORKLOAD_ID,
    make_mock_apm,
)
from tests.unit.cli.conftest import assert_usage_error, invoke_cli
from tests.unit.client_double import make_mock_client

GROUP_WL_ID = "fd53ac91-392a-4abc-af42-1afc9df367a9"

GROUP_NAMESPACE = "9053e422-4154-4abc-b03a-6e3d8e17b2d5"

SAMPLE_GROUP_WL = M365Workload(
    workload_id=GROUP_WL_ID,
    name="Marketing",
    category=WorkloadCategory.M365,
    namespace=GROUP_NAMESPACE,
    last_backup_at=None,
    is_retired=False,
    protected_data_bytes=0,
    status=WorkloadStatus.NO_BACKUPS,
    plan=ProtectionPlan(plan_id="plan-group-001", name="Test Plan", category=WorkloadCategory.M365),
    workload_type=M365WorkloadType.GROUP,
    tenant_id=TENANT_ID,
    info=M365GroupInfo(group_id="group-uuid-001", display_name="Marketing", mail="marketing@contoso.com"),
)

SAMPLE_VERSION = representatives.VERSIONS["locked with failed copy"]


def make_mock_apm_with_export(group: bool = False) -> Any:
    """Build a mock APMClient with exchange_export or group_export pre-configured."""
    from synology_apm.sdk.enums import M365ExportStatus
    from synology_apm.sdk.models.activity import M365ExportActivity

    mock_apm = make_mock_apm()
    if group:
        mock_apm.m365.workloads.get.return_value = SAMPLE_GROUP_WL
    sample_activity = M365ExportActivity(
        activity_id="act-uuid-001",
        execution_id="188",
        namespace=GROUP_NAMESPACE if group else NAMESPACE,
        workload_id=GROUP_WL_ID if group else WORKLOAD_ID,
        workload_namespace=GROUP_NAMESPACE if group else NAMESPACE,
        source_name="Entire mailbox",
        is_archive_mail=False,
        status=M365ExportStatus.READY_TO_DOWNLOAD,
        started_at=None,
        finished_at=None,
        version_timestamp=datetime(2026, 5, 10, 8, 0, tzinfo=UTC),
    )
    mock_apm.m365.exchange_export.list.return_value = ([sample_activity], 1)
    mock_apm.m365.group_export.list.return_value = ([sample_activity], 1)
    return mock_apm


def test_m365_exchange_export_list_calls_exchange_export_collection() -> None:
    mock_apm = make_mock_apm_with_export(group=False)

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "list",
        "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
    ])

    assert result.exit_code == 0, result.output
    mock_apm.m365.exchange_export.list.assert_called_once()
    mock_apm.m365.group_export.list.assert_not_called()


def test_m365_exchange_export_list_default_limit_is_25() -> None:
    """export list's --limit default should be 25, matching the shared LIMIT_OPTION."""
    mock_apm = make_mock_apm_with_export(group=False)

    invoke_cli(mock_apm, [
        "m365", "exchange", "export", "list",
        "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
    ])

    assert mock_apm.m365.exchange_export.list.call_args.kwargs["limit"] == 25

def test_m365_exchange_export_cancel_calls_exchange_export_collection() -> None:
    """apm m365 exchange export cancel should look up activity and call exchange_export.cancel()."""
    mock_apm = make_mock_apm_with_export(group=False)
    mock_apm.m365.exchange_export.cancel.return_value = None

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "cancel",
        "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
        "--id", "act-uuid-001", "--yes",
    ])

    assert result.exit_code == 0, result.output
    # cancel() is called with the M365ExportActivity object (not raw strings)
    mock_apm.m365.exchange_export.cancel.assert_called_once()
    call_arg = mock_apm.m365.exchange_export.cancel.call_args[0][0]
    assert call_arg.activity_id == "act-uuid-001"
    mock_apm.m365.group_export.cancel.assert_not_called()

def test_m365_exchange_export_cancel_requires_confirmation_and_aborts_on_no() -> None:
    """apm m365 exchange export cancel without --yes should prompt, and abort cleanly on 'n'."""
    mock_apm = make_mock_apm_with_export(group=False)
    mock_apm.m365.exchange_export.cancel.return_value = None

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "cancel",
        "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
        "--id", "act-uuid-001",
    ], input="n\n")

    assert result.exit_code == 4, result.output  # EXIT_CANCEL
    assert "Confirm cancel export task?" in result.output
    mock_apm.m365.exchange_export.cancel.assert_not_called()

def test_m365_exchange_export_cancel_quiet_mode() -> None:
    """apm m365 exchange export cancel --quiet --yes should cancel and produce no success output."""
    mock_apm = make_mock_apm_with_export(group=False)
    mock_apm.m365.exchange_export.cancel.return_value = None

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "cancel",
        "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
        "--tenant-id", TENANT_ID,
        "--id", "act-uuid-001", "--yes", "--quiet",
    ])

    assert result.exit_code == 0, result.output
    mock_apm.m365.exchange_export.cancel.assert_called_once()
    assert result.output.strip() == ""

def test_m365_group_export_list_calls_group_export_collection() -> None:
    """apm m365 group export list should call group_export.list(), not exchange_export."""
    mock_apm = make_mock_apm_with_export(group=True)

    result = invoke_cli(mock_apm, [
        "m365", "group", "export", "list",
        "--workload-id", GROUP_WL_ID, "--namespace", GROUP_NAMESPACE,
    ])

    assert result.exit_code == 0, result.output
    mock_apm.m365.group_export.list.assert_called_once()
    mock_apm.m365.exchange_export.list.assert_not_called()

def test_m365_group_export_cancel_calls_group_export_collection() -> None:
    """apm m365 group export cancel should look up activity and call group_export.cancel()."""
    mock_apm = make_mock_apm_with_export(group=True)
    mock_apm.m365.group_export.cancel.return_value = None

    result = invoke_cli(mock_apm, [
        "m365", "group", "export", "cancel",
        "--workload-id", GROUP_WL_ID, "--namespace", GROUP_NAMESPACE,
        "--id", "act-uuid-001", "--yes",
    ])

    assert result.exit_code == 0, result.output
    mock_apm.m365.group_export.cancel.assert_called_once()
    call_arg = mock_apm.m365.group_export.cancel.call_args[0][0]
    assert call_arg.activity_id == "act-uuid-001"
    mock_apm.m365.exchange_export.cancel.assert_not_called()

def test_m365_group_export_download_direct_mode_calls_group_export(tmp_path: Path) -> None:
    """apm m365 group export download --id should look up activity and call get_download_url_by_activity()."""
    mock_apm = make_mock_apm_with_export(group=True)
    mock_apm.m365.group_export.get_download_url_by_activity.return_value = "https://apm.example/download/token"
    mock_apm.download_file.return_value = None

    result = invoke_cli(mock_apm, [
        "m365", "group", "export", "download",
        "--workload-id", GROUP_WL_ID, "--namespace", GROUP_NAMESPACE,
        "--id", "act-uuid-001", "--filename", str(tmp_path / "out.pst"),
    ])

    assert result.exit_code == 0, result.output
    mock_apm.m365.group_export.get_download_url_by_activity.assert_called_once()
    call_arg = mock_apm.m365.group_export.get_download_url_by_activity.call_args[0][0]
    assert call_arg.activity_id == "act-uuid-001"
    mock_apm.m365.exchange_export.get_download_url_by_activity.assert_not_called()

def test_m365_group_export_download_no_archive_mailbox_option() -> None:
    """apm m365 group export download --help should not show --archive-mailbox."""
    result = invoke_cli(make_mock_client(), ["m365", "group", "export", "download", "--help"])
    assert "--archive-mailbox" not in result.output

def test_m365_group_export_list_table_has_item_version_columns() -> None:
    """apm m365 group export list (table output) must show Item and Version columns, not Archive."""
    mock_apm = make_mock_apm_with_export(group=True)

    result = invoke_cli(mock_apm, [
        "m365", "group", "export", "list",
        "--workload-id", GROUP_WL_ID, "--namespace", GROUP_NAMESPACE,
    ])

    assert result.exit_code == 0, result.output
    assert "Archive" not in result.output
    assert "Item" in result.output
    assert "Version" in result.output

def test_m365_group_export_list_json_has_version_timestamp_and_archive_field() -> None:
    """apm m365 group export list --output json must include version_timestamp and is_archive_mail."""
    mock_apm = make_mock_apm_with_export(group=True)

    result = invoke_cli(mock_apm, [
        "m365", "group", "export", "list",
        "--workload-id", GROUP_WL_ID, "--namespace", GROUP_NAMESPACE,
        "--output", "json",
    ])

    assert result.exit_code == 0, result.output
    records = json.loads(result.stdout)
    assert len(records) == 1
    assert "version_timestamp" in records[0]
    assert "is_archive_mail" in records[0]
    assert "item" in records[0]

def test_m365_exchange_export_list_table_has_item_version_columns() -> None:
    """apm m365 exchange export list (table output) must show Item and Version columns, not Archive."""
    mock_apm = make_mock_apm_with_export(group=False)

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "list",
        "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
    ])

    assert result.exit_code == 0, result.output
    assert "Archive" not in result.output
    assert "Item" in result.output
    assert "Version" in result.output

def test_m365_exchange_export_list_json_has_version_timestamp_and_archive_field() -> None:
    """apm m365 exchange export list --output json must include version_timestamp and is_archive_mail."""
    mock_apm = make_mock_apm_with_export(group=False)

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "list",
        "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
        "--output", "json",
    ])

    assert result.exit_code == 0, result.output
    records = json.loads(result.stdout)
    assert len(records) == 1
    assert "version_timestamp" in records[0]
    assert "is_archive_mail" in records[0]
    assert "item" in records[0]

def test_m365_exchange_export_list_search_mode_resolves_by_name() -> None:
    mock_apm = make_mock_apm_with_export(group=False)
    mock_apm.saas.list.return_value = ([SAMPLE_TENANT], 1)

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "list",
        "alice@contoso.com", "-t", TENANT_ID,
    ])

    assert result.exit_code == 0, result.output
    mock_apm.m365.workloads.get_by_name.assert_called_once_with(
        "alice@contoso.com", TENANT_ID, workload_type=M365WorkloadType.EXCHANGE, is_retired=False
    )

def test_m365_exchange_export_list_empty_shows_no_tasks_message() -> None:
    mock_apm = make_mock_apm_with_export(group=False)
    mock_apm.m365.exchange_export.list.return_value = ([], 0)

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "list",
        "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
    ])

    assert result.exit_code == 0, result.output
    assert "No export tasks found" in result.output

def test_m365_exchange_export_cancel_without_id_is_usage_error() -> None:
    result = invoke_cli(make_mock_client(), [
        "m365", "exchange", "export", "cancel",
        "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
    ])
    assert_usage_error(result, "Missing --id.")

def test_m365_exchange_export_cancel_search_mode_resolves_by_name() -> None:
    """export cancel <name> --id should resolve workload by name (search mode)."""
    mock_apm = make_mock_apm_with_export(group=False)
    mock_apm.m365.exchange_export.cancel.return_value = None
    mock_apm.saas.list.return_value = ([SAMPLE_TENANT], 1)

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "cancel",
        "alice@contoso.com", "-t", TENANT_ID, "--id", "act-uuid-001", "--yes",
    ])

    assert result.exit_code == 0, result.output
    mock_apm.m365.workloads.get_by_name.assert_called_once_with(
        "alice@contoso.com", TENANT_ID, workload_type=M365WorkloadType.EXCHANGE, is_retired=False
    )
    mock_apm.m365.exchange_export.cancel.assert_called_once()
    assert mock_apm.m365.exchange_export.cancel.call_args[0][0].activity_id == "act-uuid-001"

def test_m365_exchange_export_download_search_mode_resolves_by_name(tmp_path: Path) -> None:
    """export download <name> --id should resolve workload by name and call get_download_url_by_activity()."""
    mock_apm = make_mock_apm_with_export(group=False)
    mock_apm.m365.exchange_export.get_download_url_by_activity.return_value = "https://apm.example/dl/token"
    mock_apm.download_file.return_value = None
    mock_apm.saas.list.return_value = ([SAMPLE_TENANT], 1)

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "download",
        "alice@contoso.com", "-t", TENANT_ID,
        "--id", "act-uuid-001", "--filename", str(tmp_path / "out.pst"),
    ])

    assert result.exit_code == 0, result.output
    mock_apm.m365.workloads.get_by_name.assert_called_once_with(
        "alice@contoso.com", TENANT_ID, workload_type=M365WorkloadType.EXCHANGE, is_retired=False
    )

def test_m365_exchange_export_download_autostart_ready_to_download(tmp_path: Path) -> None:
    """export download without --id: when start returns ready_to_download=True, downloads immediately."""
    mock_apm = make_mock_apm_with_export(group=False)
    mock_apm.m365.workloads.get_latest_version.return_value = SAMPLE_VERSION
    start_result = M365ExportStartResult(
        execution_id="auto-exec-001",
        export_name="export.pst",
        ready_to_download=True,
        location=MagicMock(),
        workload=SAMPLE_WL,
        version=SAMPLE_VERSION,
    )
    mock_apm.m365.exchange_export.start.return_value = start_result
    mock_apm.m365.exchange_export.get_download_url_by_ready_result.return_value = "https://apm.example/dl/token"
    mock_apm.download_file.return_value = None

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "download",
        "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
        "--filename", str(tmp_path / "out.pst"), "--yes",
    ])

    assert result.exit_code == 0, result.output
    assert "(Using version:" in result.output
    mock_apm.m365.exchange_export.start.assert_called_once()
    mock_apm.download_file.assert_called_once()

def test_m365_exchange_export_download_autostart_with_version_id_skips_resolved_message(tmp_path: Path) -> None:
    """export download --version-id: calls get_version() and does not print '(Using version: ...)'."""
    mock_apm = make_mock_apm_with_export(group=False)
    mock_apm.m365.workloads.get_version.return_value = SAMPLE_VERSION
    start_result = M365ExportStartResult(
        execution_id="auto-exec-002",
        export_name="export.pst",
        ready_to_download=True,
        location=MagicMock(),
        workload=SAMPLE_WL,
        version=SAMPLE_VERSION,
    )
    mock_apm.m365.exchange_export.start.return_value = start_result
    mock_apm.m365.exchange_export.get_download_url_by_ready_result.return_value = "https://apm.example/dl/token"
    mock_apm.download_file.return_value = None

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "download",
        "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
        "--filename", str(tmp_path / "out.pst"), "--yes", "--version-id", "ver-m365-001",
    ])

    assert result.exit_code == 0, result.output
    assert "(Using version:" not in result.output
    mock_apm.m365.workloads.get_version.assert_called_once_with(SAMPLE_WL, "ver-m365-001")
    mock_apm.m365.workloads.get_latest_version.assert_not_called()

def test_m365_exchange_export_download_autostart_no_wait_exits_0() -> None:
    """export download --no-wait: when start returns ready_to_download=False, exits 0 with message."""
    mock_apm = make_mock_apm_with_export(group=False)
    mock_apm.m365.workloads.get_latest_version.return_value = SAMPLE_VERSION
    start_result = M365ExportStartResult(
        execution_id="async-exec-001",
        export_name="export.pst",
        ready_to_download=False,
        location=MagicMock(),
        workload=SAMPLE_WL,
        version=SAMPLE_VERSION,
    )
    mock_apm.m365.exchange_export.start.return_value = start_result
    mock_apm.m365.exchange_export.get_activity_by_result.return_value = None

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "download",
        "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
        "--filename", "out.pst", "--yes", "--no-wait",
    ])

    assert result.exit_code == 0, result.output
    assert "to get the Activity ID" in result.output  # fallback hint when no activity id is available

def test_m365_exchange_export_download_existing_file_overwrite_declined_exits_4(tmp_path: Path) -> None:
    mock_apm = make_mock_apm_with_export(group=False)
    dest = tmp_path / "out.pst"
    dest.write_bytes(b"existing content")

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "download",
        "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
        "--id", "act-uuid-001", "--filename", str(dest),
    ], input="n\n")

    assert result.exit_code == 4
    assert "Cancelled." in result.output

def test_m365_exchange_export_download_oserror_exits_1(tmp_path: Path) -> None:
    mock_apm = make_mock_apm_with_export(group=False)
    mock_apm.m365.exchange_export.get_download_url_by_activity.return_value = "https://apm.example/dl/token"
    mock_apm.download_file.side_effect = OSError("disk full")

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "download",
        "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
        "--id", "act-uuid-001", "--filename", str(tmp_path / "out.pst"),
    ])

    assert result.exit_code == 1
    assert "Download failed" in result.output or "disk full" in result.output

def test_m365_exchange_export_download_autostart_poll_ready_downloads(tmp_path: Path) -> None:
    """export download: when polling finds READY_TO_DOWNLOAD, downloads the file immediately."""
    from synology_apm.sdk.enums import M365ExportStatus
    from synology_apm.sdk.models.activity import M365ExportActivity

    mock_apm = make_mock_apm_with_export(group=False)
    mock_apm.m365.workloads.get_latest_version.return_value = SAMPLE_VERSION
    start_result = M365ExportStartResult(
        execution_id="poll-exec-001",
        export_name="export.pst",
        ready_to_download=False,
        location=MagicMock(),
        workload=SAMPLE_WL,
        version=SAMPLE_VERSION,
    )
    mock_apm.m365.exchange_export.start.return_value = start_result
    poll_activity = M365ExportActivity(
        activity_id="act-poll-001",
        execution_id="poll-exec-001",
        namespace=NAMESPACE,
        workload_id=WORKLOAD_ID,
        workload_namespace=NAMESPACE,
        source_name="Entire mailbox",
        is_archive_mail=False,
        status=M365ExportStatus.READY_TO_DOWNLOAD,
        started_at=None,
        finished_at=None,
        version_timestamp=None,
    )
    mock_apm.m365.exchange_export.get_activity_by_result.return_value = poll_activity

    async def ready_result_url(result: M365ExportStartResult) -> str:
        if not result.ready_to_download:
            raise ResourceNotReadyError("Export is not ready to download")
        return "https://apm.example/dl/ready-result"

    mock_apm.m365.exchange_export.get_download_url_by_ready_result.side_effect = ready_result_url
    mock_apm.m365.exchange_export.get_download_url_by_activity.return_value = "https://apm.example/dl/activity"
    mock_apm.download_file.return_value = None

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "download",
        "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
        "--filename", str(tmp_path / "out.pst"), "--yes",
    ])

    assert result.exit_code == 0, result.output
    mock_apm.m365.exchange_export.start.assert_called_once()
    mock_apm.m365.exchange_export.get_download_url_by_activity.assert_awaited_once_with(poll_activity)
    mock_apm.download_file.assert_called_once()
    assert mock_apm.download_file.call_args.args[0] == "https://apm.example/dl/activity"

def test_m365_exchange_export_download_autostart_poll_expired_exits_1() -> None:
    """export download: when polling returns EXPIRED (non-downloadable) status, exits 1."""
    from synology_apm.sdk.enums import M365ExportStatus
    from synology_apm.sdk.models.activity import M365ExportActivity

    mock_apm = make_mock_apm_with_export(group=False)
    mock_apm.m365.workloads.get_latest_version.return_value = SAMPLE_VERSION
    start_result = M365ExportStartResult(
        execution_id="poll-exec-002",
        export_name="export.pst",
        ready_to_download=False,
        location=MagicMock(),
        workload=SAMPLE_WL,
        version=SAMPLE_VERSION,
    )
    mock_apm.m365.exchange_export.start.return_value = start_result
    expired_activity = M365ExportActivity(
        activity_id="act-poll-002",
        execution_id="poll-exec-002",
        namespace=NAMESPACE,
        workload_id=WORKLOAD_ID,
        workload_namespace=NAMESPACE,
        source_name="Entire mailbox",
        is_archive_mail=False,
        status=M365ExportStatus.EXPIRED,
        started_at=None,
        finished_at=None,
        version_timestamp=None,
    )
    mock_apm.m365.exchange_export.get_activity_by_result.return_value = expired_activity

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "download",
        "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
        "--filename", "out.pst", "--yes",
    ])

    assert result.exit_code == 1
    assert "Expired" in result.output or "expired" in result.output.lower()


def _interrupted_while_waiting(activity: Any, *, then: Any = None) -> Any:
    """A client whose new export stays ``activity`` (None: not listed yet) until Ctrl+C is pressed.

    A lookup after that finds ``then``, or raises it if it is an exception.
    """
    mock_apm = make_mock_apm_with_export(group=False)
    exports = mock_apm.m365.exchange_export
    mock_apm.m365.workloads.get_latest_version.return_value = SAMPLE_VERSION
    exports.start.return_value = M365ExportStartResult(
        execution_id="poll-exec-003", export_name="export.pst", ready_to_download=False, location=MagicMock(),
        workload=SAMPLE_WL, version=SAMPLE_VERSION,
    )

    def get_activity(_result: Any) -> Any:
        if exports.get_activity_by_result.call_count == 1:
            signal.raise_signal(signal.SIGINT)
            return activity
        if isinstance(then, Exception):
            raise then
        return then

    exports.get_activity_by_result.side_effect = get_activity
    return mock_apm


_PREPARING = dataclasses.replace(representatives.EXPORT_ACTIVITIES["not started"], activity_id="act-poll-003")
_DOWNLOAD = [
    "m365", "exchange", "export", "download",
    "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE, "--filename", "out.pst", "--yes",
]
_QUESTION = "Cancel export task on APM? [y/N] "
_STILL_RUNNING = "  Export task still running on APM."


def test_m365_exchange_export_download_second_ctrl_c_leaves_the_export_running() -> None:
    """The first Ctrl+C, while waiting, brings up the question; the second one answers it."""
    mock_apm = _interrupted_while_waiting(_PREPARING)

    with patch("builtins.input", side_effect=lambda _: signal.raise_signal(signal.SIGINT)):
        result = invoke_cli(mock_apm, _DOWNLOAD)

    assert result.exit_code == 4
    assert result.stderr.splitlines()[-1] == "Cancelled."
    mock_apm.m365.exchange_export.cancel.assert_not_awaited()


def test_m365_exchange_export_download_interrupted_and_canceled() -> None:
    mock_apm = _interrupted_while_waiting(_PREPARING)

    result = invoke_cli(mock_apm, _DOWNLOAD, input="y\n")

    assert result.exit_code == 4
    assert result.stdout.splitlines()[-1] == f"{_QUESTION}✓ Export task canceled."
    mock_apm.m365.exchange_export.cancel.assert_awaited_once_with(_PREPARING)
    mock_apm.download_file.assert_not_awaited()


def test_m365_exchange_export_download_canceled_when_it_is_listed_after_the_answer() -> None:
    mock_apm = _interrupted_while_waiting(None, then=_PREPARING)

    result = invoke_cli(mock_apm, _DOWNLOAD, input="y\n")

    assert result.exit_code == 4
    assert result.stdout.splitlines()[-1] == f"{_QUESTION}✓ Export task canceled."
    mock_apm.m365.exchange_export.cancel.assert_awaited_once_with(_PREPARING)


@pytest.mark.parametrize(("then", "reason"), [
    (None, "it is not listed yet."),
    (APIError("Cannot connect to [apm.corp.com]"), "Cannot connect to [apm.corp.com]"),
], ids=["not listed", "error"])
def test_m365_exchange_export_download_not_canceled_when_it_is_not_found(then: Any, reason: str) -> None:
    mock_apm = _interrupted_while_waiting(None, then=then)

    result = invoke_cli(mock_apm, _DOWNLOAD, input="y\n")

    assert result.exit_code == 4
    assert "canceled" not in result.stdout
    assert f"✗ The export could not be canceled: {reason}" in result.stderr.splitlines()
    lines = result.stdout.splitlines()
    assert lines[-2] == f"{_QUESTION}{_STILL_RUNNING}"
    assert lines[-1].endswith("list alice@contoso.com to check status.")
    mock_apm.m365.exchange_export.cancel.assert_not_awaited()


@pytest.mark.parametrize(("activity", "activity_line"), [
    (_PREPARING, ["  Activity ID: act-poll-003"]), (None, []),
], ids=["listed", "not listed yet"])
def test_m365_exchange_export_download_interrupted_and_kept(activity: Any, activity_line: list[str]) -> None:
    mock_apm = _interrupted_while_waiting(activity)

    result = invoke_cli(mock_apm, _DOWNLOAD, input="n\n")

    assert result.exit_code == 4
    lines = result.stdout.splitlines()
    assert lines[lines.index(f"{_QUESTION}{_STILL_RUNNING}") + 1:-1] == activity_line
    assert lines[-1].endswith("list alice@contoso.com to check status.")
    mock_apm.m365.exchange_export.cancel.assert_not_awaited()


def test_m365_exchange_export_download_finished_before_it_could_be_canceled() -> None:
    mock_apm = _interrupted_while_waiting(None, then=representatives.EXPORT_ACTIVITIES["finished"])

    result = invoke_cli(mock_apm, _DOWNLOAD, input="y\n")

    assert result.exit_code == 4
    lines = result.stdout.splitlines()
    assert lines[-2] == f"{_QUESTION}  Export task has already finished on APM."
    assert lines[-1].endswith("list alice@contoso.com to check status.")
    mock_apm.m365.exchange_export.cancel.assert_not_awaited()


@pytest.mark.parametrize(("activity", "method", "activity_line"), [
    (None, "get_activity_by_result", []),
    (_PREPARING, "cancel", ["  Activity ID: act-poll-003"]),
], ids=["lookup", "cancel request"])
def test_m365_exchange_export_download_ctrl_c_while_canceling_leaves_the_export_running(
    activity: Any, method: str, activity_line: list[str],
) -> None:
    mock_apm = _interrupted_while_waiting(activity)
    request = getattr(mock_apm.m365.exchange_export, method)
    first_answer = request.side_effect

    async def interrupted(argument: Any) -> Any:
        if method == "get_activity_by_result" and request.call_count == 1:
            return first_answer(argument)
        signal.raise_signal(signal.SIGINT)
        await asyncio.sleep(60)

    request.side_effect = interrupted
    result = invoke_cli(mock_apm, _DOWNLOAD, input="y\n")

    assert result.exit_code == 4, result.output
    lines = result.stdout.splitlines()
    assert lines[lines.index(_STILL_RUNNING) + 1:-1] == activity_line
    assert lines[-1].endswith("list alice@contoso.com to check status.")
    assert "Export task canceled" not in result.output


def test_m365_exchange_export_download_end_of_input_leaves_the_export_running() -> None:
    mock_apm = _interrupted_while_waiting(_PREPARING)

    result = invoke_cli(mock_apm, _DOWNLOAD, input="")

    assert result.exit_code == 4
    lines = result.stdout.splitlines()
    assert lines[-4:-1] == [_QUESTION, _STILL_RUNNING, "  Activity ID: act-poll-003"]
    assert lines[-1].endswith("list alice@contoso.com to check status.")
    mock_apm.m365.exchange_export.cancel.assert_not_awaited()


def test_m365_exchange_export_download_interrupted_with_no_input_is_kept_without_asking() -> None:
    mock_apm = _interrupted_while_waiting(_PREPARING)

    result = invoke_cli(mock_apm, ["--no-input", *_DOWNLOAD], input="y\n")

    assert result.exit_code == 4
    assert _QUESTION not in result.output
    assert result.stdout.splitlines()[-3:-1] == [_STILL_RUNNING, "  Activity ID: act-poll-003"]
    mock_apm.m365.exchange_export.cancel.assert_not_awaited()


def test_m365_exchange_export_list_page_all_combines_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    """m365 exchange export list --page-all --limit 1 should fetch every page and render one combined table."""
    from synology_apm.sdk.enums import M365ExportStatus
    from synology_apm.sdk.models.activity import M365ExportActivity

    monkeypatch.setattr("synology_apm.cli.output._PAGE_FETCH_DELAY_SECONDS", 0)
    mock_apm = make_mock_apm_with_export(group=False)
    activity_1 = M365ExportActivity(
        activity_id="act-uuid-001",
        execution_id="188",
        namespace=NAMESPACE,
        workload_id=WORKLOAD_ID,
        workload_namespace=NAMESPACE,
        source_name="Entire mailbox",
        is_archive_mail=False,
        status=M365ExportStatus.READY_TO_DOWNLOAD,
        started_at=None,
        finished_at=None,
        version_timestamp=None,
    )
    activity_2 = dataclasses.replace(activity_1, activity_id="act-uuid-002", source_name="Archive mailbox")
    mock_apm.m365.exchange_export.list.side_effect = [
        ([activity_1], 2),
        ([activity_2], 2),
    ]

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "list",
        "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
        "--limit", "1", "--page-all",
    ])

    assert result.exit_code == 0, result.output
    assert "act-uuid-001" in result.output
    assert "act-uuid-002" in result.output
    assert "Showing 2 of 2" in result.output
    assert mock_apm.m365.exchange_export.list.call_args_list[0].kwargs["offset"] == 0
    assert mock_apm.m365.exchange_export.list.call_args_list[1].kwargs["offset"] == 1


def test_m365_exchange_export_cancel_unknown_id_exits_1() -> None:
    """export cancel --id with an unknown activity id exits 1 without calling cancel()."""
    mock_apm = make_mock_apm_with_export(group=False)

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "cancel",
        "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
        "--id", "no-such-id",
    ])

    assert result.exit_code == 1
    assert "not found" in result.output
    mock_apm.m365.exchange_export.cancel.assert_not_called()

def test_m365_group_export_download_autostart_uses_group_collection(tmp_path: Path) -> None:
    """group export download without --id starts the export via group_export, not exchange_export."""
    mock_apm = make_mock_apm_with_export(group=True)
    mock_apm.m365.workloads.get_latest_version.return_value = SAMPLE_VERSION
    start_result = M365ExportStartResult(
        execution_id="group-exec-001",
        export_name="export.pst",
        ready_to_download=True,
        location=MagicMock(),
        workload=SAMPLE_GROUP_WL,
        version=SAMPLE_VERSION,
    )
    mock_apm.m365.group_export.start.return_value = start_result
    mock_apm.m365.group_export.get_download_url_by_ready_result.return_value = "https://apm.example/dl/token"
    mock_apm.download_file.return_value = None

    result = invoke_cli(mock_apm, [
        "m365", "group", "export", "download",
        "--workload-id", GROUP_WL_ID, "--namespace", GROUP_NAMESPACE,
        "--filename", str(tmp_path / "out.pst"), "--yes",
    ])

    assert result.exit_code == 0, result.output
    mock_apm.m365.group_export.start.assert_called_once()
    mock_apm.m365.exchange_export.start.assert_not_called()
    mock_apm.download_file.assert_called_once()

def test_m365_exchange_export_download_no_wait_shows_activity_id_when_found() -> None:
    mock_apm = make_mock_apm_with_export(group=False)
    mock_apm.m365.workloads.get_latest_version.return_value = SAMPLE_VERSION
    start_result = M365ExportStartResult(
        execution_id="async-exec-002",
        export_name="export.pst",
        ready_to_download=False,
        location=MagicMock(),
        workload=SAMPLE_WL,
        version=SAMPLE_VERSION,
    )
    mock_apm.m365.exchange_export.start.return_value = start_result
    mock_apm.m365.exchange_export.get_activity_by_result.return_value = MagicMock(activity_id="act-uuid-777")

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "download",
        "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
        "--filename", "out.pst", "--yes", "--no-wait",
    ])

    assert result.exit_code == 0, result.output
    assert "Activity ID: act-uuid-777" in result.output

def test_m365_exchange_export_download_direct_mode_unknown_id_exits_1(tmp_path: Path) -> None:
    """export download --id with an unknown activity id exits 1 before requesting a URL."""
    mock_apm = make_mock_apm_with_export(group=False)

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "download",
        "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
        "--id", "no-such-id", "--filename", str(tmp_path / "out.pst"),
    ])

    assert result.exit_code == 1
    assert "not found" in result.output
    mock_apm.m365.exchange_export.get_download_url_by_activity.assert_not_called()

def test_m365_exchange_export_download_reports_progress(tmp_path: Path) -> None:
    mock_apm = make_mock_apm_with_export(group=False)
    mock_apm.m365.exchange_export.get_download_url_by_activity.return_value = "https://apm.example/dl/token"

    async def _fake_download(url: str, dest_path: str, on_progress: Any = None) -> None:
        if on_progress is not None:
            on_progress(10, 100)
            on_progress(100, 100)

    mock_apm.download_file.side_effect = _fake_download

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "download",
        "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
        "--id", "act-uuid-001", "--filename", str(tmp_path / "out.pst"),
    ])

    assert result.exit_code == 0, result.output
    assert "Saved to" in result.output

def test_m365_exchange_export_download_quiet_suppresses_output(tmp_path: Path) -> None:
    mock_apm = make_mock_apm_with_export(group=False)
    mock_apm.m365.exchange_export.get_download_url_by_activity.return_value = "https://apm.example/dl/token"
    mock_apm.download_file.return_value = None

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "download",
        "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE, "--tenant-id", TENANT_ID,
        "--id", "act-uuid-001", "--filename", str(tmp_path / "out.pst"), "--quiet",
    ])

    assert result.exit_code == 0, result.output
    assert result.output.strip() == ""
    mock_apm.download_file.assert_called_once()
    # quiet mode skips the progress bar entirely: no on_progress callback passed at all
    assert "on_progress" not in mock_apm.download_file.call_args.kwargs
    assert len(mock_apm.download_file.call_args.args) == 2

def test_m365_exchange_export_download_oserror_leaves_part_cleanup_to_sdk(tmp_path: Path) -> None:
    """On download failure the CLI must not touch the filesystem itself.

    The SDK stages into a .part file and cleans it up on failure (dest is never
    written), so the CLI's only job is to report the error and exit non-zero. It
    must not unlink dest_path — doing so would delete a pre-existing good file.
    """
    mock_apm = make_mock_apm_with_export(group=False)
    mock_apm.m365.exchange_export.get_download_url_by_activity.return_value = "https://apm.example/dl/token"

    async def _fail_download(url: str, dest_path: str, on_progress: Any = None) -> None:
        # Mirror the real SDK: stage into .part, remove it on failure, never touch dest.
        part = Path(dest_path + ".part")
        part.write_bytes(b"partial")
        part.unlink()
        raise OSError("disk full")

    mock_apm.download_file.side_effect = _fail_download
    dest = tmp_path / "out.pst"

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "download",
        "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
        "--id", "act-uuid-001", "--filename", str(dest), "--yes",
    ])

    assert result.exit_code == 1
    assert "Download failed" in result.output
    assert not dest.exists()
    assert not Path(str(dest) + ".part").exists()


def test_m365_exchange_export_download_oserror_preserves_existing_file(tmp_path: Path) -> None:
    """A failed download must NOT delete a pre-existing file at the destination path."""
    dest = tmp_path / "out.pst"
    dest.write_bytes(b"previous good backup")
    mock_apm = make_mock_apm_with_export(group=False)
    mock_apm.m365.exchange_export.get_download_url_by_activity.return_value = "https://apm.example/dl/token"
    mock_apm.download_file.side_effect = OSError("disk full")

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", "download",
        "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
        "--id", "act-uuid-001", "--filename", str(dest), "--yes",
    ])

    assert result.exit_code == 1
    # The CLI must not have unlinked the user's existing file on failure.
    assert dest.exists()
    assert dest.read_bytes() == b"previous good backup"


# ── Looking up an export behind 500 others ────────────────────────────────────


def _set_export_pages(mock_apm: Any, *, found: bool) -> Any:
    """Put the sample export, or another one, on the second page; return the sample."""
    exports = mock_apm.m365.exchange_export
    [sample], _ = exports.list.return_value
    others = [dataclasses.replace(sample, activity_id=f"other-{i}") for i in range(501)]
    exports.list.side_effect = [(others[:500], 501), ([sample] if found else others[500:], 501)]
    return sample


@pytest.mark.parametrize("action", ["cancel", "download"])
def test_m365_export_finds_activity_on_the_second_page(action: str, tmp_path: Path) -> None:
    mock_apm = make_mock_apm_with_export()
    exports = mock_apm.m365.exchange_export
    sample = _set_export_pages(mock_apm, found=True)
    exports.get_download_url_by_activity.return_value = "https://apm.corp.com/download"
    options = ["--yes"] if action == "cancel" else ["-f", str(tmp_path / "out.pst")]

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", action, "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
        "--id", sample.activity_id, *options,
    ])

    assert result.exit_code == 0, result.output
    assert [c.kwargs for c in exports.list.await_args_list] == [
        {"limit": 500, "offset": 0}, {"limit": 500, "offset": 500},
    ]
    used = exports.cancel if action == "cancel" else exports.get_download_url_by_activity
    used.assert_awaited_once_with(sample)


@pytest.mark.parametrize("action", ["cancel", "download"])
def test_m365_export_reports_not_found_after_the_last_page(action: str) -> None:
    mock_apm = make_mock_apm_with_export()
    sample = _set_export_pages(mock_apm, found=False)

    result = invoke_cli(mock_apm, [
        "m365", "exchange", "export", action, "--workload-id", WORKLOAD_ID, "--namespace", NAMESPACE,
        "--id", sample.activity_id, "--yes",
    ])

    assert result.exit_code == 1
    assert f"Activity '{sample.activity_id}' not found." in result.stderr
    assert mock_apm.m365.exchange_export.list.await_count == 2
