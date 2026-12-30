"""Backup server lookups needed by other collections."""
from __future__ import annotations

from typing import Any

from .._transport import WebAPISession
from ._pagination import _paginate


async def _resolve_namespaces_to_server_ids(session: WebAPISession, namespaces: list[str]) -> list[str]:
    """Resolve one or more backup server namespaces to their internal server IDs.

    One scan of the backup servers covers every namespace; the IDs keep the order of
    `namespaces`. A namespace with no matching backup server, or whose server has no ID,
    contributes nothing rather than raising. An empty result therefore means "matches
    nothing"; the caller must not fall back to an unfiltered lookup.
    """
    async def fetch(offset: int, limit: int) -> tuple[list[dict[str, Any]], int | None]:
        raw = await session.get(
            "/api/v1/infra/backup_server",
            params={"offset": offset, "limit": limit},
        )
        return raw.get("backupServers") or [], raw.get("total")

    wanted = set(namespaces)
    found: dict[str, str] = {}
    async for server in _paginate(fetch, page_size=500):
        ns = server.get("namespace")
        if ns in wanted and ns not in found:
            server_id = str(server.get("id") or "")
            if server_id:
                found[ns] = server_id
                if len(found) == len(wanted):
                    break

    return [found[ns] for ns in namespaces if ns in found]
