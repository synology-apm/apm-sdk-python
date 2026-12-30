"""Unit tests for the remote storages of examples/apm_import_export.py."""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from _apm_import_export.credentials import STORAGE_CREDENTIALS, Key, write_template
from _apm_import_export.kind import ExportContext
from _apm_import_export.remote_storages import RemoteStorages, serialize_remote_storage

from synology_apm.sdk import (
    AccessKeyStorageUpdateRequest,
    AmazonS3ChinaStorageAddRequest,
    AmazonS3StorageAddRequest,
    APMError,
    APVStorageAddRequest,
    AzureBlobChinaStorageAddRequest,
    AzureBlobStorageAddRequest,
    AzureBlobStorageUpdateRequest,
    C2ObjectStorageAddRequest,
    GenericS3StorageAddRequest,
    RemoteStorageAddResult,
    RemoteStorageConflictError,
    RemoteStorageInUseError,
    RemoteStorageType,
    RemoteStorageUnmanagedCatalogError,
    WasabiCloudStorageAddRequest,
)
from tests.unit.examples._fixtures import make_fake_apm, make_remote_storage
from tests.unit.examples._import_export_kinds import make_import_context, plan_import, run_import_of

_ENDPOINT = "https://s3.example.com:443"
_STORAGE_UUID = "123e4567-e89b-12d3-a456-426614174030"
_KEYS = {"access_key": "AK", "secret_key": "SK", "relink_encryption_key": "RK"}
_ENTRA = {"tenant_id": "tenant-1", "client_id": "client-1", "secret": "secret-1", "relink_encryption_key": "RK"}


@pytest.fixture
def apm() -> MagicMock:
    apm = make_fake_apm()
    apm.remote_storages.add = AsyncMock(
        return_value=RemoteStorageAddResult(storage=make_remote_storage(), encryption_key=None)
    )
    apm.remote_storages.update = AsyncMock()
    return apm


def _context(entry: dict[str, Any] | None = None, secrets: dict[str, str] | None = None, **options: Any) -> Any:
    """An import of one storage that has a row in the credential file."""
    raw = {
        "ref_key": "storage-1", "name_or_id": "tiering-remote", "storage_type": "s3_compatible",
        "endpoint": _ENDPOINT, "vault_name": "my-bucket", "encryption_enabled": False, "trust_self_signed": True,
        **(entry or {}),
    }
    key = (raw["storage_type"], raw["endpoint"], raw["vault_name"])
    options.setdefault("storage_secrets", {key: secrets or _KEYS})
    return make_import_context({"remote_storages": [raw]}, **options)


# ── Adding ────────────────────────────────────────────────────────────────────

_COMMON: dict[str, Any] = {"encryption_enabled": True, "relink_encryption_key": "RK"}
_BY_KEY: dict[str, Any] = {"access_key": "AK", "secret_key": "SK", **_COMMON}
_BY_ENTRA: dict[str, Any] = {
    "tenant_id": "tenant-1", "client_id": "client-1", "secret": "secret-1", "account_name": "acct-1", **_COMMON,
}


@pytest.mark.parametrize(
    ("storage_type", "expected"),
    [
        ("active_protect_vault", APVStorageAddRequest(endpoint=_ENDPOINT, trust_self_signed=True, **_BY_KEY)),
        (
            "s3_compatible",
            GenericS3StorageAddRequest(
                vault_name="my-bucket", endpoint=_ENDPOINT, trust_self_signed=True, **_BY_KEY,
            ),
        ),
        ("amazon_s3", AmazonS3StorageAddRequest(vault_name="my-bucket", **_BY_KEY)),
        ("amazon_s3_china", AmazonS3ChinaStorageAddRequest(vault_name="my-bucket", **_BY_KEY)),
        ("c2_object_storage", C2ObjectStorageAddRequest(vault_name="my-bucket", **_BY_KEY)),
        ("wasabi", WasabiCloudStorageAddRequest(vault_name="my-bucket", **_BY_KEY)),
        ("azure_blob", AzureBlobStorageAddRequest(vault_name="my-bucket", **_BY_ENTRA)),
        ("azure_blob_china", AzureBlobChinaStorageAddRequest(vault_name="my-bucket", **_BY_ENTRA)),
    ],
)
async def test_each_type_is_added_with_its_own_request(apm: MagicMock, storage_type: str, expected: Any) -> None:
    ctx = _context(
        {"storage_type": storage_type, "encryption_enabled": True, "account_name": "acct-1"},
        {**_KEYS, **_ENTRA}, apm=apm,
    )

    assert await run_import_of(RemoteStorages(), ctx) == [("create", "ok", "")]

    [request] = apm.remote_storages.add.await_args.args
    assert type(request) is type(expected)
    assert request == expected


