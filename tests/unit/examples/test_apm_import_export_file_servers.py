"""Unit tests for how examples/apm_import_export.py imports File Server workloads."""
from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from _apm_import_export.file_servers import FileServers

from synology_apm.sdk import (
    APMError,
    DuplicateWorkloadError,
    FileServerAddRequest,
    FileServerType,
    FileServerUpdateRequest,
    MachineWorkloadType,
)
from tests.unit.examples._fixtures import (
    make_backup_server,
    make_fake_apm,
    make_file_server_config,
    make_machine_workload,
    make_protection_plan,
)
from tests.unit.examples._import_export_kinds import make_import_context, plan_import, run_import_of

_PLAN_UUID = "123e4567-e89b-12d3-a456-426614174001"
_PLAN = make_protection_plan(plan_id=_PLAN_UUID, name="Daily Backup")
_EXISTING = make_machine_workload(
    workload_type=MachineWorkloadType.FS,
    namespace="ns-apm-server-01",
    fs_config=make_file_server_config(host_ip="10.0.0.10"),
    plan=_PLAN,
)
_KEY = ("10.0.0.10", "admin")


@pytest.fixture
def apm() -> MagicMock:
    apm = make_fake_apm()
    apm.machine.workloads.add_file_server = AsyncMock()
    apm.machine.workloads.update_file_server = AsyncMock()
    return apm


def _context(entry: dict[str, Any], **options: Any) -> Any:
    """An import of one file server into a target that has the plan and the backup server."""
    data = {
        "protection_plans": [{"ref_key": "plan-1", "name_or_id": "Daily Backup"}],
        "file_servers": [{
            "host_ip": "10.0.0.10", "backup_server_ref": "server-1", "plan_ref": "plan-1",
            "login_user": "admin", **entry,
        }],
    }
    defaults: dict[str, Any] = {
        "servers_by_ref": {"server-1": make_backup_server(namespace="ns-apm-server-01")},
        "plans": [_PLAN],
        "fs_passwords": {_KEY: "fs-pw"},
    }
    return make_import_context(data, **{**defaults, **options})


async def test_new_file_server_is_added_with_its_password(apm: MagicMock) -> None:
    assert await run_import_of(FileServers(), _context({"server_type": "smb"}, apm=apm)) == [("create", "ok", "")]

    [request] = apm.machine.workloads.add_file_server.await_args.args
    assert isinstance(request, FileServerAddRequest)
    assert (request.namespace, request.plan_id, request.host_ip) == ("ns-apm-server-01", _PLAN_UUID, "10.0.0.10")
    assert (request.login_user, request.login_password) == ("admin", "fs-pw")
    assert request.server_type is FileServerType.SMB


@pytest.mark.parametrize(
    ("passwords", "message"),
    [
        (None, "no fs-credentials file provided — use --fs-credentials to supply a password"),
        (
            {("192.0.2.99", "admin"): "other-pw"},
            "credential not found for endpoint='10.0.0.10', login_user='admin' in fs-credentials file",
        ),
        ({_KEY: ""}, "password is empty for endpoint='10.0.0.10', login_user='admin' in fs-credentials file"),
    ],
    ids=["no-file", "no-row", "empty-password"],
)
async def test_new_file_server_needs_a_password(
    apm: MagicMock, passwords: dict[tuple[str, ...], str] | None, message: str
) -> None:
    ctx = _context({}, apm=apm, fs_passwords=passwords)

    assert await run_import_of(FileServers(), ctx) == [("error", "failed", message)]
    apm.machine.workloads.add_file_server.assert_not_awaited()


