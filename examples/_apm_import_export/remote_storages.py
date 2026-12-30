"""Remote storages: what plans refer to as a destination, with the settings to add them again."""
from __future__ import annotations

import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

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
    RemoteStorage,
    RemoteStorageAddResult,
    RemoteStorageConflictError,
    RemoteStorageInUseError,
    RemoteStorageType,
    RemoteStorageUnmanagedCatalogError,
    WasabiCloudStorageAddRequest,
)

from .credentials import STORAGE_CREDENTIALS, Key, rewrite_credentials
from .document import Section, write_commented_entries
from .kind import Entry, ExportContext, ImportContext, ItemKind, WithCredentials
from .matching import dedupe_by_key, is_uuid

_DESCRIPTION = (
    "Remote storage reference table — one entry per remote storage target.",
    "  ref_key        — stable in-YAML alias; referenced by destination_ref in tiering plans",
    "                   and backup copy configurations. Assign any unique name; rename freely.",
    "  name_or_id     — storage display name or UUID.",
    "                   If a UUID is given, only an exact UUID match is used; UUID not found is an error.",
    "                   If a display name is given, a case-insensitive name match is used.",
    "  endpoint       — connection address. Present for active_protect_vault (host:port)",
    "                   and s3_compatible (https://... URL with port).",
    "                   Not included for endpoint-free types (amazon_s3, amazon_s3_china,",
    "                   c2_object_storage, wasabi, azure_blob, azure_blob_china) — see endpoint",
    "                   in per-entry comment.",
    "  storage_type   — storage type value (active_protect_vault, s3_compatible, etc.).",
    "  encryption_enabled — true if client-side encryption is enabled.",
    "  vault_name     — bucket name (S3), vault name (APV), or container name (Azure Blob Storage);",
    "                   exported as-is, informational — the server provides the authoritative value",
    "                   at import time.",
    "  account_name   — Azure storage account name. Only present for azure_blob/azure_blob_china.",
    "  trust_self_signed  — true to auto-fetch and trust the endpoint's self-signed certificate.",
    "                       Present for active_protect_vault and s3_compatible only.",
    "                       Endpoint-free types (amazon_s3, etc.) use CA-signed public endpoints.",
    "",
    "Informational comment per entry (name_or_id UUID, endpoint, type) is not read on import.",
    "",
    "Import: active_protect_vault, s3_compatible, amazon_s3, amazon_s3_china, c2_object_storage,",
    "  wasabi, azure_blob, and azure_blob_china types are supported (all imported natively).",
    "  amazon_s3 / amazon_s3_china / c2_object_storage / wasabi: imported via native endpoint-free path",
    "  (no endpoint or trust_self_signed needed); endpoint in this file is informational only (in comment).",
    "  azure_blob / azure_blob_china: also endpoint-free; registered using a Microsoft Entra",
    "  application's tenant_id/client_id/secret, supplied via --storage-credentials (see below).",
    "  Supply credentials via --storage-credentials (CSV columns: storage_type, endpoint, vault_name,",
    "  access_key, secret_key, relink_encryption_key, tenant_id, client_id, secret). access_key/secret_key",
    "  are used for every type except azure_blob/azure_blob_china, which use tenant_id/client_id/secret",
    "  instead (the Microsoft Entra application's tenant ID, application/client ID, and client secret).",
    "  Credential lookup key is (storage_type, endpoint, vault_name) — portable across APM instances.",
    "  storage_type disambiguates entries with the same vault name across different services",
    "  (e.g. amazon_s3 vs wasabi with the same bucket name).",
    "  For amazon_s3 / amazon_s3_china / c2_object_storage / wasabi / azure_blob / azure_blob_china,",
    "  endpoint column must be '' (empty) in the CSV — matches the absent endpoint field in the YAML.",
    "  relink_encryption_key: blank for first-time registration. After a successful create of an",
    "  encrypted vault, the import tool renames the CSV to <file>.<timestamp>.bak, then overwrites",
    "  relink_encryption_key with the newly issued key so the CSV is ready for the next re-add.",
    "  If unmanaged backup catalogs are found in the vault during import, the entry is reported",
    "  as an error — re-add manually via the SDK passing unmanaged_retirement_plan.",
)

