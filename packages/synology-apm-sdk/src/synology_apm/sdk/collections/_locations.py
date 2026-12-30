"""Where backups are stored: remote storage destinations and backup server locations."""
from __future__ import annotations

from functools import partial
from typing import Any

from .._codec import EnumCodec
from .._transport import WebAPISession
from ..enums import RemoteStorageType
from ..exceptions import ResourceNotFoundError
from ..models.location import LocationInfo
from ._concurrency import _map_concurrently
from ._fields import _seg

# destinationType of tiering and backup copy plans. Unlike a storage's own storageType, it has
# one value for a provider's global and China variants.
_DESTINATION_TYPE_CODEC = EnumCodec({
    "ACTIVE_BACKUP_ENTERPRISE_VAULT": RemoteStorageType.ACTIVE_PROTECT_VAULT,
    "C2_OBJECT_STORAGE":              RemoteStorageType.C2_OBJECT_STORAGE,
    "AWS_S3":                         RemoteStorageType.AMAZON_S3,
    "WASABI_S3":                      RemoteStorageType.WASABI,
    "AZURE_BLOB":                     RemoteStorageType.AZURE_BLOB,
    "COMPATIBLE_S3":                  RemoteStorageType.S3_COMPATIBLE,
}, aliases={
    RemoteStorageType.AMAZON_S3_CHINA:  "AWS_S3",
    RemoteStorageType.AZURE_BLOB_CHINA: "AZURE_BLOB",
})


async def _fetch_remote_storage_location(
    session: WebAPISession,
    dest_id: str,
) -> LocationInfo | None:
    """Look up the LocationInfo for a single remote storage destination.

    Returns None when the destination no longer exists (dangling reference) or
    carries no display name; any other lookup failure propagates to the caller.
    """
    try:
        raw = await session.get(f"/api/v1/external_storage/{_seg(dest_id)}")
    except ResourceNotFoundError:
        return None
    name = raw.get("displayName") or ""
    if not name:
        return None
    return LocationInfo(
        is_remote_storage=True,
        identifier=raw.get("id") or dest_id,
        name=name,
        endpoint=raw.get("endpoint") or "",
        vault=raw.get("vaultName") or None,
    )


async def _build_remote_location_cache(
    session: WebAPISession,
    dest_ids: list[str],
) -> dict[str, LocationInfo]:
    """Resolve remote storage destinations concurrently and return {dest_id: LocationInfo}.

    dest_ids should already be deduplicated; destinations that no longer exist
    are omitted, while any other lookup failure propagates.
    """
    if not dest_ids:
        return {}
    results = await _map_concurrently(partial(_fetch_remote_storage_location, session), dest_ids)
    return {k: v for k, v in zip(dest_ids, results, strict=True) if v is not None}


def _build_location_info(server_info: dict[str, Any]) -> LocationInfo | None:
    """Build LocationInfo from a backupServerInfo or backupCopyServerInfo dict.

    Returns None when hostName is empty (no server configured).
    namespace falls back to uid when absent/empty or equal to "shared".
    """
    name = server_info.get("hostName") or ""
    if not name:
        return None
    namespace = server_info.get("namespace") or ""
    if not namespace or namespace == "shared":
        namespace = server_info.get("uid") or ""
    return LocationInfo(
        is_remote_storage=(server_info.get("destinationType") or "APPLIANCE") != "APPLIANCE",
        identifier=namespace,
        name=name,
        endpoint=server_info.get("addr") or "",
        vault=server_info.get("vaultName") or None,
    )