async def test_relink_warning_is_reported(apm: MagicMock) -> None:
    apm.remote_storages.add.return_value = RemoteStorageAddResult(
        storage=make_remote_storage(), encryption_key=None, relink_warning="relink pending"
    )

    assert await run_import_of(RemoteStorages(), _context(apm=apm)) == [("create", "ok", "relink pending")]


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (
            RemoteStorageConflictError("vault registered", resource_type="RemoteStorage", resource_id="my-bucket"),
            "conflict: vault registered",
        ),
        (
            RemoteStorageInUseError("assigned to plans", resource_type="RemoteStorage", resource_id=_STORAGE_UUID),
            "in use: assigned to plans",
        ),
        (
            RemoteStorageUnmanagedCatalogError("unmanaged catalogs", vault_name="my-bucket", catalog_count=3),
            "unmanaged catalogs (3) in vault 'my-bucket'; "
            "re-add manually via the SDK and pass unmanaged_retirement_plan",
        ),
        (APMError("backend busy"), "backend busy"),
    ],
    ids=["conflict", "in-use", "unmanaged-catalog", "apm-error"],
)
async def test_refused_add_fails_the_entry(apm: MagicMock, error: APMError, message: str) -> None:
    apm.remote_storages.add = AsyncMock(side_effect=error)

    assert await run_import_of(RemoteStorages(), _context(apm=apm)) == [("create", "failed", message)]


# ── Overwriting and skipping ──────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("storage_type", "expected"),
    [
        (
            "s3_compatible",
            AccessKeyStorageUpdateRequest(
                access_key="AK", secret_key="SK", endpoint=_ENDPOINT, trust_self_signed=True,
            ),
        ),
        (
            "azure_blob",
            AzureBlobStorageUpdateRequest(tenant_id="tenant-1", client_id="client-1", secret="secret-1"),
        ),
    ],
)
async def test_existing_storage_is_updated(apm: MagicMock, storage_type: str, expected: Any) -> None:
    existing = make_remote_storage(name="Tiering-Remote")
    ctx = _context(
        {"storage_type": storage_type}, {**_KEYS, **_ENTRA}, apm=apm, on_conflict="overwrite", storages=[existing],
    )

    assert await run_import_of(RemoteStorages(), ctx) == [("overwrite", "ok", "")]
    apm.remote_storages.update.assert_awaited_once_with(existing, expected)


async def test_existing_storage_is_matched_by_uuid_and_skipped(apm: MagicMock) -> None:
    ctx = _context(
        {"name_or_id": _STORAGE_UUID}, apm=apm, storages=[make_remote_storage(storage_id=_STORAGE_UUID, name="Other")],
    )

    assert await run_import_of(RemoteStorages(), ctx) == [("skip", "skipped", "")]
    assert ctx.handled_storage_refs == {"storage-1"}
    apm.remote_storages.update.assert_not_awaited()


