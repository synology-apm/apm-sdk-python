"""File Server workloads."""
from __future__ import annotations

import sys
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from _common import paginate

from synology_apm.sdk import (
    APMError,
    DuplicateWorkloadError,
    FileServerAddRequest,
    FileServerPathSelector,
    FileServerType,
    FileServerUpdateRequest,
    MachineWorkload,
    MachineWorkloadType,
)

from .credentials import FILE_SERVER_CREDENTIALS, Key
from .document import Section, write_plain_entries
from .kind import Entry, ExportContext, ImportContext, ItemKind, WithCredentials
from .matching import dedupe_by_key

_DESCRIPTION = (
    "File Server workloads (SMB/NFS shares backed up as file-server type workloads).",
    "  host_ip                    — IP address or hostname of the file server.",
    "  host_port                  — port number (default 445 for SMB).",
    '  server_type                — share protocol, e.g. "smb".',
    "  backup_server_ref          — ref_key of the backup server (backup_servers above);",
    "                               or the raw namespace string if no backup server is assigned.",
    "  plan_ref                   — ref_key of the protection plan (protection_plans above).",
    "  enable_vss                 — true to use VSS snapshots for application-consistent backups.",
    "  connection_timeout_seconds — connection timeout in seconds.",
    "  trigger_backup             — true to start an immediate backup after import (always false on export).",
    "  selectors                  — list of path selectors: {path, excluded_paths}.",
    "",
    "Passwords are not stored in this file. Supply them at import time via --fs-credentials:",
    "  apm_import_export.py import config.yaml --fs-credentials fs_creds.csv",
    "The credential file is a CSV with columns: endpoint, login_user, password.",
    "  endpoint = host_ip; login_user must match the login_user field in this YAML.",
    "  Lookup key is (endpoint, login_user) — supports multiple accounts at the same host IP.",
    "Required when creating new workloads; omit to keep the existing stored credentials on update.",
)


def serialize_file_server(
    wl: MachineWorkload,
    bs_ref_keys: dict[str, str],
    plan_ref_by_id: dict[str, str],
) -> dict[str, Any]:
    if wl.is_retired:
        return {}
    cfg = wl.fs_config
    if cfg is None:
        return {}
    if wl.backup_server is not None:
        bs_ref = bs_ref_keys.get(wl.backup_server.name, wl.backup_server.name)
    else:
        bs_ref = wl.namespace
    return {
        "host_ip": cfg.host_ip,
        "host_port": cfg.host_port,
        "login_user": cfg.login_user,
        "server_type": cfg.server_type.value,
        "backup_server_ref": bs_ref,
        "plan_ref": plan_ref_by_id.get(wl.plan.plan_id, wl.plan.plan_id),
        "enable_vss": cfg.enable_vss,
        "connection_timeout_seconds": cfg.connection_timeout_seconds,
        "trigger_backup": False,
        "selectors": [
            {"path": s.path, "excluded_paths": list(s.excluded_paths)}
            for s in cfg.selectors
        ],
    }


def parse_selectors(raw_list: list[dict[str, Any]]) -> tuple[FileServerPathSelector, ...]:
    if not raw_list:
        return (FileServerPathSelector(path=""),)
    return tuple(
        FileServerPathSelector(
            path=str(e.get("path", "")),
            excluded_paths=tuple(str(p) for p in (e.get("excluded_paths") or [])),
        )
        for e in raw_list
    )


def build_add_request(
    raw: dict[str, Any], plan_id: str, namespace: str, password: str, login_user: str = ""
) -> FileServerAddRequest:
    return FileServerAddRequest(
        namespace=namespace,
        host_ip=str(raw["host_ip"]),
        server_type=FileServerType(str(raw.get("server_type", "smb"))),
        plan_id=plan_id,
        login_user=login_user,
        login_password=password,
        host_port=int(raw.get("host_port", 445)),
        enable_vss=bool(raw.get("enable_vss", False)),
        trigger_backup=bool(raw.get("trigger_backup", False)),
        connection_timeout_seconds=int(raw.get("connection_timeout_seconds", 180)),
        selectors=parse_selectors(raw.get("selectors") or []),
    )


def build_update_request(
    raw: dict[str, Any], password: str | None, login_user: str = ""
) -> FileServerUpdateRequest:
    return FileServerUpdateRequest(
        host_ip=str(raw["host_ip"]),
        login_user=login_user,
        login_password=password,
        host_port=int(raw.get("host_port", 445)),
        enable_vss=bool(raw.get("enable_vss", False)),
        connection_timeout_seconds=int(raw.get("connection_timeout_seconds", 180)),
        selectors=parse_selectors(raw.get("selectors") or []),
    )


@dataclass
class FileServerEntry(Entry):
    host_ip: str
    backup_server_ref: str  # ref_key, for messages
    namespace: str          # of the backup server that backup_server_ref names
    plan_name: str
    request: Any = None  # what add_file_server() or update_file_server() takes


def _resource_key(host_ip: str, namespace: str, plan_name: str) -> str:
    return f"{host_ip}:{namespace}:{plan_name}"


