"""Unit tests for the import pipeline in examples/apm_import_export.py.

Covers credential auto-detection, the run_import orchestrator, and main() argument wiring. The
resource kinds have test modules of their own (test_apm_import_export_plans.py, _file_servers.py,
_remote_storages.py and _auto_backup_rules.py).
"""
from __future__ import annotations

import asyncio
import os
import sys
from datetime import time
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, call

import apm_import_export as script
import pytest
import yaml
from _apm_import_export import cli, import_flow
from _apm_import_export.credentials import (
    FILE_SERVER_CREDENTIALS,
    STORAGE_CREDENTIALS,
    CredentialFile,
    find_credentials,
)
from _apm_import_export.protection_plans import plan_names_by_ref
from _apm_import_export.reporting import ItemResult, result_cell, status_line

from synology_apm.sdk import (
    APMError,
    GWSAutoBackupRuleListResult,
    M365AutoBackupRule,
    M365AutoBackupRuleListResult,
    M365CollabServiceSetting,
    MachineWorkloadType,
    ProtectionRetentionPolicy,
    ProtectionSchedule,
    RemoteStorageAddResult,
    RemoteStorageConflictError,
    ResourceNotFoundError,
    RetentionType,
    ScheduleFrequency,
    WorkloadCategory,
)
from tests.unit.examples._fixtures import (
    make_backup_server,
    make_fake_apm,
    make_file_server_config,
    make_machine_workload,
    make_protection_plan,
    make_remote_storage,
    patch_make_client,
)

_MACHINE_PLAN_UUID = "123e4567-e89b-12d3-a456-426614174001"
_M365_PLAN_UUID = "123e4567-e89b-12d3-a456-426614174002"
_TENANT_UUID = "123e4567-e89b-12d3-a456-426614174060"
_GROUP_UUID = "123e4567-e89b-12d3-a456-426614174012"

_RETENTION = ProtectionRetentionPolicy(RetentionType.KEEP_DAYS, days=14)
_SCHEDULE = ProtectionSchedule(ScheduleFrequency.DAILY, start_time=time(2, 0))


