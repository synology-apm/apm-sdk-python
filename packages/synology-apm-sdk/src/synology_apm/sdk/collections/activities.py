"""ActivityCollection — interface for querying backup/restore activity records.

Response parsing, and the codecs that requests take their filter and workload type values
from, live in _activity_parsers.py.
"""
from __future__ import annotations

import dataclasses
from collections.abc import Awaitable, Callable
from datetime import datetime
from functools import partial
from typing import Any, ClassVar, Generic, TypeVar

from .._transport import WebAPISession, has_detail_code
from ..enums import (
    BackupActivityStatus,
    BackupScope,
    GWSWorkloadType,
    M365WorkloadType,
    MachineWorkloadType,
    RestoreActivityStatus,
    RestoreType,
    WorkloadCategory,
)
from ..exceptions import InvalidOperationError, ResourceNotFoundError
from ..models.activity import BackupActivity, RestoreActivity
from ..models.list_result import ListResult
from ..models.version import WorkloadVersion
from ..models.workload import Workload
from ._activity_parsers import (
    _ACTIVITY_WORKLOAD_TYPE_CODEC,
    _BACKUP_SCOPE_CODEC,
    _BACKUP_STATUS_CODEC,
    _CATEGORY_SERVICE_CODEC,
    _GWS_SAAS_SERVICE_CODEC,
    _M365_SAAS_SERVICE_CODEC,
    _parse_backup_activity,
    _parse_data_sizes,
    _parse_log_entries,
    _parse_restore_activity,
    _restore_type_filter,
)
from ._fields import _uid_ref
from ._pagination import _paginate
from ._tunnel import _tunnel_get
from ._workload_common import _wl_params

ActivityT = TypeVar("ActivityT", BackupActivity, RestoreActivity)


async def _get_latest_by_name(
    search: Callable[[bool, int, int], Awaitable[ListResult[ActivityT]]],
    detail: Callable[[ActivityT], Awaitable[ActivityT]],
    name: str,
    noun: str,
) -> ActivityT:
    """Shared body for get_latest_by_workload_name(): search RECENT then HISTORY, exact-match the name.

    ``search(history, offset, limit)`` lists one page of keyword matches, newest first. They include
    activities whose workload or plan name only contains the keyword, so each list is paged until the
    first exact match.
    ``detail`` completes the matched listed activity.
    """
    q = name.lower()
    for history in (False, True):
        async for activity in _paginate(partial(search, history), page_size=50):
            if activity.workload_name.lower() == q:
                return await detail(activity)
    raise ResourceNotFoundError(
        f"No {noun} activity found for workload '{name}'.",
        resource_type="Activity",
        resource_id=name,
    )


async def _fetch_backup_activity_detail(
    session: WebAPISession, *, execution_id: str, workload_id: str, namespace: str,
) -> dict[str, Any]:
    """GET /api/v1/activity/backup/activity and return its `activity` sub-object."""
    raw_detail = await session.get(
        "/api/v1/activity/backup/activity",
        params={"executionId": execution_id, "workloadUid": workload_id, "namespace": namespace},
    )
    detail: dict[str, Any] = raw_detail.get("activity") or {}
    return detail


async def _fetch_backup_detail_extras(
    session: WebAPISession,
    detail: dict[str, Any],
    *,
    log_uid: str,
    log_namespace: str,
    include_logs: bool = True,
) -> dict[str, Any]:
    """Return the BackupActivity fields that only a fetched activity detail provides.

    data_change_bytes, data_deduped_bytes and backup_scope come from the detail; with include_logs,
    the activity's detail log is fetched too.
    """
    detail_status = detail.get("status") or {}
    detail_spec = detail.get("spec") or {}

    data_change, data_deduped = _parse_data_sizes(detail_status)
    machine_info = detail_spec.get("machineInfo") or {}
    backup_scope: BackupScope | None = _BACKUP_SCOPE_CODEC.decode(machine_info.get("backupScope"))

    extras: dict[str, Any] = {
        "data_change_bytes": data_change,
        "data_deduped_bytes": data_deduped,
        "backup_scope": backup_scope,
    }
    if include_logs:
        raw_logs = await _tunnel_get(
            session,
            log_namespace,
            "/api/v1/log/detail-log",
            params={"limit": 1001, "offset": 0, "backupActivityUid": log_uid},
        )
        extras["log_entries"] = _parse_log_entries(raw_logs.get("detailLogs") or [])
    return extras


