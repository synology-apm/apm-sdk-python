"""LogCollection — collection interface for server-scoped log queries."""
from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, TypeVar

from .._codec import EnumCodec, FallbackEnumCodec
from .._transport import WebAPISession
from ..enums import APMActivityLogType, LogLevel
from ..models.backup_server import BackupServer
from ..models.list_result import ListResult
from ..models.log import APMActivityLog, ConnectionLog, DriveLog, SystemLog
from ._tunnel import _tunnel_get

_LogT = TypeVar("_LogT")

# Shared by the server logs here and the activity log entries in _activity_parsers.py.
_LOG_LEVEL_CODEC = FallbackEnumCodec({
    "LEVEL_INFORMATION": LogLevel.INFO,
    "LEVEL_WARNING":     LogLevel.WARNING,
    "LEVEL_ERROR":       LogLevel.ERROR,
}, fallback=LogLevel.INFO)

_ACTIVITY_LOG_TYPE_CODEC = EnumCodec({
    "PROTECTION":  APMActivityLogType.PROTECTION,
    "SYSTEM":      APMActivityLogType.SYSTEM,
    "DATA_ACCESS": APMActivityLogType.DATA_ACCESS,
})


def _parse_ts(raw_ts: str | int) -> datetime:
    # Distinct from _fields._parse_ts_optional/_parse_ts_or_now on purpose: log entries
    # always carry a real timestamp, so there is no "0"/None sentinel to map to None or now.
    return datetime.fromtimestamp(int(raw_ts), tz=UTC)


def _to_int_ts(dt: datetime) -> int:
    return int(dt.timestamp())


