"""Backup servers: a table that the rest of the document refers to. They are never imported."""
from __future__ import annotations

import sys

from _common import collect_backup_servers

from synology_apm.sdk import BackupServer

from .document import Section, write_ref_table_open
from .kind import ExportContext, Kind

_DESCRIPTION = (
    "Backup server reference table — one entry per backup server.",
    "  ref_key    — stable in-YAML alias; referenced by backup_server_ref and destination_ref",
    "               throughout this file. Assign any unique name; rename freely.",
    "  name_or_id — server display name or UUID.",
    "               If a UUID is given, only an exact UUID match is used; UUID not found is an error.",
    "               If a display name is given, a case-insensitive name match is used.",
    "",
    "Informational comment per entry (name_or_id UUID, name, hostname, type, description)",
    "is not read on import.",
)


def serialize_backup_server(server: BackupServer, ref_key: str) -> dict[str, str]:
    parts = [
        f"name_or_id: {server.backup_server_id}",
        f"name: {server.name}",
        f"hostname: {server.hostname}",
        f"type: {server.server_type.value}",
    ]
    if server.description:
        parts.append(f"description: {server.description}")
    return {
        "ref_key": ref_key,
        "name_or_id": server.name,
        "_comment": " | ".join(parts),
    }


class BackupServers(Kind):
    def __init__(self) -> None:
        super().__init__()
        self._servers: list[BackupServer] = []

    async def fetch(self, ctx: ExportContext) -> None:
        self._servers = await collect_backup_servers(ctx.apm)
        print(f"  Backup servers: {len(self._servers)} found.", file=sys.stderr)

    async def export(self, ctx: ExportContext) -> list[Section]:
        ref_keys = [f"server-{i}" for i in range(1, len(self._servers) + 1)]
        ctx.server_refs = {server.name: ref for server, ref in zip(self._servers, ref_keys, strict=True)}
        ctx.namespace_refs = {server.namespace: ctx.server_refs[server.name] for server in self._servers}
        return [Section(
            name="backup_servers",
            description=_DESCRIPTION,
            entries=[serialize_backup_server(s, ref) for s, ref in zip(self._servers, ref_keys, strict=True)],
            counted_as="backup server(s)",
            write=write_ref_table_open,
        )]
