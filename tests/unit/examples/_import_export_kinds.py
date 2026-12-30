"""Drives one resource kind of examples/apm_import_export.py without the rest of the script."""
from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import Any
from unittest.mock import MagicMock

from _apm_import_export.credentials import (
    FILE_SERVER_CREDENTIALS,
    STORAGE_CREDENTIALS,
    CredentialFile,
    Credentials,
    Key,
)
from _apm_import_export.kind import ImportContext, ImportKind, TargetIndex
from _apm_import_export.protection_plans import plan_names_by_ref

from synology_apm.sdk import BackupServer, MachineWorkload, ProtectionPlan, RemoteStorage
from tests.unit.examples._fixtures import make_fake_apm


def make_import_context(
    data: dict[str, Any],
    *,
    apm: MagicMock | None = None,
    on_conflict: str = "skip",
    servers_by_ref: dict[str, BackupServer] | None = None,
    storages_by_ref: dict[str, RemoteStorage] | None = None,
    storages: Sequence[RemoteStorage] = (),
    plans: Sequence[ProtectionPlan] = (),
    file_servers: Sequence[MachineWorkload] = (),
    fs_passwords: dict[Key, str] | None = None,
    storage_secrets: dict[Key, dict[str, str]] | None = None,
    pending_storage_refs: Collection[str] = (),
) -> ImportContext:
    """The state of an import of *data* that is connected to a target with the given resources."""
    credentials: dict[CredentialFile, Credentials] = {}
    if fs_passwords is not None:
        rows = {key: {"password": password} for key, password in fs_passwords.items()}
        credentials[FILE_SERVER_CREDENTIALS] = Credentials("fs.csv", rows)
    if storage_secrets is not None:
        blank = dict.fromkeys((*STORAGE_CREDENTIALS.secret_columns, *STORAGE_CREDENTIALS.optional_columns), "")
        rows = {key: {**blank, **secrets} for key, secrets in storage_secrets.items()}
        credentials[STORAGE_CREDENTIALS] = Credentials("storage.csv", rows)

    ctx = ImportContext(data, on_conflict, 5, credentials)
    ctx.pending_storage_refs.update(pending_storage_refs)
    ctx.apm = apm if apm is not None else make_fake_apm()
    ctx.index = TargetIndex([], list(storages), list(plans), list(file_servers))
    ctx.servers_by_ref = servers_by_ref or {}
    ctx.storages_by_ref = storages_by_ref or {}
    ctx.storage_ref_errors = []
    ctx.plan_names_by_ref = plan_names_by_ref(ctx.section("protection_plans"), list(plans))
    ctx.plan_ids = {
        plan_type: {plan.name: plan.plan_id for plan in plans if plan.category.value == plan_type}
        for plan_type in ("machine", "m365", "gws")
    }
    return ctx


async def plan_import(kind: ImportKind, ctx: ImportContext) -> list[str]:
    """Take the kind through an import up to its plan; returns the action of each entry."""
    kind.read_references(ctx)
    kind.read(ctx)
    kind.drop_duplicates()
    await kind.plan(ctx)
    return [action for _, _, action in kind.planned_rows()]


async def run_import_of(kind: ImportKind, ctx: ImportContext) -> list[tuple[str, str, str]]:
    """Take the kind through a whole import; returns (action, result, message) of each entry."""
    await plan_import(kind, ctx)
    await kind.apply(ctx)
    return [(r.action, r.result, r.message) for r in kind.results]