class LogCollection:
    """Collection interface for querying server-scoped logs in APM.

    Accessed via APMClient.logs; should not be instantiated directly.
    All methods require a BackupServer to route the request to the correct backup server.
    Only BackupServerType.DP (ActiveProtect Appliance) servers support these log queries;
    the SDK does not pre-validate the server type before sending the request.
    """

    def __init__(self, session: WebAPISession) -> None:
        self._session = session

    async def _list_logs(
        self,
        server: BackupServer,
        endpoint: str,
        resp_key: str,
        parse: Callable[[dict[str, Any]], _LogT],
        *,
        with_total: bool = True,
        levels: list[LogLevel] | None,
        since: datetime | None,
        until: datetime | None,
        keyword: str | None,
        limit: int,
        offset: int,
        log_type: APMActivityLogType | None = None,
        location: str | None = None,
    ) -> ListResult[_LogT]:
        """Fetch and parse one page of a server-scoped log endpoint.

        resp_key names the response field that holds the entries. The total is None when
        with_total is False (the endpoint does not report a reliable count for this log type).
        """
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if levels:
            params["levels"] = [raw for lv in levels for raw in _LOG_LEVEL_CODEC.filter_values(lv)]
        if log_type is not None:
            params["type"] = _ACTIVITY_LOG_TYPE_CODEC.encode(log_type)
        if since is not None:
            params["startTime"] = _to_int_ts(since)
        if until is not None:
            params["endTime"] = _to_int_ts(until)
        if keyword:
            params["keyword"] = keyword
        if location:
            params["location"] = location
        raw = await _tunnel_get(self._session, server.namespace, endpoint, params=params)
        return ListResult([parse(entry) for entry in raw.get(resp_key) or []], raw.get("total") if with_total else None)

    async def list_activity(
        self,
        server: BackupServer,
        *,
        levels: list[LogLevel] | None = None,
        log_type: APMActivityLogType | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        keyword: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> ListResult[APMActivityLog]:
        """List activity logs from the specified backup server.

        Args:
            server: Target backup server (obtained from BackupServerCollection).
            levels: Filter by severity level; pass multiple values to include more than one.
            log_type: Filter by log category. Single value only.
            since: Start of time range (inclusive).
            until: End of time range (inclusive).
            keyword: Keyword search string.
            limit: Maximum number of records to return (default 25).
            offset: Pagination start offset (default 0).

        Returns:
            (list of APMActivityLog, None — total count is not available for this log type)
        """
        return await self._list_logs(
            server, "/api/v1/log/aem-log", "aemLogs", _parse_activity_log, with_total=False,
            levels=levels, log_type=log_type, since=since, until=until, keyword=keyword, limit=limit, offset=offset,
        )

    async def list_drive(
        self,
        server: BackupServer,
        *,
        levels: list[LogLevel] | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        keyword: str | None = None,
        location: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> ListResult[DriveLog]:
        """List drive information logs from the specified backup server.

        Args:
            server: Target backup server (obtained from BackupServerCollection).
            levels: Filter by severity level; pass multiple values to include more than one.
            since: Start of time range (inclusive).
            until: End of time range (inclusive).
            keyword: Keyword search string.
            location: Drive location filter.
            limit: Maximum number of records to return (default 25).
            offset: Pagination start offset (default 0).

        Returns:
            (list of DriveLog, total count)
        """
        return await self._list_logs(
            server, "/api/v1/log/drive-log", "driveLogs", _parse_drive_log,
            levels=levels, location=location, since=since, until=until, keyword=keyword, limit=limit, offset=offset,
        )

    async def list_connection(
        self,
        server: BackupServer,
        *,
        levels: list[LogLevel] | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        keyword: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> ListResult[ConnectionLog]:
        """List connection logs from the specified backup server.

        Args:
            server: Target backup server (obtained from BackupServerCollection).
            levels: Filter by severity level; pass multiple values to include more than one.
            since: Start of time range (inclusive).
            until: End of time range (inclusive).
            keyword: Keyword search string.
            limit: Maximum number of records to return (default 25).
            offset: Pagination start offset (default 0).

        Returns:
            (list of ConnectionLog, total count)
        """
        return await self._list_logs(
            server, "/api/v1/log/connection-log", "connectionLogs", lambda raw: ConnectionLog(**_user_log_fields(raw)),
            levels=levels, since=since, until=until, keyword=keyword, limit=limit, offset=offset,
        )

    async def list_system(
        self,
        server: BackupServer,
        *,
        levels: list[LogLevel] | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        keyword: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> ListResult[SystemLog]:
        """List advanced system logs from the specified backup server.

        Args:
            server: Target backup server (obtained from BackupServerCollection).
            levels: Filter by severity level; pass multiple values to include more than one.
            since: Start of time range (inclusive).
            until: End of time range (inclusive).
            keyword: Keyword search string.
            limit: Maximum number of records to return (default 25).
            offset: Pagination start offset (default 0).

        Returns:
            (list of SystemLog, total count)
        """
        return await self._list_logs(
            server, "/api/v1/log/general-log", "generalLogs", lambda raw: SystemLog(**_user_log_fields(raw)),
            levels=levels, since=since, until=until, keyword=keyword, limit=limit, offset=offset,
        )


def _parse_activity_log(raw: dict[str, Any]) -> APMActivityLog:
    """Convert a raw aem-log entry to APMActivityLog."""
    return APMActivityLog(
        level=_LOG_LEVEL_CODEC.decode(raw.get("level")),
        log_type=_ACTIVITY_LOG_TYPE_CODEC.decode(raw.get("type")),
        timestamp=_parse_ts(raw.get("timestamp") or 0),
        username=raw.get("username") or "",
        description=raw.get("description") or "",
    )


def _parse_drive_log(raw: dict[str, Any]) -> DriveLog:
    """Convert a raw drive-log entry to DriveLog."""
    return DriveLog(
        level=_LOG_LEVEL_CODEC.decode(raw.get("level")),
        timestamp=_parse_ts(raw.get("timestamp") or 0),
        description=raw.get("description") or "",
        server_name=raw.get("deviceName") or "-",
        model=raw.get("model") or "-",
        location=raw.get("location") or "-",
        serial=raw.get("serial") or "-",
    )


def _user_log_fields(raw: dict[str, Any]) -> dict[str, Any]:
    """Shared level/timestamp/username/description fields of connection and system logs."""
    return {
        "level": _LOG_LEVEL_CODEC.decode(raw.get("level")),
        "timestamp": _parse_ts(raw.get("timestamp") or 0),
        "username": raw.get("username") or "",
        "description": raw.get("description") or "",
    }
