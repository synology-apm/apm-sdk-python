"""What the tools share: list and get results, parameter types and parsing, id lookups."""
from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from enum import Enum
from typing import Annotated, Any, TypeVar

from pydantic import BeforeValidator, Field

from synology_apm.mcp._errors import InvalidArgumentError
from synology_apm.mcp._errors import ToolResult as ToolResult
from synology_apm.sdk import (
    APMClient,
    ExchangeExportCollection,
    GroupExportCollection,
    M365ExportActivity,
    M365Workload,
    ProtectionPlan,
    ResourceNotFoundError,
    RetirementPlan,
)

_T = TypeVar("_T")
_U = TypeVar("_U")
_EnumT = TypeVar("_EnumT", bound=Enum)

# End of every list tool's description=. Which one applies depends on whether the wrapped SDK
# method reports a total (see its docstring).
LIST_RESULT_SUFFIX = (
    "Returns {items, total, truncated?} (truncated appears only when more results exist beyond this page)."
)
LIST_RESULT_SUFFIX_UNRELIABLE_TOTAL = (
    "Returns {items, total, truncated?} (total is always null because no accurate count is available; "
    "truncated indicates more results may exist beyond this page)."
)


def to_enum_list(cls: type[_EnumT], values: Sequence[str] | None) -> list[_EnumT] | None:
    """Convert an optional list of raw strings to a list of enum members, or None if empty/omitted."""
    return [cls(v) for v in values] if values else None


def is_given(value: object) -> bool:
    """Whether an optional argument carries a value: it is not None, an empty string or an empty list.

    False and 0 are values. A tool whose parameter defaults to one of them cannot tell the default
    from the same value passed explicitly, and decides itself what that means.
    """
    return value is not None and value != "" and value != []


def coerce_json_encoded_list(value: object) -> object:
    """Parse a JSON-encoded array string back into a list before validation.

    Some MCP clients encode list-typed tool arguments as a JSON string (e.g.
    '["vm","fs"]') instead of a native JSON array, which FastMCP does not undo for tools.
    Any other value passes through unchanged, so that pydantic reports the real error.
    """
    if not isinstance(value, str):
        return value
    try:
        parsed = json.loads(value)
    except ValueError:
        return value
    return parsed if isinstance(parsed, list) else value


JSON_LIST_VALIDATOR = BeforeValidator(coerce_json_encoded_list)


_TIME_FORMAT = (
    "an ISO 8601 date or date and time, e.g. 2026-07-14T02:00:00+08:00. Without a UTC offset it is read as UTC."
)
SinceParam = Annotated[str | None, Field(description=f"Start of the time window: {_TIME_FORMAT}")]
UntilParam = Annotated[str | None, Field(description=f"End of the time window: {_TIME_FORMAT}")]


LimitParam = Annotated[int, Field(ge=1)]
OffsetParam = Annotated[int, Field(ge=0)]


ServerIdParam = Annotated[str, Field(description="The backup_server_id of a server in list_backup_servers.")]


async def list_result(
    coro: Awaitable[tuple[list[_T], int | None]],
    serializer: Callable[[_T], dict[str, Any]],
    *,
    limit: int | None = None,
    offset: int = 0,
) -> dict[str, Any]:
    """Await a paginated list coroutine and return {items, total, truncated?}.

    truncated is present, and true, only when more results exist beyond this page. Without a
    total from the endpoint, a full page (len(items) == limit) counts as such.
    """
    items, total = await coro
    result: dict[str, Any] = {"items": [serializer(x) for x in items], "total": total}
    if total is not None:
        if offset + len(items) < total:
            result["truncated"] = True
    elif limit is not None and len(items) == limit:
        result["truncated"] = True
    return result


async def get_result(coro: Awaitable[_T], serializer: Callable[[_T], dict[str, Any]]) -> dict[str, Any]:
    """Await a single-item coroutine and serialize its result."""
    return serializer(await coro)


def parse_dt_optional(s: str | None, argument: str) -> datetime | None:
    """Parse the ISO 8601 datetime string passed as `argument`, or return None if it is empty/None.

    A value without a UTC offset is read as UTC, whatever the time zone of the server's machine.
    """
    if not s:
        return None
    try:
        parsed = datetime.fromisoformat(s)
    except ValueError:
        raise InvalidArgumentError(argument, f"{argument} is not an ISO 8601 date and time: {s!r}.") from None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


@asynccontextmanager
async def unknown_owner_named(lookup: Callable[[], Awaitable[object]]) -> AsyncIterator[None]:
    """Let a not-found error of the block name the tenant or domain, if that is what does not exist.

    lookup() fetches the tenant or domain the block works on. Its own not-found error replaces the
    block's; whatever else it does, the block's error stays.
    """
    try:
        yield
    except ResourceNotFoundError as exc:
        try:
            await lookup()
        except ResourceNotFoundError as unknown_owner:
            raise unknown_owner from exc
        except Exception:  # noqa: BLE001 -- the lookup only explains the error at hand, which is raised instead
            raise exc from None
        raise


async def resolve_export_activity(
    collection: ExchangeExportCollection | GroupExportCollection,
    workload: M365Workload,
    activity_id: str,
) -> M365ExportActivity:
    """Resolve an M365 export activity by ID from the workload's export activity list."""
    offset = 0
    while True:
        activities, total = await collection.list(workload, offset=offset)
        activity = next((a for a in activities if a.activity_id == activity_id), None)
        if activity is not None:
            return activity
        offset += len(activities)
        if not activities or (total is not None and offset >= total):
            break
    raise ResourceNotFoundError(
        f"Export activity {activity_id!r} not found for this workload.",
        resource_type="M365ExportActivity",
        resource_id=activity_id,
    )


_MAX_LOOKUPS = 8


async def map_bounded(func: Callable[[_T], Awaitable[_U]], items: Sequence[_T]) -> list[_U]:
    """Await func(item) for every item, a few at a time; return the results in input order.

    The first failure is raised at once and ends the work: no further call is started, and the
    calls in flight are cancelled.
    """
    results: dict[int, _U] = {}
    remaining = iter(enumerate(items))

    async def work() -> None:
        for index, item in remaining:
            results[index] = await func(item)

    workers = [asyncio.create_task(work()) for _ in range(min(_MAX_LOOKUPS, len(items)))]
    try:
        await asyncio.gather(*workers)
    finally:
        for worker in workers:
            worker.cancel()
    return [results[index] for index in range(len(items))]


async def _resolve_one_plan(apm: APMClient, plan_id: str) -> ProtectionPlan | RetirementPlan:
    """Look up a plan id as a protection plan first, falling back to a retirement plan."""
    try:
        return await apm.plans.get(plan_id)
    except ResourceNotFoundError:
        return await apm.retirement_plans.get(plan_id)


async def resolve_plan_filter(
    apm: APMClient,
    plan_ids: list[str] | None,
) -> list[ProtectionPlan | RetirementPlan] | None:
    """Resolve a list of plan ids to protection/retirement plan objects, a few at a time.

    Workload list() filters accept either kind of plan.
    """
    if not plan_ids:
        return None
    ids = [plan_id for plan_id in plan_ids if plan_id]
    return await map_bounded(lambda plan_id: _resolve_one_plan(apm, plan_id), ids)