class _BaseActivityCollection(Generic[ActivityT]):
    """Shared list / scan / latest-by-name logic for activity collections.

    Subclasses set the class-level hooks below and implement _parse(), get(), and cancel().
    """

    _list_endpoint: ClassVar[str]
    _status_param: ClassVar[str]

    def __init__(self, session: WebAPISession) -> None:
        self._session = session

    def _parse(self, raw: dict[str, Any]) -> ActivityT:
        """Convert one raw API activity object to its SDK model. Implemented by each subclass."""
        raise NotImplementedError  # pragma: no cover

    async def _require_by_id(self, activity_id: str) -> ActivityT:
        """The listed activity with this activity_id; raise ResourceNotFoundError when there is none."""
        target = await self._find_by_id(activity_id)
        if target is None:
            raise ResourceNotFoundError(
                f"Activity '{activity_id}' not found.",
                resource_type="Activity",
                resource_id=activity_id,
            )
        return target

    async def _list_impl(
        self,
        *,
        status_api: list[str],
        extra_params: list[tuple[str, str | int]] | None = None,
        since: datetime | None,
        until: datetime | None,
        keyword: str | None,
        history: bool,
        limit: int,
        offset: int,
    ) -> ListResult[ActivityT]:
        """Shared body for list(): build the query params and parse the response."""
        params: list[tuple[str, str | int]] = [
            ("listMethod", "HISTORY" if history else "RECENT"),
            ("offset", offset),
            ("limit", limit),
            ("orderBy", "ORDER_BY_START_TIME"),
            ("orderDirection", "ORDER_DIRECTION_DESC"),
        ]
        if extra_params:
            params.extend(extra_params)
        params.extend((self._status_param, api_status) for api_status in status_api)
        if since:
            params.append(("rangeStartTime", str(int(since.timestamp()))))
        if until:
            params.append(("rangeEndTime", str(int(until.timestamp()))))
        if keyword:
            params.append(("keyword", keyword))

        raw = await self._session.get(self._list_endpoint, params=params)
        return ListResult(
            [self._parse(item["activity"]) for item in raw.get("activities") or []], raw.get("total")
        )

    async def _find_by_id(self, activity_id: str) -> ActivityT | None:
        """Page through recent then historical activities to locate one by activity_id.

        Compares the raw uid (which activity_id is parsed from), so only the match is parsed.
        """
        list_method: str
        for list_method in ("RECENT", "HISTORY"):

            async def fetch(
                offset: int, limit: int, method: str = list_method
            ) -> tuple[list[dict[str, Any]], int | None]:
                params: list[tuple[str, str | int]] = [
                    ("listMethod", method),
                    ("offset", offset),
                    ("limit", limit),
                    ("orderBy", "ORDER_BY_START_TIME"),
                    ("orderDirection", "ORDER_DIRECTION_DESC"),
                ]
                raw_page = await self._session.get(self._list_endpoint, params=params)
                return raw_page.get("activities") or [], raw_page.get("total")

            async for item in _paginate(fetch):
                if (item["activity"].get("uid") or "") == activity_id:
                    return self._parse(item["activity"])
        return None


# The cancel request takes one list per workload category; an activity goes only in its own.
_CATEGORY_TO_CANCEL_KEY: dict[WorkloadCategory, str] = {
    WorkloadCategory.MACHINE: "deviceNsUidPairs",
    WorkloadCategory.M365: "m365NsUidPairs",
    WorkloadCategory.GWS: "gwNsUidPairs",
}


