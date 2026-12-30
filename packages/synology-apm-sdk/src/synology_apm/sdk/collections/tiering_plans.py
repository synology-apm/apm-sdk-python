"""TieringPlanCollection — collection interface for tiering plans."""
from __future__ import annotations

from datetime import time
from typing import Any

from .._transport import WebAPISession
from ..exceptions import ResourceNotFoundError
from ..models.list_result import ListResult
from ..models.location import LocationInfo
from ..models.tiering_plan import TieringPlan, TieringPlanCreateRequest
from ._concurrency import _map_concurrently
from ._copy_status import _parse_tiering_status
from ._fields import _seg
from ._locations import _DESTINATION_TYPE_CODEC, _build_remote_location_cache
from ._plan_common import _BasePlanCollection, _PlanSpec


def _build_tiering_body(request: TieringPlanCreateRequest) -> dict[str, Any]:
    if request.destination.storage_type not in _DESTINATION_TYPE_CODEC:
        raise ValueError(
            f"Unsupported RemoteStorage type {request.destination.storage_type!r}."
        )
    t = request.daily_check_time
    return {
        "plan": {
            "name": request.name,
            "description": request.description,
            "destinationType": _DESTINATION_TYPE_CODEC.encode(request.destination.storage_type),
            "destination": request.destination.storage_id,
            "schedule": {
                "scheduleType": "SCHEDULE",
                "repeatType": "DAILY",
                "runHour": t.hour,
                "runMin": t.minute,
            },
            "tieringAfterDays": request.tiering_after_days,
        },
        "runScheduleByControllerTime": request.run_schedule_by_controller_time,
    }


async def _build_destination_cache(
    session: WebAPISession,
    plans_raw: list[dict[str, Any]],
) -> dict[str, LocationInfo]:
    """Collect unique destination IDs from a plan list and resolve them concurrently."""
    dest_ids = ((p.get("spec") or {}).get("destination") for p in plans_raw)
    unique = list(dict.fromkeys(dest_id for dest_id in dest_ids if dest_id))
    return await _build_remote_location_cache(session, unique)


async def _get_plans_bulk(
    session: WebAPISession,
    plan_ids: list[str],
) -> dict[str, TieringPlan]:
    """Fetch multiple tiering plans concurrently, resolving all destinations in one batch.

    Used by BackupServerCollection to resolve per-server tiering plan references
    without the per-plan sequential destination fetch of get(). Plans that no
    longer exist (dangling references) are omitted; any other fetch failure
    propagates.
    """
    async def fetch_raw(pid: str) -> dict[str, Any] | None:
        try:
            raw: dict[str, Any] = await session.get(f"/api/v1/plan/tiering_plan/{_seg(pid)}")
            return raw
        except ResourceNotFoundError:
            return None

    raws = await _map_concurrently(fetch_raw, plan_ids)
    plan_raws = [(pid, raw) for pid, raw in zip(plan_ids, raws, strict=True) if raw is not None]
    dest_cache = await _build_destination_cache(session, [raw for _, raw in plan_raws])
    return {pid: _parse_tiering_plan(raw, dest_cache) for pid, raw in plan_raws}


def _parse_tiering_plan(raw: dict[str, Any], dest_cache: dict[str, LocationInfo]) -> TieringPlan:
    """Convert a tiering plan API response object to the SDK TieringPlan model."""
    spec: dict[str, Any] = raw.get("spec") or {}
    tiering_info: dict[str, Any] = raw.get("tieringInfo") or {}
    schedule: dict[str, Any] = spec.get("schedule") or {}
    dest_id = spec.get("destination") or ""
    return TieringPlan(
        plan_id=raw["id"],
        name=spec.get("name") or "",
        description=spec.get("description") or "",
        tiering_after_days=spec.get("tieringAfterDays") or 0,
        daily_check_time=time(schedule.get("runHour") or 0, schedule.get("runMin") or 0),
        destination=dest_cache.get(dest_id),
        server_count=tiering_info.get("protectedServerCount") or 0,
        tiering_status=_parse_tiering_status(tiering_info),
        run_schedule_by_controller_time=spec.get("controllerUtcOffset") is not None,
    )


_SPEC = _PlanSpec(
    resource_type="TieringPlan",
    path_segment="tiering_plan",
    plan_type=TieringPlan,
    not_found_code=4003,
    in_use_flags={4029: "has_backup_servers"},
    in_use_reason="backup servers are assigned to this plan.",
    build_body=_build_tiering_body,
    parse=_parse_tiering_plan,
    resolve_locations=_build_destination_cache,
)


class TieringPlanCollection(_BasePlanCollection[TieringPlan, TieringPlanCreateRequest]):
    """Collection interface for managing tiering plans.

    Accessed via APMClient.tiering_plans; should not be instantiated directly.
    Tiering plans move backup versions to a remote storage destination after a
    configurable number of days.
    """

    _spec = _SPEC

    async def list(
        self,
        keyword: str | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> ListResult[TieringPlan]:
        """List all Tiering Plans.

        Args:
            keyword: Name keyword search. None = no filter.
            limit:   Maximum records to return (default 500).
            offset:  Pagination start offset (default 0).

        Returns:
            (list of TieringPlan, total count matching the filter)
        """
        return await self._list(keyword, limit, offset)

    async def get(self, plan_id: str) -> TieringPlan:
        """Fetch a Tiering Plan by UUID.

        Args:
            plan_id: Plan UUID.

        Raises:
            ResourceNotFoundError: No matching plan found.
        """
        return await self._get(plan_id)

    async def get_by_name(self, name: str) -> TieringPlan:
        """Fetch a Tiering Plan by name.

        Args:
            name: Plan name (exact match, case-insensitive).

        Raises:
            ResourceNotFoundError: Plan not found.
        """
        return await self._get_by_name(name)

    async def create(self, request: TieringPlanCreateRequest) -> TieringPlan:
        """Create a Tiering Plan.

        Args:
            request: Plan creation parameters (destination must be from apm.remote_storages).

        Returns:
            The created plan with destination resolved.

        Raises:
            PlanNameConflictError: A plan with this name already exists.
        """
        return await self._create(request)

    async def update(self, plan_id: str, request: TieringPlanCreateRequest) -> TieringPlan:
        """Update an existing Tiering Plan.

        Args:
            plan_id: UUID of the plan to update.
            request: New plan configuration.

        Returns:
            The updated plan with destination resolved.

        Raises:
            PlanNameConflictError: The new name is already taken by another plan.
        """
        return await self._update(plan_id, request)

    async def delete(self, plan: TieringPlan | str) -> None:
        """Delete a Tiering Plan by plan object or UUID.

        Deleting a plan that does not exist is a no-op (the operation succeeds silently).

        Args:
            plan: TieringPlan object or plan UUID string.

        Raises:
            PlanInUseError: Backup servers are assigned to this plan.
        """
        await self._delete(plan)