class FileServers(ItemKind[FileServerEntry], WithCredentials):
    option = "file-server"
    uses_backup_servers = True
    credential_file = FILE_SERVER_CREDENTIALS
    error_noun = "file server"

    def __init__(self) -> None:
        super().__init__()
        self._workloads: list[MachineWorkload] = []
        self._existing: dict[str, MachineWorkload] = {}

    async def fetch(self, ctx: ExportContext) -> None:
        self._workloads, _ = await paginate(lambda limit, offset: ctx.apm.machine.workloads.list(
            workload_types=[MachineWorkloadType.FS], limit=limit, offset=offset
        ))
        print(f"  File Server workloads: {len(self._workloads)} found.", file=sys.stderr)

    async def export(self, ctx: ExportContext) -> list[Section]:
        entries = [
            d for wl in self._workloads if (d := serialize_file_server(wl, ctx.server_refs, ctx.plan_refs))
        ]
        print(f"  {len(entries)} File Server workload(s) found.", file=sys.stderr)
        return [Section(
            name="file_servers",
            description=_DESCRIPTION,
            entries=entries,
            counted_as="File Server workload(s)",
            write=write_plain_entries,
        )]

    def credential_keys(self) -> Iterable[Key]:
        return {
            (wl.fs_config.host_ip, wl.fs_config.login_user)
            for wl in self._workloads
            if wl.fs_config is not None and not wl.is_retired
        }

    def key(self, entry: FileServerEntry) -> str:
        return _resource_key(entry.host_ip, entry.namespace, entry.plan_name)

    def name_of(self, entry: FileServerEntry) -> str:
        return entry.host_ip

    def type_of(self, entry: FileServerEntry) -> str:
        return "file_server"

    def shown_as(self, entry: FileServerEntry) -> str:
        return f"FS {entry.host_ip!r}"

    def error_line(self, entry: FileServerEntry) -> str:
        return f"  [file_server] {entry.host_ip!r} ({entry.backup_server_ref}): {entry.parse_error}"

    def read(self, ctx: ImportContext) -> None:
        self.entries = [self._read_entry(ctx, raw) for raw in ctx.section("file_servers")]

    def _read_entry(self, ctx: ImportContext, raw: dict[str, Any]) -> FileServerEntry:
        host_ip = str(raw.get("host_ip", ""))
        server_ref = str(raw.get("backup_server_ref") or "")
        plan_ref = str(raw.get("plan_ref", ""))
        plan_name = ctx.plan_names_by_ref.get(plan_ref, "")
        server = ctx.servers_by_ref.get(server_ref)
        parse_error: str | None = None
        if not host_ip:
            parse_error = "host_ip is required"
        elif not server_ref:
            parse_error = "backup_server_ref is required"
        elif not plan_ref:
            parse_error = "plan_ref is required"
        elif not plan_name:
            parse_error = f"plan_ref {plan_ref!r} not found in protection_plans section"
        elif plan_name not in ctx.plan_ids["machine"]:
            parse_error = f"plan {plan_name!r} (plan_ref={plan_ref!r}) not found on this server"
        elif server is None:
            parse_error = (
                f"backup_server_ref {server_ref!r} not found "
                f"(check reference resolution errors above)"
            )
        return FileServerEntry(
            raw=raw,
            parse_error=parse_error,
            host_ip=host_ip,
            backup_server_ref=server_ref,
            namespace=server.namespace if server is not None and parse_error is None else "",
            plan_name=plan_name,
        )

    def drop_duplicates(self) -> None:
        # The refs of the document identify an entry here, not what they resolve to: entries that
        # do not resolve all have an empty namespace, and would pass for copies of one another.
        self.entries = dedupe_by_key(
            self.entries,
            lambda e: (e.host_ip, e.backup_server_ref, e.plan_name),
            lambda e: (
                f"\nWARNING: duplicate file_server entry {e.host_ip!r} "
                f"({e.backup_server_ref}, plan_ref → {e.plan_name!r}) — extra copy skipped."
            ),
        )

    async def plan(self, ctx: ImportContext) -> None:
        self._existing = {
            _resource_key(wl.fs_config.host_ip, wl.namespace, wl.plan.name): wl
            for wl in ctx.index.file_servers
            if wl.fs_config and not wl.is_retired
        }
        for entry in self.entries:
            key = self.key(entry)
            if entry.parse_error:
                self.actions[key] = "error"
            else:
                self.actions[key] = ctx.existing_action if key in self._existing else "create"

    def build_requests(self, ctx: ImportContext) -> None:
        """Add the passwords. Without one a workload cannot be created, but it can be overwritten."""
        credentials = ctx.credentials.get(FILE_SERVER_CREDENTIALS)
        for entry in self.entries:
            action = self.actions[self.key(entry)]
            if action in ("skip", "error"):
                continue
            login_user = str(entry.raw.get("login_user", ""))
            row = credentials.rows.get((entry.host_ip, login_user)) if credentials is not None else None
            password = row["password"] if row is not None else None
            who = f"endpoint={entry.host_ip!r}, login_user={login_user!r}"
            try:
                if action == "create":
                    if not password:
                        if credentials is None:
                            raise ValueError(
                                "no fs-credentials file provided — use --fs-credentials to supply a password"
                            )
                        if password is None:
                            raise ValueError(f"credential not found for {who} in fs-credentials file")
                        raise ValueError(f"password is empty for {who} in fs-credentials file")
                    plan_id = ctx.plan_ids["machine"][entry.plan_name]
                    entry.request = build_add_request(entry.raw, plan_id, entry.namespace, password, login_user)
                else:
                    if not password and credentials is not None:
                        print(
                            f"  WARNING: no credential found for {who} "
                            "in fs-credentials file — keeping existing stored password.",
                            file=sys.stderr,
                        )
                    entry.request = build_update_request(entry.raw, password or None, login_user)
            except (KeyError, ValueError) as e:
                entry.parse_error = str(e)
                self.actions[self.key(entry)] = "error"

    async def perform(self, ctx: ImportContext, entry: FileServerEntry, action: str) -> str:
        workloads = ctx.apm.machine.workloads
        if action == "create":
            await workloads.add_file_server(entry.request)
        else:
            await workloads.update_file_server(self._existing[self.key(entry)], entry.request)
        return ""

    def explain(self, error: APMError) -> str:
        return f"duplicate: {error.message}" if isinstance(error, DuplicateWorkloadError) else str(error)