async def test_existing_storage_of_another_type_fails_the_entry(apm: MagicMock) -> None:
    """The SDK refuses a request for another type of storage than the one that has the name."""
    apm.remote_storages.update = AsyncMock(side_effect=ValueError("Cannot update s3_compatible storage"))
    ctx = _context(
        {"storage_type": "azure_blob"}, _ENTRA, apm=apm, on_conflict="overwrite",
        storages=[make_remote_storage(name="tiering-remote")],
    )

    assert await run_import_of(RemoteStorages(), ctx) == [
        ("overwrite", "failed", "Cannot update s3_compatible storage")
    ]


# ── What is not imported ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("entry", "options", "warning"),
    [
        ({}, {"storage_secrets": {}}, "has no matching row in storage-credentials file — skipping"),
        ({"storage_type": "unknown"}, {}, "has type 'unknown' — not supported for import, skipping"),
        ({}, {"storage_secrets": None}, ""),
    ],
    ids=["no-row", "type-not-supported", "no-file"],
)
async def test_storage_that_cannot_be_imported_is_left_out(
    apm: MagicMock, capsys: pytest.CaptureFixture[str],
    entry: dict[str, Any], options: dict[str, Any], warning: str,
) -> None:
    kind = RemoteStorages()
    ctx = _context(entry, apm=apm, **options)

    assert await plan_import(kind, ctx) == []
    assert not kind.has_entries
    assert ctx.pending_storage_refs == set()
    err = capsys.readouterr().err
    assert warning in err if warning else err == ""


async def test_unrecognized_type_is_an_error(apm: MagicMock) -> None:
    ctx = _context({"storage_type": "tape"}, apm=apm)

    assert await run_import_of(RemoteStorages(), ctx) == [("error", "failed", "unrecognized storage_type 'tape'")]
    assert (ctx.pending_storage_refs, ctx.handled_storage_refs) == (set(), set())


async def test_refused_request_is_an_error(apm: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(entry: Any) -> Any:
        raise ValueError("vault_name must not be empty")

    monkeypatch.setattr("_apm_import_export.remote_storages.build_add_request", refuse)

    assert await run_import_of(RemoteStorages(), _context(apm=apm)) == [
        ("error", "failed", "vault_name must not be empty")
    ]


# ── Exporting ─────────────────────────────────────────────────────────────────


async def test_exported_storage_imports_with_its_credential_row(apm: MagicMock, tmp_path: Path) -> None:
    """The entry and the credential row that the export writes for a storage belong together."""
    exported = [
        make_remote_storage(name="tiering-remote", storage_type=RemoteStorageType.S3_COMPATIBLE),
        make_remote_storage(name="aws-remote", storage_type=RemoteStorageType.AMAZON_S3, vault_name="aws-bucket"),
    ]
    source = make_fake_apm()
    source.remote_storages.list = AsyncMock(return_value=(exported, 2))
    kind = RemoteStorages()
    export_ctx = ExportContext(source, MagicMock())
    await kind.fetch(export_ctx)
    [section] = await kind.export(export_ctx)
    template = tmp_path / "storage.csv"
    write_template(STORAGE_CREDENTIALS, str(template), sorted(kind.credential_keys()))
    with open(template, newline="", encoding="utf-8") as fh:
        rows: dict[Key, dict[str, str]] = {
            (r["storage_type"], r["endpoint"], r["vault_name"]): _KEYS for r in csv.DictReader(fh)
        }

    ctx = make_import_context({"remote_storages": section.entries}, apm=apm, storage_secrets=rows)

    assert await run_import_of(RemoteStorages(), ctx) == [("create", "ok", ""), ("create", "ok", "")]
    assert [call.args[0].vault_name for call in apm.remote_storages.add.await_args_list] == ["my-bucket", "aws-bucket"]


def test_unknown_type_is_exported_as_not_importable() -> None:
    entry = serialize_remote_storage(make_remote_storage(storage_type=RemoteStorageType.UNKNOWN), "storage-1")

    assert entry["storage_type"] == "unknown"
    assert entry["_comment"].endswith("| import: not supported for this type")