# The types that can be imported, with the request that adds each.
_ADD_REQUESTS: dict[RemoteStorageType, Callable[..., Any]] = {
    RemoteStorageType.ACTIVE_PROTECT_VAULT: APVStorageAddRequest,
    RemoteStorageType.S3_COMPATIBLE: GenericS3StorageAddRequest,
    RemoteStorageType.AMAZON_S3: AmazonS3StorageAddRequest,
    RemoteStorageType.AMAZON_S3_CHINA: AmazonS3ChinaStorageAddRequest,
    RemoteStorageType.C2_OBJECT_STORAGE: C2ObjectStorageAddRequest,
    RemoteStorageType.WASABI: WasabiCloudStorageAddRequest,
    RemoteStorageType.AZURE_BLOB: AzureBlobStorageAddRequest,
    RemoteStorageType.AZURE_BLOB_CHINA: AzureBlobChinaStorageAddRequest,
}
# Types that use a caller-supplied endpoint; the others connect to fixed service endpoints and do
# not accept an endpoint field.
_ENDPOINT_REQUIRED_TYPES = {RemoteStorageType.ACTIVE_PROTECT_VAULT, RemoteStorageType.S3_COMPATIBLE}
# Azure types have no access_key/secret_key — they authenticate via a Microsoft Entra application
# (tenant_id/client_id/secret) instead; account_name is non-secret and travels in the YAML entry,
# while tenant_id/client_id/secret travel in the storage-credentials CSV like other types'
# access_key/secret_key.
_AZURE_TYPES = {RemoteStorageType.AZURE_BLOB, RemoteStorageType.AZURE_BLOB_CHINA}


def serialize_remote_storage(rs: RemoteStorage, ref_key: str) -> dict[str, Any]:
    original_type = rs.storage_type
    comment_base = (
        f"name_or_id: {rs.storage_id} | name: {rs.name} | "
        f"endpoint: {rs.endpoint} | type: {original_type.value}"
    )
    if original_type not in _ADD_REQUESTS:
        # Unknown — export for ref resolution only; import not supported.
        return {
            "ref_key": ref_key,
            "name_or_id": rs.name,
            "endpoint": rs.endpoint,
            "storage_type": original_type.value,
            "encryption_enabled": rs.encryption_enabled,
            "vault_name": rs.vault_name,
            "trust_self_signed": False,
            "_comment": comment_base + " | import: not supported for this type",
        }
    if original_type in _AZURE_TYPES:
        # Azure Blob Storage / Azure Blob Storage China — endpoint-free, plus the non-secret
        # storage account name (tenant_id/client_id/secret travel in the storage-credentials CSV).
        return {
            "ref_key": ref_key,
            "name_or_id": rs.name,
            "storage_type": original_type.value,
            "encryption_enabled": rs.encryption_enabled,
            "vault_name": rs.vault_name,
            "account_name": rs.account_name,
            "_comment": comment_base + " | import: Microsoft Entra application credentials required "
                                        "(see --storage-credentials)",
        }
    if original_type not in _ENDPOINT_REQUIRED_TYPES:
        # Endpoint-free importable types (Amazon S3, Amazon S3 China, C2, Wasabi).
        return {
            "ref_key": ref_key,
            "name_or_id": rs.name,
            "storage_type": original_type.value,
            "encryption_enabled": rs.encryption_enabled,
            "vault_name": rs.vault_name,
            "_comment": comment_base + " | import: native endpoint-free path (no endpoint or trust_self_signed needed)",
        }
    # Endpoint-required importable types (ActiveProtect Vault, S3 Compatible).
    return {
        "ref_key": ref_key,
        "name_or_id": rs.name,
        "endpoint": rs.endpoint,
        "storage_type": original_type.value,
        "encryption_enabled": rs.encryption_enabled,
        "vault_name": rs.vault_name,
        "trust_self_signed": True,
        "_comment": comment_base,
    }


@dataclass
class RemoteStorageEntry(Entry):
    name_or_id: str
    ref_key: str
    storage_type: str  # as the document has it
    endpoint: str
    vault_name: str
    secrets: dict[str, str]  # its row of the credential file
    existing: RemoteStorage | None = None
    request: Any = None  # what add() or update() takes

    @property
    def credential_key(self) -> Key:
        return (self.storage_type, self.endpoint, self.vault_name)


def build_add_request(entry: RemoteStorageEntry) -> Any:
    storage_type = RemoteStorageType(entry.storage_type)
    secrets = entry.secrets
    fields: dict[str, Any] = {
        "encryption_enabled": bool(entry.raw.get("encryption_enabled", False)),
        "relink_encryption_key": secrets["relink_encryption_key"],
    }
    if storage_type is not RemoteStorageType.ACTIVE_PROTECT_VAULT:
        fields["vault_name"] = entry.vault_name
    if storage_type in _AZURE_TYPES:
        fields["account_name"] = str(entry.raw.get("account_name", ""))
        fields.update({name: secrets[name] for name in ("tenant_id", "client_id", "secret")})
    else:
        fields.update({name: secrets[name] for name in ("access_key", "secret_key")})
    if storage_type in _ENDPOINT_REQUIRED_TYPES:
        fields["endpoint"] = entry.endpoint
        fields["trust_self_signed"] = bool(entry.raw.get("trust_self_signed", False))
    return _ADD_REQUESTS[storage_type](**fields)