class BackupActivityCollection(_BaseActivityCollection[BackupActivity]):
    """Interface for querying backup activity records.

    Accessed via ActivityCollection.backup.
    """

    _list_endpoint = "/api/v2/activity/backup/activities"
    _status_param = "backupStatus"

    def _parse(self, raw: dict[str, Any]) -> BackupActivity:
        return _parse_backup_activity(raw)

    async def list(
        self,
        status: list[BackupActivityStatus] | None = None,
        machine_types: list[MachineWorkloadType] | None = None,
        m365_types: list[M365WorkloadType] | None = None,
        gws_types: list[GWSWorkloadType] | None = None,
        namespace: list[str] | None = None,
        workload: Workload | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        keyword: str | None = None,
        history: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> ListResult[BackupActivity]:
        """List backup activity records.

        Args:
            status: Backup activity status filter (OR logic).
            machine_types: Machine workload sub-type filter (OR logic).
            m365_types: M365 service type filter (OR logic).
            gws_types: GWS service type filter (OR logic).
            namespace: Backup server namespace filter (OR logic). Restricts results
                to activities on the given backup server(s). Namespace values can be
                obtained from ``apm.backup_servers.list()``.
            workload: Restrict results to a single workload's activities, matched by
                ``(workload.workload_id, workload.namespace)``. Composes with
                ``namespace`` above (workload-level vs. backup-server-level scoping).
            since: Only include activities started at or after this time
                (inclusive).
            until: Only include activities started at or before this time
                (inclusive).
            keyword: Free-text search across workload name / plan name.
            history: False (default) = ongoing activities; True = completed
                activity history.
            limit: Maximum number of records to return (default 100).
            offset: Pagination start offset (default 0).

        Returns:
            (list of BackupActivity, total) for the selected mode.
        """
        status_api = [api for s in (status or []) for api in _BACKUP_STATUS_CODEC.filter_values(s)]
        extra_params: list[tuple[str, str | int]] = [("namespace", ns) for ns in namespace or []]
        extra_params.extend(
            ("categoryService", api)
            for mt in machine_types or [] for api in _CATEGORY_SERVICE_CODEC.filter_values(mt)
        )
        extra_params.extend(
            ("saasServiceType", api)
            for st in m365_types or [] for api in _M365_SAAS_SERVICE_CODEC.filter_values(st)
        )
        extra_params.extend(
            ("saasServiceType", api)
            for gt in gws_types or [] for api in _GWS_SAAS_SERVICE_CODEC.filter_values(gt)
        )
        if workload is not None:
            extra_params.extend(_wl_params(workload))
        return await self._list_impl(
            status_api=status_api,
            extra_params=extra_params or None,
            since=since,
            until=until,
            keyword=keyword,
            history=history,
            limit=limit,
            offset=offset,
        )

    async def get(self, activity_id: str, *, include_logs: bool = True) -> BackupActivity:
        """Fetch the details of a backup activity by activity_id.

        Args:
            activity_id: Unique activity identifier.
            include_logs: Attach the activity's log entries. Pass ``False`` when only its status
                and sizes are needed (for example while polling); ``log_entries`` is then
                ``None``.

        Raises:
            ResourceNotFoundError: The specified ID does not exist.
        """
        return await self._with_details(await self._require_by_id(activity_id), include_logs=include_logs)

    async def _with_details(self, target: BackupActivity, *, include_logs: bool = True) -> BackupActivity:
        """``target`` (a listed activity) with its details, and optionally its logs, attached."""
        detail = await _fetch_backup_activity_detail(
            self._session,
            execution_id=target.execution_id,
            workload_id=target.workload_id,
            namespace=target.namespace,
        )
        extras = await _fetch_backup_detail_extras(
            self._session, detail, log_uid=target.activity_id, log_namespace=target.namespace,
            include_logs=include_logs,
        )
        return dataclasses.replace(target, **extras)

    async def get_latest_by_workload_name(self, name: str) -> BackupActivity:
        """Fetch the latest backup activity details (including logs) for a given workload name.

        Ongoing activities are searched before history.

        Args:
            name: Workload display name (exact match, case-insensitive).

        Raises:
            ResourceNotFoundError: No activity found with a matching workload_name.
        """
        return await _get_latest_by_name(
            lambda history, offset, limit: self.list(keyword=name, history=history, limit=limit, offset=offset),
            self._with_details,
            name,
            "backup",
        )

    async def get_by_version(self, version: WorkloadVersion) -> BackupActivity:
        """Fetch backup activity details (including logs) for a specific backup version.

        Args:
            version: WorkloadVersion object (obtained from workloads.list_versions() or
                     workloads.get_version()).

        Returns:
            BackupActivity for the matching execution_id/workload_id/namespace. If no
            activity matches, returns a BackupActivity with default/empty field values
            instead of raising.
        """
        detail = await _fetch_backup_activity_detail(
            self._session,
            execution_id=version.execution_id,
            workload_id=version.workload_id,
            namespace=version.namespace,
        )
        base = _parse_backup_activity(detail)
        extras = await _fetch_backup_detail_extras(
            self._session, detail, log_uid=detail.get("uid") or "", log_namespace=version.namespace,
        )
        return dataclasses.replace(base, **extras)

    async def cancel(self, activity: BackupActivity) -> None:
        """Cancel a running backup activity.

        Args:
            activity: The backup activity to cancel.
        """
        pair = _uid_ref(activity.activity_id, activity.namespace)
        await self._session.post(
            "/api/v1/activity/cancel/backup/activities",
            json={
                key: [pair] if activity.category == category else []
                for category, key in _CATEGORY_TO_CANCEL_KEY.items()
            },
        )


# errorCode of /api/v2/activity/restore/activities when the workload.uid/workload.namespace filter
# matches no workload (errorString.key: "database_query_failed"). The backup-activities endpoint
# answers with an empty page instead.
_RESTORE_WORKLOAD_NOT_FOUND_CODE = 1002


class RestoreActivityCollection(_BaseActivityCollection[RestoreActivity]):
    """Interface for querying restore activity records.

    Accessed via ActivityCollection.restore.
    """

    _list_endpoint = "/api/v2/activity/restore/activities"
    _status_param = "restoreStatus"

    def _parse(self, raw: dict[str, Any]) -> RestoreActivity:
        return _parse_restore_activity(raw)

    async def list(
        self,
        status: list[RestoreActivityStatus] | None = None,
        workload: Workload | None = None,
        restore_types: list[RestoreType] | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        keyword: str | None = None,
        history: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> ListResult[RestoreActivity]:
        """List restore activity records.

        Args:
            status: Restore activity status filter (OR logic). ``READY_FOR_MIGRATE`` also
                matches sandboxes that are ``SANDBOX_READY``.
            workload: Restrict results to a single workload's activities, matched by
                ``(workload.workload_id, workload.namespace)``. Returns ``([], 0)``
                if no workload matching this reference exists on the server.
            restore_types: Restore type filter (OR logic), combined with ``status`` (an
                activity must match both); for example ``[RestoreType.INSTANT_SANDBOX]`` lists
                sandboxes only.
            since: Only include activities started at or after this time
                (inclusive).
            until: Only include activities started at or before this time
                (inclusive).
            keyword: Free-text search across workload name / plan name.
            history: False (default) = ongoing activities; True = completed
                activity history.
            limit: Maximum number of records to return (default 100).
            offset: Pagination start offset (default 0).

        Returns:
            (list of RestoreActivity, total) for the selected mode.

        Raises:
            ValueError: ``restore_types`` holds ``RestoreType.UNKNOWN``; or ``status`` holds
                ``SANDBOX_READY`` but not ``READY_FOR_MIGRATE``, and either ``restore_types``
                is given but is not ``[RestoreType.INSTANT_SANDBOX]``, or ``restore_types`` is
                omitted and ``status`` holds another status.
            ResourceNotFoundError: Raised for any cause other than a non-matching
                ``workload`` filter (which instead returns ``([], 0)``, see above).
        """
        status_api, type_api = _restore_type_filter(status, restore_types)
        extra_params: list[tuple[str, str | int]] = _wl_params(workload) if workload is not None else []
        extra_params += [("restoreType", t) for t in type_api]
        try:
            return await self._list_impl(
                status_api=status_api,
                extra_params=extra_params,
                since=since,
                until=until,
                keyword=keyword,
                history=history,
                limit=limit,
                offset=offset,
            )
        except ResourceNotFoundError as exc:
            if workload is None or not has_detail_code(exc.response_body, _RESTORE_WORKLOAD_NOT_FOUND_CODE):
                raise
            return ListResult([], 0)

    async def get(self, activity_id: str, *, include_logs: bool = True) -> RestoreActivity:
        """Fetch the details of a restore activity by activity_id.

        Args:
            activity_id: Unique activity identifier.
            include_logs: Attach the activity's log entries. Pass ``False`` when only its status
                is needed (for example while polling); ``log_entries`` is then ``None``.

        Raises:
            ResourceNotFoundError: The specified ID does not exist.
        """
        target = await self._require_by_id(activity_id)
        return await self._with_details(target) if include_logs else target

    async def _with_details(self, target: RestoreActivity) -> RestoreActivity:
        """Return ``target`` (a listed activity) with its detail log attached."""
        raw_logs = await _tunnel_get(
            self._session,
            target.namespace,
            "/api/v1/log/detail-log",
            params={"limit": 1001, "offset": 0, "restoreActivityUid": target.activity_id},
        )
        log_entries = _parse_log_entries(raw_logs.get("detailLogs") or [])
        return dataclasses.replace(target, log_entries=log_entries)

    async def get_latest_by_workload_name(self, name: str) -> RestoreActivity:
        """Fetch the latest restore activity details (including logs) for a given workload name.

        Ongoing activities are searched before history.

        Args:
            name: Workload display name (exact match, case-insensitive).

        Raises:
            ResourceNotFoundError: No activity found with a matching workload_name.
        """
        return await _get_latest_by_name(
            lambda history, offset, limit: self.list(keyword=name, history=history, limit=limit, offset=offset),
            self._with_details,
            name,
            "restore",
        )

    async def cancel(self, activity: RestoreActivity) -> None:
        """Cancel a running restore activity; for a sandbox, stop and delete its VM.

        Args:
            activity: The restore activity to cancel.

        Raises:
            InvalidOperationError: activity.workload_type has no known cancel mapping.
        """
        if activity.workload_type not in _ACTIVITY_WORKLOAD_TYPE_CODEC:
            raise InvalidOperationError(
                f"Cannot cancel restore activity with unknown workload type: {activity.workload_type!r}",
                resource_type="RestoreActivity",
                resource_id=activity.activity_id,
            )
        # Keyed on the activity's workload rather than its own ID, unlike
        # BackupActivityCollection.cancel().
        await self._session.post(
            "/api/v1/activity/cancel/restore/activities",
            json={
                "activities": [
                    {
                        "workload": _uid_ref(activity.workload_id, activity.workload_namespace),
                        "executionId": activity.execution_id,
                        "namespace": activity.namespace,
                        "workloadType": _ACTIVITY_WORKLOAD_TYPE_CODEC.encode(activity.workload_type),
                    }
                ]
            },
        )


class ActivityCollection:
    """Namespace interface for backup and restore activity records.

    Accessed via APMClient.activities.
    """

    def __init__(self, session: WebAPISession) -> None:
        self._backup  = BackupActivityCollection(session)
        self._restore = RestoreActivityCollection(session)

    @property
    def backup(self) -> BackupActivityCollection:
        """Access the BackupActivityCollection."""
        return self._backup

    @property
    def restore(self) -> RestoreActivityCollection:
        """Access the RestoreActivityCollection."""
        return self._restore

