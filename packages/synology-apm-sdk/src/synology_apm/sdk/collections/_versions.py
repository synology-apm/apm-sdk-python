"""Backup version access shared by the workload collections: listing, locking and parsing."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from .._codec import EnumCodec, FallbackEnumCodec
from .._transport import WebAPISession
from ..enums import (
    LISTED_VERSION_STATUSES,
    CopyReason,
    MachineWorkloadType,
    VersionCopyStatus,
    VersionStatus,
)
from ..exceptions import APIError, ResourceNotFoundError
from ..models.list_result import ListResult
from ..models.location import LocationInfo
from ..models.version import VersionLocation, WorkloadVersion
from ..models.workload import Workload
from ._copy_status import _parse_verify_status, _resolve_copy_reason
from ._fields import _parse_ts_or_now, _seg, _uid_ref
from ._pagination import _paginate

_VERSION_STATUS_CODEC = FallbackEnumCodec({
    "NONE":         VersionStatus.NO_BACKUPS,
    "BACKING_UP":   VersionStatus.BACKING_UP,
    "COMPLETED":    VersionStatus.SUCCESS,
    "FAILED":       VersionStatus.FAILED,
    "PARTIAL":      VersionStatus.PARTIAL,
    "CANCELED":     VersionStatus.CANCELED,
    "PAUSED":       VersionStatus.PAUSED,
    "DELETING":     VersionStatus.DELETING,
    "DELETE_FAILED": VersionStatus.DELETE_FAILED,
}, fallback=VersionStatus.NO_BACKUPS)

_VERSION_COPY_STATUS_CODEC = EnumCodec({
    "COPY_STATUS_NONE":        VersionCopyStatus.COMPLETED,
    "COPY_STATUS_NOT_ENABLED": VersionCopyStatus.NOT_ENABLED,
    "COPY_STATUS_IN_PROGRESS": VersionCopyStatus.IN_PROGRESS,
    "COPY_STATUS_WAITING":     VersionCopyStatus.WAITING,
    "COPY_STATUS_SCHEDULED":   VersionCopyStatus.SCHEDULED,
    "COPY_STATUS_SKIPPED":     VersionCopyStatus.SKIPPED,
    "COPY_STATUS_FAILED":      VersionCopyStatus.FAILED,
    "COPY_STATUS_RETRY":       VersionCopyStatus.RETRY,
})


def _version_status_params(statuses: list[VersionStatus] | None) -> list[str]:
    if statuses is None:
        statuses = list(LISTED_VERSION_STATUSES)
    if not statuses:
        raise ValueError("statuses must not be empty.")
    unlisted = [s.value for s in statuses if s not in LISTED_VERSION_STATUSES]
    if unlisted:
        raise ValueError(
            f"statuses: versions are never listed with status {', '.join(unlisted)}; "
            f"use {', '.join(s.value for s in LISTED_VERSION_STATUSES)}."
        )
    return [raw for s in dict.fromkeys(statuses) for raw in _VERSION_STATUS_CODEC.filter_values(s)]


class _VersionMixin:
    """Mixin providing shared version access methods for workload collections."""

    _session: WebAPISession

    def _version_wl_type(self, workload: Workload) -> MachineWorkloadType | None:
        """Hook: workload sub-type passed to the version parser for verify-status resolution.

        Returns None by default (no verify status); MachineWorkloadCollection overrides it.
        """
        return None

    async def list_versions(
        self,
        workload: Workload,
        limit: int = 20,
        offset: int = 0,
        since: datetime | None = None,
        until: datetime | None = None,
        statuses: list[VersionStatus] | None = None,
    ) -> ListResult[WorkloadVersion]:
        """List backup version history for a Workload (descending order, newest first).

        Args:
            workload: Workload object (obtained via get()).
            limit:    Maximum versions to return.
            offset:   Pagination start offset (default 0).
            since:    Return only versions created after this time.
            until:    Return only versions created before this time.
            statuses: Return only versions with one of these statuses, each one of
                ``LISTED_VERSION_STATUSES`` (default: all of them; versions still backing
                up are never listed).

        Returns:
            ListResult of (versions, total) where total is the count of all
            matching versions (before limit/offset are applied).

        Raises:
            ValueError: ``statuses`` is empty or holds a status not in ``LISTED_VERSION_STATUSES``.
        """
        params: list[tuple[str, str | int]] = [
            ("limit", limit),
            ("offset", offset),
            ("orderBy", "ORDER_BY_START_TIME"),
            ("orderDirection", "ORDER_DIRECTION_DESC"),
        ]
        params += [("status", raw) for raw in _version_status_params(statuses)]
        if since:
            params.append(("createStartTimestamp", str(int(since.timestamp()))))
        if until:
            params.append(("createEndTimestamp", str(int(until.timestamp()))))
        raw = await self._session.get(
            f"/api/v1/workload/{_seg(workload.namespace)}/{_seg(workload.workload_id)}/version",
            params=params,
        )
        wl_type = self._version_wl_type(workload)
        return ListResult(
            [_parse_version(v, workload.workload_id, wl_type) for v in raw.get("versions") or []],
            raw.get("total"),
        )

    async def get_latest_version(
        self, workload: Workload, *, statuses: list[VersionStatus] | None = None,
    ) -> WorkloadVersion:
        """Get the latest backup version for a Workload.

        Args:
            workload: Workload object (obtained via get()).
            statuses: Consider only versions with one of these statuses (as in list_versions()).

        Raises:
            ResourceNotFoundError: No (matching) backup version exists yet.
            ValueError: ``statuses`` is empty or holds a status list_versions() does not accept.
        """
        versions, _ = await self.list_versions(workload, limit=1, statuses=statuses)
        if not versions:
            which = "" if statuses is None else f" with status {', '.join(s.value for s in statuses)}"
            raise ResourceNotFoundError(
                f"No backup version{which} found for workload '{workload.workload_id}'.",
                resource_type="WorkloadVersion",
                resource_id=workload.workload_id,
            )
        return versions[0]

    async def get_version(self, workload: Workload, version_id: str) -> WorkloadVersion:
        """Search for a backup version by version_id and return it when found.

        Pages through results (50 per page); complements get_latest_version().
        The returned WorkloadVersion contains full location data suitable for
        lock_version() / unlock_version().

        Args:
            workload:   Workload object (obtained via get()).
            version_id: Target version ID.

        Raises:
            ResourceNotFoundError: The specified version_id was not found.
        """
        async def fetch(offset: int, limit: int) -> tuple[list[WorkloadVersion], int | None]:
            versions, _ = await self.list_versions(workload, limit=limit, offset=offset)
            return versions, None

        async for v in _paginate(fetch, page_size=50):
            if v.version_id == version_id:
                return v
        raise ResourceNotFoundError(
            f"Version '{version_id}' not found for workload '{workload.workload_id}'.",
            resource_type="WorkloadVersion",
            resource_id=version_id,
        )

    async def lock_version(self, version: WorkloadVersion) -> None:
        """Lock a backup version to prevent deletion by retention rules.

        Args:
            version: WorkloadVersion with location data, as returned by
                list_versions(), get_latest_version(), or get_version().

        Raises:
            APIError: The version has no location data, or APM rejected the lock operation.
        """
        await _post_version_lock(self._session, version, locked=True)

    async def unlock_version(self, version: WorkloadVersion) -> None:
        """Unlock a backup version, allowing retention rules to delete it.

        Args:
            version: WorkloadVersion with location data, as returned by
                list_versions(), get_latest_version(), or get_version().

        Raises:
            APIError: The version has no location data, or APM rejected the unlock operation.
        """
        await _post_version_lock(self._session, version, locked=False)


async def _post_version_lock(
    session: WebAPISession, version: WorkloadVersion, locked: bool
) -> None:
    """POST /api/v1/version/batch/lock or .../unlock.

    groupLeader is the top-level namespace + version_id of the WorkloadVersion.
    nsUidPairs is built from each VersionLocation's namespace + id directly.
    """
    leader = _uid_ref(version.version_id, version.namespace)
    pairs = [_uid_ref(loc.location_id, loc.namespace) for loc in version.locations]
    if not pairs:
        raise APIError(
            f"Version '{version.version_id}' has no location data; cannot lock/unlock.",
            response_body=None,
        )

    endpoint = "/api/v1/version/batch/lock" if locked else "/api/v1/version/batch/unlock"
    resp = await session.post(
        endpoint,
        json={"groups": [{"groupLeader": leader, "nsUidPairs": pairs}]},
    )
    errors = resp.get("errors") or [] if resp else []
    if errors:
        action = "lock" if locked else "unlock"
        raise APIError(
            f"Failed to {action} version '{version.version_id}': {errors}",
            response_body=resp,
        )


# ── Version response parsers ──────────────────────────────────────────────────


def _parse_version(
    raw: dict[str, Any], workload_id: str, wl_type: MachineWorkloadType | None = None
) -> WorkloadVersion:
    """Convert a single version object from an API response to the SDK model."""
    spec: dict[str, Any] = raw.get("spec") or {}
    status: dict[str, Any] = raw.get("status") or {}

    portal_version_id: str = spec.get("versionId") or ""
    version_id: str = raw.get("id") or ""
    created_at = _parse_ts_or_now(status.get("startTime"))

    version_status = _VERSION_STATUS_CODEC.decode(status.get("status"))

    size_bytes = int(status.get("transferredSize") or 0)

    locations = [
        loc
        for raw_loc in raw.get("locations") or []
        for loc in _parse_version_location(raw_loc)
    ]
    verify_status = _parse_verify_status(status.get("verifyStatus"), wl_type) if wl_type is not None else None

    copy_status = _VERSION_COPY_STATUS_CODEC.decode(raw.get("copyStatus"))
    copy_reason: CopyReason | None = None
    if copy_status in (VersionCopyStatus.SKIPPED, VersionCopyStatus.RETRY, VersionCopyStatus.FAILED):
        copy_reason = _resolve_copy_reason(
            status.get("copyStatus") or "",
            status.get("copyStatusReason"),
        )

    return WorkloadVersion(
        version_id=version_id,
        workload_id=workload_id,
        namespace=raw.get("namespace") or "",
        created_at=created_at,
        status=version_status,
        execution_id=spec.get("executionId") or "",
        locked=bool(spec.get("locked") or False),
        changed_size_bytes=size_bytes,
        portal_version_id=portal_version_id,
        snapshot_id=spec.get("snapshotId") or "",
        verify_status=verify_status,
        locations=locations,
        copy_status=copy_status,
        copy_reason=copy_reason,
    )


def _parse_version_location(raw: dict[str, Any]) -> list[VersionLocation]:
    """Expand one API locations[] entry into one VersionLocation per versionUid."""
    is_remote = (raw.get("locationType") or "APPLIANCE") != "APPLIANCE"
    ext = raw.get("externalStorageInfo")
    if ext:
        info = LocationInfo(
            is_remote_storage=is_remote,
            identifier=ext.get("storageUid") or "",
            name=ext.get("displayName") or "",
            endpoint=ext.get("endpoint") or "",
            vault=ext.get("vaultName") or None,
        )
    else:
        server_info = raw.get("backupServerInfo") or {}
        info = LocationInfo(
            is_remote_storage=is_remote,
            identifier=raw.get("namespace") or "",
            name=server_info.get("hostName") or "",
            endpoint=server_info.get("address") or "",
            vault=None,
        )
    namespace = raw.get("namespace") or ""
    connection_id: str | None = raw.get("connectionId") or None
    return [
        VersionLocation(
            namespace=namespace,
            location_info=info,
            location_id=uid,
            connection_id=connection_id,
        )
        for uid in raw.get("versionUids") or []
    ]