def build_update_request(entry: RemoteStorageEntry) -> AccessKeyStorageUpdateRequest | AzureBlobStorageUpdateRequest:
    secrets = entry.secrets
    if RemoteStorageType(entry.storage_type) in _AZURE_TYPES:
        return AzureBlobStorageUpdateRequest(
            tenant_id=secrets["tenant_id"], client_id=secrets["client_id"], secret=secrets["secret"],
        )
    return AccessKeyStorageUpdateRequest(
        access_key=secrets["access_key"],
        secret_key=secrets["secret_key"],
        endpoint=entry.endpoint,
        trust_self_signed=bool(entry.raw.get("trust_self_signed", False)),
    )


class RemoteStorages(ItemKind[RemoteStorageEntry], WithCredentials):
    """Only storages with a row in the credential file are imported."""

    option = "remote-storage"
    needs_target = False
    credential_file = STORAGE_CREDENTIALS
    error_noun = "remote storage"

    def __init__(self) -> None:
        super().__init__()
        self._storages: list[RemoteStorage] = []
        self._added: dict[str, RemoteStorageAddResult] = {}  # by key()

    async def fetch(self, ctx: ExportContext) -> None:
        self._storages, _ = await ctx.apm.remote_storages.list()
        print(f"  Remote storages: {len(self._storages)} found.", file=sys.stderr)

    async def export(self, ctx: ExportContext) -> list[Section]:
        ref_keys = [f"storage-{i}" for i in range(1, len(self._storages) + 1)]
        ctx.storage_refs = {storage.name: ref for storage, ref in zip(self._storages, ref_keys, strict=True)}
        return [Section(
            name="remote_storages",
            description=_DESCRIPTION,
            entries=[serialize_remote_storage(s, ref) for s, ref in zip(self._storages, ref_keys, strict=True)],
            counted_as="remote storage(s)",
            write=write_commented_entries,
        )]

    def credential_keys(self) -> Iterable[Key]:
        return {
            (
                storage.storage_type.value,
                storage.endpoint if storage.storage_type in _ENDPOINT_REQUIRED_TYPES else "",
                storage.vault_name,
            )
            for storage in self._storages
            if storage.storage_type in _ADD_REQUESTS and storage.vault_name
        }

    def key(self, entry: RemoteStorageEntry) -> str:
        return ":".join(entry.credential_key)

    def name_of(self, entry: RemoteStorageEntry) -> str:
        return entry.name_or_id

    def type_of(self, entry: RemoteStorageEntry) -> str:
        return "remote_storage"

    def shown_as(self, entry: RemoteStorageEntry) -> str:
        return f"RS {entry.name_or_id!r}"

    def error_line(self, entry: RemoteStorageEntry) -> str:
        return f"  [remote_storage] {entry.name_or_id!r} (vault={entry.vault_name!r}): {entry.parse_error}"

    def read(self, ctx: ImportContext) -> None:
        credentials = ctx.credentials.get(STORAGE_CREDENTIALS)
        if credentials is None:
            return
        for raw in ctx.section("remote_storages"):
            entry = RemoteStorageEntry(
                raw=raw,
                parse_error=None,
                name_or_id=str(raw.get("name_or_id", "")),
                ref_key=str(raw.get("ref_key", "")),
                storage_type=str(raw.get("storage_type", "")),
                endpoint=str(raw.get("endpoint", "")),
                vault_name=str(raw.get("vault_name", "")),
                secrets={},
            )
            secrets = credentials.rows.get(entry.credential_key)
            if secrets is None:
                print(
                    f"  Warning: remote storage {entry.name_or_id!r} "
                    f"(type={entry.storage_type!r}, endpoint={entry.endpoint!r}, vault={entry.vault_name!r})"
                    " has no matching row in storage-credentials file — skipping.",
                    file=sys.stderr,
                )
                continue
            entry.secrets = secrets
            try:
                storage_type = RemoteStorageType(entry.storage_type)
            except ValueError:
                entry.parse_error = f"unrecognized storage_type {entry.storage_type!r}"
            else:
                if storage_type not in _ADD_REQUESTS:
                    print(
                        f"  Warning: remote storage {entry.name_or_id!r} has type {entry.storage_type!r} "
                        "— not supported for import, skipping.",
                        file=sys.stderr,
                    )
                    continue
                ctx.pending_storage_refs.add(entry.ref_key)
            self.entries.append(entry)

    async def plan(self, ctx: ImportContext) -> None:
        self.entries = dedupe_by_key(
            self.entries,
            self.key,
            lambda e: (
                f"\nWARNING: duplicate remote_storage entry {e.name_or_id!r} "
                f"(endpoint={e.endpoint!r}, vault={e.vault_name!r}) — extra copy skipped."
            ),
        )
        for entry in self.entries:
            action = self.actions[self.key(entry)] = self._plan_one(ctx, entry)
            if action != "error":
                ctx.handled_storage_refs.add(entry.ref_key)

    def _plan_one(self, ctx: ImportContext, entry: RemoteStorageEntry) -> str:
        if entry.parse_error:
            return "error"
        name_or_id = entry.name_or_id
        if is_uuid(name_or_id):
            matches = (s for s in ctx.index.storages if s.storage_id == name_or_id)
        else:
            matches = (s for s in ctx.index.storages if s.name.lower() == name_or_id.lower())
        entry.existing = next(matches, None)
        action = "create" if entry.existing is None else ctx.existing_action
        try:
            if action == "create":
                entry.request = build_add_request(entry)
            elif action == "overwrite":
                entry.request = build_update_request(entry)
        except ValueError as e:
            entry.parse_error = str(e)
            return "error"
        return action

    async def perform(self, ctx: ImportContext, entry: RemoteStorageEntry, action: str) -> str:
        if entry.existing is not None:
            await ctx.apm.remote_storages.update(entry.existing, entry.request)
            return ""
        added = await ctx.apm.remote_storages.add(entry.request)
        self._added[self.key(entry)] = added
        return added.relink_warning or ""

    def explain(self, error: APMError) -> str:
        if isinstance(error, RemoteStorageConflictError):
            return f"conflict: {error}"
        if isinstance(error, RemoteStorageInUseError):
            return f"in use: {error}"
        if isinstance(error, RemoteStorageUnmanagedCatalogError):
            return (
                f"unmanaged catalogs ({error.catalog_count}) in vault {error.vault_name!r}; "
                "re-add manually via the SDK and pass unmanaged_retirement_plan"
            )
        return str(error)

    async def finish(self, ctx: ImportContext) -> None:
        await super().finish(ctx)
        self._save_encryption_keys(ctx)
        await self._resolve_created(ctx)

    def _save_encryption_keys(self, ctx: ImportContext) -> None:
        """Write the keys issued for new encrypted vaults into the credential file."""
        issued = [
            (entry, added.encryption_key)
            for entry in self.entries
            if (added := self._added.get(self.key(entry))) is not None and added.encryption_key is not None
        ]
        if not issued:
            return
        credentials = ctx.credentials[STORAGE_CREDENTIALS]
        for entry, encryption_key in issued:
            credentials.rows[entry.credential_key]["relink_encryption_key"] = encryption_key
            print(f"  Encryption key for vault {entry.vault_name!r} saved to credentials file.", file=sys.stderr)
        backup_suffix = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        rewrite_credentials(STORAGE_CREDENTIALS, credentials, backup_suffix)
        print(f"  Credentials file updated (old copy: {credentials.path}.{backup_suffix}.bak).", file=sys.stderr)

    async def _resolve_created(self, ctx: ImportContext) -> None:
        """Let the plans refer to the storages that were to be created."""
        to_create = [entry for entry in self.entries if self.actions[self.key(entry)] == "create"]
        for entry in to_create:
            added = self._added.get(self.key(entry))
            if added is not None:
                ctx.storages_by_ref.setdefault(entry.ref_key, added.storage)

        # One that was not added may exist all the same, such as when another client added it first.
        unresolved = [entry for entry in to_create if entry.ref_key not in ctx.storages_by_ref]
        if not unresolved:
            return
        storages, _ = await ctx.apm.remote_storages.list()
        by_name = {storage.name.lower(): storage for storage in storages}
        by_id = {storage.storage_id: storage for storage in storages}
        for entry in unresolved:
            storage = (
                by_id.get(entry.name_or_id)
                or by_name.get(entry.vault_name.lower())
                or by_name.get(entry.name_or_id.lower())
            )
            if storage is not None:
                ctx.storages_by_ref[entry.ref_key] = storage