@pytest.mark.parametrize(
    ("passwords", "sent", "warns"),
    [({_KEY: "new-pw"}, "new-pw", False), ({("192.0.2.99", "admin"): "other-pw"}, None, True), (None, None, False)],
    ids=["password", "no-row", "no-file"],
)
async def test_existing_file_server_keeps_its_password_unless_one_is_given(
    apm: MagicMock, capsys: pytest.CaptureFixture[str],
    passwords: dict[tuple[str, ...], str] | None, sent: str | None, warns: bool,
) -> None:
    ctx = _context({}, apm=apm, on_conflict="overwrite", file_servers=[_EXISTING], fs_passwords=passwords)

    assert await run_import_of(FileServers(), ctx) == [("overwrite", "ok", "")]

    workload, request = apm.machine.workloads.update_file_server.await_args.args
    assert workload is _EXISTING
    assert isinstance(request, FileServerUpdateRequest)
    assert request.login_password == sent
    assert ("keeping existing stored password" in capsys.readouterr().err) is warns


@pytest.mark.parametrize(
    ("entry", "existing", "message"),
    [
        ({"server_type": "bogus"}, [], "'bogus' is not a valid FileServerType"),
        ({"host_port": "not-a-number"}, [_EXISTING], "invalid literal for int() with base 10: 'not-a-number'"),
    ],
    ids=["create", "overwrite"],
)
async def test_unusable_field_fails_the_entry(
    apm: MagicMock, entry: dict[str, Any], existing: list[Any], message: str
) -> None:
    ctx = _context(entry, apm=apm, on_conflict="overwrite", file_servers=existing)

    assert await run_import_of(FileServers(), ctx) == [("error", "failed", message)]


async def test_existing_file_server_is_skipped(apm: MagicMock) -> None:
    ctx = _context({}, apm=apm, file_servers=[_EXISTING])

    assert await run_import_of(FileServers(), ctx) == [("skip", "skipped", "")]
    apm.machine.workloads.update_file_server.assert_not_awaited()


async def test_retired_file_server_does_not_count_as_existing(apm: MagicMock) -> None:
    retired = make_machine_workload(
        workload_type=MachineWorkloadType.FS, namespace="ns-apm-server-01", is_retired=True,
        fs_config=make_file_server_config(host_ip="10.0.0.10"), plan=_PLAN,
    )

    assert await plan_import(FileServers(), _context({}, apm=apm, file_servers=[retired])) == ["create"]


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (
            DuplicateWorkloadError("already registered", resource_type="file_server", resource_id="10.0.0.10"),
            "duplicate: already registered",
        ),
        (APMError("server unavailable"), "server unavailable"),
    ],
    ids=["duplicate", "apm-error"],
)
async def test_refused_add_fails_the_entry(apm: MagicMock, error: APMError, message: str) -> None:
    apm.machine.workloads.add_file_server = AsyncMock(side_effect=error)

    assert await run_import_of(FileServers(), _context({}, apm=apm)) == [("create", "failed", message)]


@pytest.mark.parametrize(
    ("entry", "options", "message"),
    [
        ({"host_ip": ""}, {}, "host_ip is required"),
        ({"backup_server_ref": ""}, {}, "backup_server_ref is required"),
        ({"plan_ref": ""}, {}, "plan_ref is required"),
        ({"plan_ref": "plan-99"}, {}, "plan_ref 'plan-99' not found in protection_plans section"),
        ({}, {"plans": []}, "plan 'Daily Backup' (plan_ref='plan-1') not found on this server"),
        (
            {}, {"servers_by_ref": {}},
            "backup_server_ref 'server-1' not found (check reference resolution errors above)",
        ),
    ],
    ids=["no-host-ip", "no-server-ref", "no-plan-ref", "unknown-plan-ref", "plan-not-on-target", "unknown-server-ref"],
)
async def test_unresolved_entry_is_an_error(
    apm: MagicMock, entry: dict[str, Any], options: dict[str, Any], message: str
) -> None:
    kind = FileServers()

    assert await plan_import(kind, _context(entry, apm=apm, **options)) == ["error"]
    assert kind.entries[0].parse_error == message


async def test_entry_with_an_unknown_server_has_no_namespace(apm: MagicMock) -> None:
    """The ref of the document must not pass for the namespace of a backup server."""
    kind = FileServers()

    await plan_import(kind, _context({}, apm=apm, servers_by_ref={}))

    assert kind.entries[0].namespace == ""