@pytest.fixture
def no_interrupt(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep run_import from touching real SIGINT handlers."""
    monkeypatch.setattr(import_flow, "register_interrupt", lambda loop, event: None)
    monkeypatch.setattr(import_flow, "unregister_interrupt", lambda loop: None)


# ── status_line / result_cell ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("result", "message", "expected"),
    [
        ("ok", "", "ok"),
        ("ok", "relink required", "ok (warning: relink required)"),
        ("failed", "backend busy", "failed: backend busy"),
        ("skipped", "", "skipped"),
    ],
    ids=["ok", "ok-with-warning", "failed", "skipped"],
)
def test_result_formats(result: str, message: str, expected: str) -> None:
    """The status line and the final table say the same about an entry."""
    item = ItemResult("DSM-Storage", "remote_storage", "RS 'DSM-Storage'", "create", result, message)

    assert status_line(item) == f"  [create] RS 'DSM-Storage'... {expected}"
    assert result_cell(item) == expected


# ── find_credentials ──────────────────────────────────────────────────────────


_NO_PATHS: dict[CredentialFile, str | None] = {FILE_SERVER_CREDENTIALS: None, STORAGE_CREDENTIALS: None}


def _write_fs_creds(path: Path) -> None:
    path.write_text("endpoint,login_user,password\n10.0.0.10,admin,fs-pw\n", encoding="utf-8")
    os.chmod(path, 0o600)


def _write_rs_creds(path: Path) -> None:
    path.write_text(
        "storage_type,endpoint,vault_name,access_key,secret_key,relink_encryption_key\n"
        "s3_compatible,https://s3.example.com:443,my-bucket,AK,SK,\n",
        encoding="utf-8",
    )
    os.chmod(path, 0o600)


def test_find_credentials_nothing_there_returns_nothing(tmp_path: Path) -> None:
    input_path = str(tmp_path / "config.yaml")

    result = find_credentials(input_path, _NO_PATHS)

    assert result == {}


def test_find_credentials_discovers_sibling_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    input_path = tmp_path / "config.yaml"
    _write_fs_creds(tmp_path / "config.fs-credentials.csv")
    _write_rs_creds(tmp_path / "config.storage-credentials.csv")

    result = find_credentials(str(input_path), _NO_PATHS)

    assert result is not None
    assert result[FILE_SERVER_CREDENTIALS].rows == {("10.0.0.10", "admin"): {"password": "fs-pw"}}
    assert result[STORAGE_CREDENTIALS].rows == {
        ("s3_compatible", "https://s3.example.com:443", "my-bucket"): {
            "access_key": "AK", "secret_key": "SK", "relink_encryption_key": "",
            "tenant_id": "", "client_id": "", "secret": "",
        }
    }
    assert result[STORAGE_CREDENTIALS].path == str(tmp_path / "config.storage-credentials.csv")
    err = capsys.readouterr().err
    assert "Using auto-detected FS credentials:" in err
    assert "Using auto-detected storage credentials:" in err


def test_find_credentials_explicit_fs_load_error_returns_none(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "bad.csv"
    bad.write_text("wrong,header\n", encoding="utf-8")

    result = find_credentials(
        str(tmp_path / "config.yaml"), {**_NO_PATHS, FILE_SERVER_CREDENTIALS: str(bad)}
    )

    assert result is None
    assert "Error loading fs-credentials file" in capsys.readouterr().err


def test_find_credentials_explicit_storage_load_error_returns_none(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    result = find_credentials(
        str(tmp_path / "config.yaml"), {**_NO_PATHS, STORAGE_CREDENTIALS: str(tmp_path / "missing.csv")}
    )

    assert result is None
    assert "Error loading storage-credentials file" in capsys.readouterr().err


# ── plan_names_by_ref ─────────────────────────────────────────────────────


def test_plan_names_by_ref_skips_entry_missing_ref_key_or_name_or_id() -> None:
    data: dict[str, Any] = {
        "protection_plans": [
            {"ref_key": "", "name_or_id": "Daily Backup"},
            {"ref_key": "plan-1", "name_or_id": ""},
        ]
    }

    assert plan_names_by_ref(data["protection_plans"], []) == {}


def test_plan_names_by_ref_resolves_uuid_to_stub_name() -> None:
    stub = make_protection_plan(plan_id=_MACHINE_PLAN_UUID, name="Daily Backup")
    data: dict[str, Any] = {
        "protection_plans": [{"ref_key": "plan-1", "name_or_id": _MACHINE_PLAN_UUID}]
    }

    assert plan_names_by_ref(data["protection_plans"], [stub]) == {"plan-1": "Daily Backup"}


def test_plan_names_by_ref_unmatched_uuid_is_omitted() -> None:
    data: dict[str, Any] = {
        "protection_plans": [{"ref_key": "plan-1", "name_or_id": _MACHINE_PLAN_UUID}]
    }

    assert plan_names_by_ref(data["protection_plans"], []) == {}


def test_plan_names_by_ref_uses_name_as_is() -> None:
    data: dict[str, Any] = {
        "protection_plans": [{"ref_key": "plan-1", "name_or_id": "Daily Backup"}]
    }

    assert plan_names_by_ref(data["protection_plans"], []) == {"plan-1": "Daily Backup"}


# ── run_import ────────────────────────────────────────────────────────────────


def _fs_raw(**overrides: Any) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "host_ip": "10.0.0.10",
        "backup_server_ref": "server-1",
        "plan_ref": "plan-1",
        "login_user": "admin",
    }
    raw.update(overrides)
    return raw


def _rs_yaml_entry(**overrides: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "ref_key": "storage-1",
        "name_or_id": "tiering-remote",
        "endpoint": "https://s3.example.com:443",
        "storage_type": "s3_compatible",
        "encryption_enabled": False,
        "vault_name": "my-bucket",
        "trust_self_signed": True,
    }
    entry.update(overrides)
    return entry


def _empty_rules_result(
    rules: tuple[M365AutoBackupRule, ...] = (),
    **collab: M365CollabServiceSetting,
) -> M365AutoBackupRuleListResult:
    disabled = M365CollabServiceSetting(plan_id="", namespace="")
    return M365AutoBackupRuleListResult(
        rules=rules,
        group_exchange=collab.get("group_exchange", disabled),
        mysite=collab.get("mysite", disabled),
        sharepoint=collab.get("sharepoint", disabled),
        teams=collab.get("teams", disabled),
    )


def _write_import_yaml(tmp_path: Path, data: dict[str, Any]) -> str:
    p = tmp_path / "config.yaml"
    p.write_text(yaml.safe_dump({"version": 1, **data}), encoding="utf-8")
    return str(p)


def _machine_plan_yaml(**overrides: Any) -> dict[str, Any]:
    d: dict[str, Any] = {
        "ref_key": "plan-1",
        "name_or_id": "Daily Backup",
        "type": "machine",
        "retention": {"type": "keep_days", "days": 14},
        "schedule": {"frequency": "daily", "start_time": "02:00", "weekdays": []},
    }
    d.update(overrides)
    return d


async def test_run_import_full_pipeline_happy_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_interrupt: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A YAML covering every section runs the whole pipeline: RS create with
    encryption-key write-back, deferred plan/tiering resolution against the newly created
    storage, plan overwrite/create, FS create, and M365 rule + collab application."""
    input_path = _write_import_yaml(tmp_path, {
        "backup_servers": [{"ref_key": "server-1", "name_or_id": "apm-server-01"}],
        "remote_storages": [_rs_yaml_entry()],
        "protection_plans": [
            _machine_plan_yaml(backup_copy={
                "destination_type": "remote_storage",
                "destination_ref": "storage-1",
                "retention": {"type": "keep_days", "days": 7},
                "schedule": {"frequency": "after_backup", "start_time": None, "weekdays": []},
            }),
            {
                "ref_key": "plan-2",
                "name_or_id": "M365 Daily Backup",
                "type": "m365",
                "retention": {"type": "keep_versions", "versions": 10},
                "schedule": {"frequency": "daily", "start_time": "03:00", "weekdays": []},
            },
        ],
        "retirement_plans": [{"name_or_id": "Compliance Retention", "retention_days": 365}],
        "tiering_plans": [{
            "name_or_id": "Tier Old Versions",
            "tiering_after_days": 30,
            "destination_ref": "storage-1",
            "daily_check_time": "20:00",
        }],
        "file_servers": [_fs_raw()],
        "saas_tenants": [{"ref_key": "tenant-1", "tenant_id": _TENANT_UUID}],
        "m365_auto_backup_rules": [{
            "tenant_ref": "tenant-1",
            "user_rules": [{
                "backup_server_ref": "server-1",
                "plan_ref": "plan-2",
                "exchange_groups": [_GROUP_UUID],
            }],
            "collab_services": {
                "sharepoint": {"backup_server_ref": "server-1", "plan_ref": "plan-2"},
            },
        }],
    })
    _write_fs_creds(tmp_path / "config.fs-credentials.csv")
    rs_creds_path = tmp_path / "config.storage-credentials.csv"
    _write_rs_creds(rs_creds_path)

    bs = make_backup_server(name="apm-server-01", namespace="ns-apm-server-01")
    machine_stub = make_protection_plan(plan_id=_MACHINE_PLAN_UUID, name="Daily Backup")
    m365_stub = make_protection_plan(
        plan_id=_M365_PLAN_UUID, name="M365 Daily Backup", category=WorkloadCategory.M365
    )
    created_rs = make_remote_storage(name="tiering-remote")

    apm = make_fake_apm()
    apm.backup_servers.list = AsyncMock(return_value=([bs], 1))
    apm.remote_storages.list = AsyncMock(return_value=([], 0))
    apm.machine.plans.list = AsyncMock(return_value=([machine_stub], 1))
    apm.m365.plans.list = AsyncMock(return_value=([], 0))
    apm.machine.workloads.list = AsyncMock(return_value=([], 0))
    apm.retirement_plans.get_by_name = AsyncMock(side_effect=ResourceNotFoundError(
        "not found", resource_type="RetirementPlan", resource_id="Compliance Retention"
    ))
    apm.tiering_plans.get_by_name = AsyncMock(side_effect=ResourceNotFoundError(
        "not found", resource_type="TieringPlan", resource_id="Tier Old Versions"
    ))
    apm.remote_storages.add = AsyncMock(return_value=RemoteStorageAddResult(
        storage=created_rs, encryption_key="NEWKEY123", relink_warning=None
    ))
    apm.machine.plans.update = AsyncMock()
    # The M365 rule resolves its plan_id from this create() return value directly
    # (no re-fetch of the plan list), so it must return the real created plan.
    apm.m365.plans.create = AsyncMock(return_value=m365_stub)
    apm.retirement_plans.create = AsyncMock()
    apm.tiering_plans.create = AsyncMock()
    apm.machine.workloads.add_file_server = AsyncMock()
    apm.m365.auto_backup_rules.list = AsyncMock(return_value=_empty_rules_result())
    apm.m365.auto_backup_rules.create = AsyncMock()
    apm.m365.auto_backup_rules.update_collab_settings = AsyncMock()
    patch_make_client(monkeypatch, import_flow, apm)

    exit_code = await import_flow.run_import(
        input_path, on_conflict="overwrite", dry_run=False, yes=True, concurrency=2
    )

    assert exit_code == 0
    # Remote storage created, issued key written back to the credentials CSV with a backup.
    apm.remote_storages.add.assert_awaited_once()
    assert "NEWKEY123" in rs_creds_path.read_text(encoding="utf-8")
    bak_files = list(tmp_path.glob("config.storage-credentials.csv.*.bak"))
    assert len(bak_files) == 1
    assert "NEWKEY123" not in bak_files[0].read_text(encoding="utf-8")
    # Existing machine plan overwritten with the backup copy resolved to the new storage.
    update_args = apm.machine.plans.update.await_args.args
    assert update_args[0] == _MACHINE_PLAN_UUID
    assert update_args[1].name == "Daily Backup"
    assert update_args[1].backup_copy is not None
    assert update_args[1].backup_copy.destination is created_rs
    # New M365 / retirement / tiering plans created.
    assert apm.m365.plans.create.await_args.args[0].name == "M365 Daily Backup"
    assert apm.retirement_plans.create.await_args.args[0].retention_days == 365
    tiering_req = apm.tiering_plans.create.await_args.args[0]
    assert tiering_req.tiering_after_days == 30
    assert tiering_req.destination is created_rs
    # File server created with the credential from the CSV.
    fs_req = apm.machine.workloads.add_file_server.await_args.args[0]
    assert fs_req.login_password == "fs-pw"
    assert fs_req.plan_id == _MACHINE_PLAN_UUID
    assert fs_req.namespace == "ns-apm-server-01"
    # M365 rule and collab settings applied against the plan created before them.
    apm.m365.auto_backup_rules.create.assert_awaited_once_with(
        tenant_id=_TENANT_UUID,
        namespace="ns-apm-server-01",
        plan_id=_M365_PLAN_UUID,
        exchange_group_ids=[_GROUP_UUID],
        onedrive_group_ids=[],
        chat_group_ids=[],
    )
    collab_kwargs = apm.m365.auto_backup_rules.update_collab_settings.await_args.kwargs
    assert collab_kwargs["sharepoint"] == M365CollabServiceSetting(
        plan_id=_M365_PLAN_UUID, namespace="ns-apm-server-01"
    )
    assert collab_kwargs["group_exchange"] is None
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "succeeded, 0 failed." in captured.err


async def test_run_import_dry_run_prints_plan_without_executing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    input_path = _write_import_yaml(
        tmp_path, {"protection_plans": [_machine_plan_yaml()]}
    )
    apm = make_fake_apm()
    apm.machine.plans.create = AsyncMock()
    patch_make_client(monkeypatch, import_flow, apm)

    exit_code = await import_flow.run_import(
        input_path, on_conflict="skip", dry_run=True, yes=True
    )

    assert exit_code == 0
    apm.machine.plans.create.assert_not_awaited()
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "1 to create, 0 to overwrite, 0 to skip, 0 errors." in captured.err


async def test_run_import_confirmation_declined_aborts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    input_path = _write_import_yaml(
        tmp_path, {"protection_plans": [_machine_plan_yaml()]}
    )
    apm = make_fake_apm()
    apm.machine.plans.create = AsyncMock()
    patch_make_client(monkeypatch, import_flow, apm)

    async def _decline(message: str) -> bool:
        return False

    monkeypatch.setattr(import_flow, "prompt_yes_no", _decline)

    exit_code = await import_flow.run_import(
        input_path, on_conflict="skip", dry_run=False, yes=False
    )

    assert exit_code == 0
    apm.machine.plans.create.assert_not_awaited()
    assert "Aborted." in capsys.readouterr().err


async def test_run_import_all_skips_reports_nothing_to_do(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    input_path = _write_import_yaml(
        tmp_path, {"protection_plans": [_machine_plan_yaml()]}
    )
    stub = make_protection_plan(plan_id=_MACHINE_PLAN_UUID, name="Daily Backup")
    apm = make_fake_apm()
    apm.machine.plans.list = AsyncMock(return_value=([stub], 1))
    apm.machine.plans.update = AsyncMock()
    patch_make_client(monkeypatch, import_flow, apm)

    exit_code = await import_flow.run_import(
        input_path, on_conflict="skip", dry_run=False, yes=True
    )

    assert exit_code == 0
    apm.machine.plans.update.assert_not_awaited()
    assert "Nothing to do." in capsys.readouterr().err


async def test_run_import_failed_create_returns_one(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_interrupt: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    input_path = _write_import_yaml(
        tmp_path, {"protection_plans": [_machine_plan_yaml()]}
    )
    apm = make_fake_apm()
    apm.machine.plans.create = AsyncMock(side_effect=APMError("backend busy"))
    patch_make_client(monkeypatch, import_flow, apm)

    exit_code = await import_flow.run_import(
        input_path, on_conflict="skip", dry_run=False, yes=True
    )

    assert exit_code == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "0 succeeded, 1 failed." in captured.err


async def test_run_import_unresolved_backup_server_ref_aborts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    input_path = _write_import_yaml(tmp_path, {
        "backup_servers": [{"ref_key": "server-1", "name_or_id": "no-such-server"}],
        "file_servers": [_fs_raw()],
    })
    apm = make_fake_apm()
    patch_make_client(monkeypatch, import_flow, apm)

    exit_code = await import_flow.run_import(
        input_path, on_conflict="skip", dry_run=False, yes=True
    )

    assert exit_code == 1
    err = capsys.readouterr().err
    assert "reference resolution error" in err
    assert "Aborting import due to unresolved references." in err


async def test_run_import_unresolved_remote_storage_ref_aborts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An RS ref entry with no credentials row and no live match aborts the import."""
    input_path = _write_import_yaml(tmp_path, {
        "remote_storages": [{"ref_key": "storage-1", "name_or_id": "no-such-storage"}],
    })
    apm = make_fake_apm()
    patch_make_client(monkeypatch, import_flow, apm)

    exit_code = await import_flow.run_import(
        input_path, on_conflict="skip", dry_run=False, yes=True
    )

    assert exit_code == 1
    err = capsys.readouterr().err
    assert "1 unresolved remote storage reference(s):" in err


async def test_run_import_credential_load_error_returns_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A malformed explicit --fs-credentials file aborts the import before any APM
    connection is made (find_credentials returning None)."""
    input_path = _write_import_yaml(tmp_path, {})
    bad_creds = tmp_path / "bad.csv"
    bad_creds.write_text("wrong,header\n", encoding="utf-8")

    exit_code = await import_flow.run_import(
        input_path, on_conflict="skip", dry_run=False, yes=True,
        fs_credentials_path=str(bad_creds),
    )

    assert exit_code == 1
    assert "Error loading fs-credentials file" in capsys.readouterr().err


async def test_run_import_saas_and_gws_domain_ref_warnings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Malformed saas_tenants/gws_domains entries print their own ref-map-build warnings."""
    input_path = _write_import_yaml(tmp_path, {
        "saas_tenants": [{"ref_key": "tenant-1"}],  # missing tenant_id
        "gws_domains": [{"ref_key": "domain-1"}],   # missing domain
    })
    apm = make_fake_apm()
    patch_make_client(monkeypatch, import_flow, apm)

    exit_code = await import_flow.run_import(input_path, on_conflict="skip", dry_run=False, yes=True)

    assert exit_code == 0
    err = capsys.readouterr().err
    assert "Warning: saas_tenants: saas_tenants ref_key='tenant-1' missing 'tenant_id'" in err
    assert "Warning: gws_domains: gws_domains ref_key='domain-1' missing 'domain'" in err


async def test_run_import_interrupt_mid_flight_skips_remaining_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An interrupt fired before the first storage/plan/file server SDK call causes all three to
    skip rather than proceed."""
    input_path = _write_import_yaml(tmp_path, {
        "remote_storages": [_rs_yaml_entry()],
        "protection_plans": [_machine_plan_yaml()],
        "file_servers": [_fs_raw()],
    })
    _write_fs_creds(tmp_path / "config.fs-credentials.csv")
    _write_rs_creds(tmp_path / "config.storage-credentials.csv")

    apm = make_fake_apm()
    apm.backup_servers.list = AsyncMock(return_value=([], 0))
    apm.remote_storages.list = AsyncMock(return_value=([], 0))
    apm.machine.plans.list = AsyncMock(return_value=([], 0))
    apm.m365.plans.list = AsyncMock(return_value=([], 0))
    apm.machine.workloads.list = AsyncMock(return_value=([], 0))
    apm.machine.plans.create = AsyncMock()
    apm.remote_storages.add = AsyncMock()
    apm.machine.workloads.add_file_server = AsyncMock()
    patch_make_client(monkeypatch, import_flow, apm)

    def _fake_register_interrupt(loop: Any, event: asyncio.Event) -> None:
        event.set()

    monkeypatch.setattr(import_flow, "register_interrupt", _fake_register_interrupt)
    monkeypatch.setattr(import_flow, "unregister_interrupt", lambda loop: None)

    exit_code = await import_flow.run_import(
        input_path, on_conflict="skip", dry_run=False, yes=True, concurrency=2
    )

    assert exit_code == 0
    apm.remote_storages.add.assert_not_awaited()
    apm.machine.plans.create.assert_not_awaited()
    apm.machine.workloads.add_file_server.assert_not_awaited()


async def test_run_import_m365_prefetch_failure_warns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """A failure fetching existing M365 rules while planning warns per tenant
    rather than aborting."""
    input_path = _write_import_yaml(tmp_path, {
        "saas_tenants": [{"ref_key": "tenant-1", "tenant_id": _TENANT_UUID}],
        "backup_servers": [{"ref_key": "server-1", "name_or_id": "apm-server-01"}],
        "protection_plans": [{
            "ref_key": "plan-2", "name_or_id": "M365 Daily Backup", "type": "m365",
            "retention": {"type": "keep_versions", "versions": 10},
            "schedule": {"frequency": "daily", "start_time": "03:00", "weekdays": []},
        }],
        "m365_auto_backup_rules": [{
            "tenant_ref": "tenant-1",
            "user_rules": [{"backup_server_ref": "server-1", "plan_ref": "plan-2"}],
        }],
    })
    bs = make_backup_server(name="apm-server-01", namespace="ns-apm-server-01")
    m365_stub = make_protection_plan(
        plan_id=_M365_PLAN_UUID, name="M365 Daily Backup", category=WorkloadCategory.M365
    )
    apm = make_fake_apm()
    apm.backup_servers.list = AsyncMock(return_value=([bs], 1))
    apm.remote_storages.list = AsyncMock(return_value=([], 0))
    apm.machine.plans.list = AsyncMock(return_value=([], 0))
    apm.m365.plans.list = AsyncMock(return_value=([m365_stub], 1))
    apm.machine.workloads.list = AsyncMock(return_value=([], 0))
    apm.m365.auto_backup_rules.list = AsyncMock(side_effect=APMError("tenant offline"))
    patch_make_client(monkeypatch, import_flow, apm)

    exit_code = await import_flow.run_import(
        input_path, on_conflict="overwrite", dry_run=True, yes=True, concurrency=2
    )

    assert exit_code == 0
    err = capsys.readouterr().err
    assert f"could not fetch existing rules for tenant '{_TENANT_UUID}'" in err


def _rs_backed_machine_plan_yaml() -> dict[str, Any]:
    return _machine_plan_yaml(backup_copy={
        "destination_type": "remote_storage",
        "destination_ref": "storage-1",
        "retention": {"type": "keep_days", "days": 7},
        "schedule": {"frequency": "after_backup", "start_time": None, "weekdays": []},
    })


async def test_run_import_rs_creation_fallback_locates_storage_after_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_interrupt: None,
) -> None:
    """When add() fails with a conflict (another client registered the same storage
    concurrently), the fallback re-fetch still locates it by name, so a dependent plan's
    deferred backup_copy destination resolves correctly instead of being left unresolved."""
    input_path = _write_import_yaml(tmp_path, {
        "remote_storages": [_rs_yaml_entry()],
        "protection_plans": [_rs_backed_machine_plan_yaml()],
    })
    _write_rs_creds(tmp_path / "config.storage-credentials.csv")
    machine_stub = make_protection_plan(plan_id=_MACHINE_PLAN_UUID, name="Daily Backup")
    found_rs = make_remote_storage(name="tiering-remote")

    apm = make_fake_apm()
    apm.backup_servers.list = AsyncMock(return_value=([], 0))
    apm.remote_storages.list = AsyncMock(side_effect=[([], 0), ([found_rs], 1)])
    apm.machine.plans.list = AsyncMock(return_value=([machine_stub], 1))
    apm.m365.plans.list = AsyncMock(return_value=([], 0))
    apm.machine.workloads.list = AsyncMock(return_value=([], 0))
    apm.remote_storages.add = AsyncMock(side_effect=RemoteStorageConflictError(
        "already registered", resource_type="RemoteStorage", resource_id="tiering-remote"
    ))
    apm.machine.plans.update = AsyncMock()
    patch_make_client(monkeypatch, import_flow, apm)

    exit_code = await import_flow.run_import(
        input_path, on_conflict="overwrite", dry_run=False, yes=True, concurrency=2
    )

    assert exit_code == 1  # the RS entry itself still failed, even though the plan resolved
    update_args = apm.machine.plans.update.await_args.args
    assert update_args[1].backup_copy is not None
    assert update_args[1].backup_copy.destination is found_rs


async def test_run_import_plan_action_flips_to_error_when_rs_never_resolves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_interrupt: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """When RS creation fails and the fallback re-fetch still can't find a match, a dependent
    plan's deferred backup_copy resolution fails too -- its action flips to "error" (via the
    post-RS-creation re-parse) rather than the plan silently going through without its
    backup_copy."""
    input_path = _write_import_yaml(tmp_path, {
        "remote_storages": [_rs_yaml_entry()],
        "protection_plans": [_rs_backed_machine_plan_yaml()],
    })
    _write_rs_creds(tmp_path / "config.storage-credentials.csv")
    machine_stub = make_protection_plan(plan_id=_MACHINE_PLAN_UUID, name="Daily Backup")

    apm = make_fake_apm()
    apm.backup_servers.list = AsyncMock(return_value=([], 0))
    apm.remote_storages.list = AsyncMock(side_effect=[([], 0), ([], 0)])
    apm.machine.plans.list = AsyncMock(return_value=([machine_stub], 1))
    apm.m365.plans.list = AsyncMock(return_value=([], 0))
    apm.machine.workloads.list = AsyncMock(return_value=([], 0))
    apm.remote_storages.add = AsyncMock(side_effect=RemoteStorageConflictError(
        "already registered", resource_type="RemoteStorage", resource_id="tiering-remote"
    ))
    apm.machine.plans.update = AsyncMock()
    patch_make_client(monkeypatch, import_flow, apm)

    exit_code = await import_flow.run_import(
        input_path, on_conflict="overwrite", dry_run=False, yes=True, concurrency=2
    )

    assert exit_code == 1
    apm.machine.plans.update.assert_not_awaited()
    err = capsys.readouterr().err
    assert "[error] 'Daily Backup'" in err


async def test_run_import_fs_and_rs_overwrite_end_to_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_interrupt: None,
) -> None:
    """When the target server already has a matching FS workload and RS (matched by UUID),
    both are updated rather than created."""
    rs_uuid = "123e4567-e89b-12d3-a456-426614174099"
    input_path = _write_import_yaml(tmp_path, {
        "backup_servers": [{"ref_key": "server-1", "name_or_id": "apm-server-01"}],
        "protection_plans": [_machine_plan_yaml()],
        "file_servers": [_fs_raw()],
        "remote_storages": [_rs_yaml_entry(name_or_id=rs_uuid)],
    })
    _write_fs_creds(tmp_path / "config.fs-credentials.csv")
    _write_rs_creds(tmp_path / "config.storage-credentials.csv")

    bs = make_backup_server(name="apm-server-01", namespace="ns-apm-server-01")
    machine_stub = make_protection_plan(plan_id=_MACHINE_PLAN_UUID, name="Daily Backup")
    existing_fs_wl = make_machine_workload(
        workload_type=MachineWorkloadType.FS,
        namespace="ns-apm-server-01",
        fs_config=make_file_server_config(host_ip="10.0.0.10"),
        plan=machine_stub,
    )
    existing_rs = make_remote_storage(storage_id=rs_uuid, name="tiering-remote")

    apm = make_fake_apm()
    apm.backup_servers.list = AsyncMock(return_value=([bs], 1))
    apm.remote_storages.list = AsyncMock(return_value=([existing_rs], 1))
    apm.machine.plans.list = AsyncMock(return_value=([machine_stub], 1))
    apm.m365.plans.list = AsyncMock(return_value=([], 0))
    apm.machine.workloads.list = AsyncMock(return_value=([existing_fs_wl], 1))
    apm.machine.plans.update = AsyncMock()
    apm.machine.workloads.update_file_server = AsyncMock()
    apm.remote_storages.update = AsyncMock()
    patch_make_client(monkeypatch, import_flow, apm)

    exit_code = await import_flow.run_import(
        input_path, on_conflict="overwrite", dry_run=False, yes=True, concurrency=2
    )

    assert exit_code == 0
    apm.machine.workloads.update_file_server.assert_awaited_once()
    assert apm.machine.workloads.update_file_server.await_args.args[0] is existing_fs_wl
    apm.remote_storages.update.assert_awaited_once()
    assert apm.remote_storages.update.await_args.args[0] is existing_rs


async def test_run_import_gws_full_pipeline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_interrupt: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """GWS-flavored variant of test_run_import_full_pipeline_happy_path (gws_domains +
    gws_auto_backup_rules instead of saas_tenants + m365_auto_backup_rules)."""
    gws_plan_uuid = "123e4567-e89b-12d3-a456-426614174003"
    input_path = _write_import_yaml(tmp_path, {
        "backup_servers": [{"ref_key": "server-1", "name_or_id": "apm-server-01"}],
        "protection_plans": [{
            "ref_key": "plan-2",
            "name_or_id": "GWS Daily Backup",
            "type": "gws",
            "retention": {"type": "keep_versions", "versions": 10},
            "schedule": {"frequency": "daily", "start_time": "03:00", "weekdays": []},
        }],
        "gws_domains": [{"ref_key": "domain-1", "domain": "gwsdemo.example.com"}],
        "gws_auto_backup_rules": [{
            "domain_ref": "domain-1",
            "user_rules": [{
                "backup_server_ref": "server-1",
                "plan_ref": "plan-2",
                "mail_groups": [_GROUP_UUID],
            }],
            "collab_services": {
                "shared_drive": {"backup_server_ref": "server-1", "plan_ref": "plan-2"},
            },
        }],
    })

    bs = make_backup_server(name="apm-server-01", namespace="ns-apm-server-01")
    gws_stub = make_protection_plan(
        plan_id=gws_plan_uuid, name="GWS Daily Backup", category=WorkloadCategory.GWS
    )

    apm = make_fake_apm()
    apm.backup_servers.list = AsyncMock(return_value=([bs], 1))
    apm.remote_storages.list = AsyncMock(return_value=([], 0))
    apm.machine.plans.list = AsyncMock(return_value=([], 0))
    apm.m365.plans.list = AsyncMock(return_value=([], 0))
    apm.gws.plans.list = AsyncMock(return_value=([], 0))
    apm.machine.workloads.list = AsyncMock(return_value=([], 0))
    # The GWS rule resolves its plan_id from this create() return value directly
    # (no re-fetch of the plan list), mirroring the M365 happy-path test.
    apm.gws.plans.create = AsyncMock(return_value=gws_stub)
    apm.gws.auto_backup_rules.list = AsyncMock(return_value=GWSAutoBackupRuleListResult(
        rules=(), shared_drive_setting=None,
        include_unlicensed_accounts=False, include_archived_accounts=False,
    ))
    apm.gws.auto_backup_rules.create = AsyncMock()
    apm.gws.auto_backup_rules.update_collab_settings = AsyncMock()
    patch_make_client(monkeypatch, import_flow, apm)

    exit_code = await import_flow.run_import(
        input_path, on_conflict="overwrite", dry_run=False, yes=True, concurrency=2
    )

    assert exit_code == 0
    assert apm.gws.plans.create.await_args.args[0].name == "GWS Daily Backup"
    apm.gws.auto_backup_rules.create.assert_awaited_once_with(
        domain="gwsdemo.example.com",
        namespace="ns-apm-server-01",
        plan_id=gws_plan_uuid,
        mail_group_ids=[_GROUP_UUID],
        calendar_group_ids=[],
        contact_group_ids=[],
        drive_group_ids=[],
    )
    collab_kwargs = apm.gws.auto_backup_rules.update_collab_settings.await_args.kwargs
    assert collab_kwargs["shared_drive"].plan_id == gws_plan_uuid
    err = capsys.readouterr().err
    assert "Checking existing GWS auto-backup rules..." in err
    assert "GWS gws_user_rule" in err
    assert "GWS gws_shared_drive" in err


async def test_run_import_gws_prefetch_failure_warns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """GWS-flavored variant of test_run_import_m365_prefetch_failure_warns: a failure fetching
    existing GWS rules while planning warns per domain rather than
    aborting."""
    input_path = _write_import_yaml(tmp_path, {
        "backup_servers": [{"ref_key": "server-1", "name_or_id": "apm-server-01"}],
        "protection_plans": [{
            "ref_key": "plan-2", "name_or_id": "GWS Daily Backup", "type": "gws",
            "retention": {"type": "keep_versions", "versions": 10},
            "schedule": {"frequency": "daily", "start_time": "03:00", "weekdays": []},
        }],
        "gws_domains": [{"ref_key": "domain-1", "domain": "gwsdemo.example.com"}],
        "gws_auto_backup_rules": [{
            "domain_ref": "domain-1",
            "user_rules": [{"backup_server_ref": "server-1", "plan_ref": "plan-2"}],
        }],
    })
    bs = make_backup_server(name="apm-server-01", namespace="ns-apm-server-01")
    gws_stub = make_protection_plan(
        plan_id="123e4567-e89b-12d3-a456-426614174003", name="GWS Daily Backup",
        category=WorkloadCategory.GWS,
    )
    apm = make_fake_apm()
    apm.backup_servers.list = AsyncMock(return_value=([bs], 1))
    apm.remote_storages.list = AsyncMock(return_value=([], 0))
    apm.machine.plans.list = AsyncMock(return_value=([], 0))
    apm.m365.plans.list = AsyncMock(return_value=([], 0))
    apm.gws.plans.list = AsyncMock(return_value=([gws_stub], 1))
    apm.machine.workloads.list = AsyncMock(return_value=([], 0))
    apm.gws.auto_backup_rules.list = AsyncMock(side_effect=APMError("domain offline"))
    patch_make_client(monkeypatch, import_flow, apm)

    exit_code = await import_flow.run_import(
        input_path, on_conflict="overwrite", dry_run=True, yes=True, concurrency=2
    )

    assert exit_code == 0
    err = capsys.readouterr().err
    assert "could not fetch existing rules for domain 'gwsdemo.example.com'" in err


async def test_run_import_invalid_yaml_returns_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    p = tmp_path / "config.yaml"
    p.write_text("version: 2\n", encoding="utf-8")

    exit_code = await import_flow.run_import(str(p), on_conflict="skip", dry_run=False, yes=True)

    assert exit_code == 1
    assert "Error loading" in capsys.readouterr().err


async def test_run_import_no_matching_entries_returns_zero(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    input_path = _write_import_yaml(
        tmp_path, {"protection_plans": [_machine_plan_yaml()]}
    )
    apm = make_fake_apm()
    patch_make_client(monkeypatch, import_flow, apm)

    exit_code = await import_flow.run_import(
        input_path, on_conflict="skip", dry_run=False, yes=True,
        import_types={"retirement-plan"},
    )

    assert exit_code == 0
    assert "No matching entries found" in capsys.readouterr().err


# ── main() argument wiring ────────────────────────────────────────────────────


_ALL_IMPORT_TYPES = (
    "remote-storage", "protection-plan", "retirement-plan",
    "tiering-plan", "file-server", "m365-auto-backup-rule", "gws-auto-backup-rule",
)


@pytest.fixture
def wired_main(monkeypatch: pytest.MonkeyPatch) -> tuple[MagicMock, MagicMock]:
    """Patch run_export/run_import (and run_main) so main() only records the call args."""
    run_export = MagicMock(name="run_export")
    run_import = MagicMock(name="run_import")
    monkeypatch.setattr(cli, "run_export", run_export)
    monkeypatch.setattr(cli, "run_import", run_import)
    monkeypatch.setattr(cli, "run_main", MagicMock(name="run_main"))
    return run_export, run_import


def test_main_export_defaults(
    monkeypatch: pytest.MonkeyPatch, wired_main: tuple[MagicMock, MagicMock]
) -> None:
    run_export, _ = wired_main
    monkeypatch.setattr(sys, "argv", ["apm_import_export.py", "export", "out.yaml"])

    script.main()

    assert run_export.call_args == call("out.yaml", 5, True, False, profile=None)


def test_main_export_flags(
    monkeypatch: pytest.MonkeyPatch, wired_main: tuple[MagicMock, MagicMock]
) -> None:
    run_export, _ = wired_main
    monkeypatch.setattr(sys, "argv", [
        "apm_import_export.py", "export", "out.yaml",
        "--concurrency", "3", "--no-credentials-template", "--yes", "--profile", "lab",
    ])

    script.main()

    assert run_export.call_args == call("out.yaml", 3, False, True, profile="lab")


def test_main_import_defaults_expand_type_all(
    monkeypatch: pytest.MonkeyPatch, wired_main: tuple[MagicMock, MagicMock]
) -> None:
    _, run_import = wired_main
    monkeypatch.setattr(sys, "argv", ["apm_import_export.py", "import", "config.yaml"])

    script.main()

    assert run_import.call_args == call(
        "config.yaml", "skip", False, False, 5, None, None, _ALL_IMPORT_TYPES, profile=None
    )


def test_main_import_single_type_and_flags(
    monkeypatch: pytest.MonkeyPatch, wired_main: tuple[MagicMock, MagicMock]
) -> None:
    _, run_import = wired_main
    monkeypatch.setattr(sys, "argv", [
        "apm_import_export.py", "import", "config.yaml",
        "--type", "file-server", "--on-conflict", "overwrite",
        "--dry-run", "--yes", "--concurrency", "2",
        "--fs-credentials", "fs.csv", "--storage-credentials", "rs.csv",
        "--profile", "lab",
    ])

    script.main()

    assert run_import.call_args == call(
        "config.yaml", "overwrite", True, True, 2, "fs.csv", "rs.csv", ("file-server",),
        profile="lab",
    )


def test_main_requires_subcommand(
    monkeypatch: pytest.MonkeyPatch,
    wired_main: tuple[MagicMock, MagicMock],
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(sys, "argv", ["apm_import_export.py"])

    with pytest.raises(SystemExit) as exc_info:
        script.main()

    assert exc_info.value.code == 2
