"""Protection Plan collections: ProtectionPlanCollection / MachinePlanCollection /
M365PlanCollection / GWSPlanCollection.

Request-body construction lives in _protection_plan_builders.py; response parsing
and the enum codecs live in _protection_plan_parsers.py.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar

from .._transport import WebAPISession
from ..enums import WorkloadCategory
from ..models.list_result import ListResult
from ..models.location import LocationInfo
from ..models.protection_plan import (
    GWSPlanCreateRequest,
    M365PlanCreateRequest,
    MachinePlanCreateRequest,
    ProtectionPlan,
)
from ._locations import _build_remote_location_cache
from ._pagination import _paginate
from ._plan_common import _BasePlanCollection, _PlanSpec
from ._protection_plan_builders import _build_device_body, _build_gws_body, _build_m365_body
from ._protection_plan_parsers import _SERVICE_TYPE_CODEC, _parse_plan

_DEST_TYPE_APPLIANCE = "APPLIANCE"
_BACKUP_SERVER_PAGE_SIZE = 3000


# ── Destination lookup helpers ─────────────────────────────────────────────


async def _build_location_cache(
    session: WebAPISession,
    plans_raw: list[dict[str, Any]],
) -> dict[str, LocationInfo]:
    """Collect enabled copy destinations from raw plan list data and return {dest_key: LocationInfo}."""
    destination_types: dict[str, str] = {}
    for p in plans_raw:
        bc = (p.get("spec") or {}).get("backupCopy") or {}
        if bc.get("enabled") and bc.get("destination"):
            destination_types.setdefault(bc["destination"], bc.get("destinationType") or _DEST_TYPE_APPLIANCE)
    appliance_namespaces = {d for d, dest_type in destination_types.items() if dest_type == _DEST_TYPE_APPLIANCE}
    remote_ids = [d for d in destination_types if d not in appliance_namespaces]

    cache: dict[str, LocationInfo] = {}

    if appliance_namespaces:
        async def fetch_servers(offset: int, limit: int) -> tuple[list[dict[str, Any]], int | None]:
            raw = await session.get("/api/v1/infra/backup_server", params={"limit": limit, "offset": offset})
            return raw.get("backupServers") or [], raw.get("total")

        async for s in _paginate(fetch_servers, page_size=_BACKUP_SERVER_PAGE_SIZE):
            ns = s.get("namespace") or ""
            if ns not in appliance_namespaces:
                continue
            name = (s.get("status") or {}).get("hostName") or ""
            if name:
                cache[ns] = LocationInfo(
                    is_remote_storage=False,
                    identifier=ns,
                    name=name,
                    endpoint=(s.get("spec") or {}).get("addr") or "",
                    vault=None,
                )

    cache.update(await _build_remote_location_cache(session, remote_ids))

    return cache


# ── What the collections do differently ────────────────────────────────────


_RequestT = TypeVar("_RequestT", bound=MachinePlanCreateRequest | M365PlanCreateRequest | GWSPlanCreateRequest)


def _build_any_body(request: MachinePlanCreateRequest | M365PlanCreateRequest | GWSPlanCreateRequest) -> dict[str, Any]:
    """Build the request body of whichever category the request is for."""
    if isinstance(request, MachinePlanCreateRequest):
        return _build_device_body(request)
    if isinstance(request, M365PlanCreateRequest):
        return _build_m365_body(request)
    if isinstance(request, GWSPlanCreateRequest):
        return _build_gws_body(request)
    raise TypeError(
        "A protection plan request must be a MachinePlanCreateRequest, M365PlanCreateRequest or "
        f"GWSPlanCreateRequest, not {type(request).__name__}."
    )


def _plan_spec(
    service_type: str | tuple[str, ...], build_body: Callable[[_RequestT], dict[str, Any]]
) -> _PlanSpec[ProtectionPlan, _RequestT]:
    """The spec of the plans of some categories. service_type limits listings and name lookups;
    get() and delete() take a plan of any category."""
    return _PlanSpec(
        resource_type="ProtectionPlan",
        path_segment="backup_plan",
        plan_type=ProtectionPlan,
        not_found_code=4001,
        in_use_flags={4019: "has_workloads", 4017: "has_server_template"},
        in_use_reason="plan is still in use.",
        build_body=build_body,
        parse=_parse_plan,
        resolve_locations=_build_location_cache,
        service_type=service_type,
        wrapped_in_plan=True,
    )


# ── ProtectionPlanCollection ─────────────────────────────────────────────


class ProtectionPlanCollection(
    _BasePlanCollection[ProtectionPlan, MachinePlanCreateRequest | M365PlanCreateRequest | GWSPlanCreateRequest]
):
    """Cross-domain collection for querying Protection Plans across all categories.

    Accessed via APMClient.plans; should not be instantiated directly.
    To change the plan assigned to a specific workload, use that workload category's own
    change_plan() instead: APMClient.machine.workloads.change_plan(),
    APMClient.m365.workloads.change_plan(), or APMClient.gws.workloads.change_plan().
    """

    _spec = _plan_spec(tuple(_SERVICE_TYPE_CODEC.table), _build_any_body)

    async def list(
        self,
        category: WorkloadCategory | None = None,
        keyword: str | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> ListResult[ProtectionPlan]:
        """List Protection Plans; supports cross-category queries.

        Args:
            category: WorkloadCategory filter; None (default) lists all categories.
            keyword:  Name keyword search.
            limit:    Maximum number of records to return (default 500).
            offset:   Pagination start offset (default 0).

        Returns:
            (list of ProtectionPlan, total count matching the filter)
        """
        service_type = None if category is None else _SERVICE_TYPE_CODEC.encode(category)
        return await self._list(keyword, limit, offset, service_type=service_type)

    async def get(self, plan_id: str) -> ProtectionPlan:
        """Fetch a Protection Plan by UUID (category-agnostic).

        Args:
            plan_id: Plan UUID.

        Raises:
            ResourceNotFoundError: The specified plan_id does not exist.
        """
        return await self._get(plan_id)

    async def get_by_name(self, name: str) -> ProtectionPlan:
        """Fetch a Protection Plan by name (cross-category search).

        Args:
            name: Plan name (exact match, case-insensitive).

        Raises:
            ResourceNotFoundError: The specified plan does not exist.
        """
        return await self._get_by_name(name)

    async def create(
        self,
        request: MachinePlanCreateRequest | M365PlanCreateRequest | GWSPlanCreateRequest,
    ) -> ProtectionPlan:
        """Create a Protection Plan (Machine, M365, or GWS), dispatching by request type.

        Args:
            request: MachinePlanCreateRequest, M365PlanCreateRequest, or GWSPlanCreateRequest.

        Returns:
            The created plan with all fields populated.

        Raises:
            TypeError: request is none of these classes; nothing is sent.
            PlanNameConflictError: A plan with this name already exists.
        """
        return await self._create(request)

    async def delete(self, plan: ProtectionPlan | str) -> None:
        """Delete a Protection Plan by plan object or UUID.

        Deleting a plan that does not exist is a no-op (the operation succeeds silently).

        Args:
            plan: ProtectionPlan object or plan UUID string.

        Raises:
            PlanInUseError: The plan is still assigned to workloads or used as a server template.
        """
        await self._delete(plan)


# ── MachinePlanCollection ─────────────────────────────────────────────────


class MachinePlanCollection(_BasePlanCollection[ProtectionPlan, MachinePlanCreateRequest]):
    """Collection interface for managing device backup plans (Machine Protection Plans).

    Accessed via APMClient.machine.plans; should not be instantiated directly.
    Handles only category=MACHINE plans; for other categories use the corresponding domain collection.
    """

    _spec = _plan_spec(_SERVICE_TYPE_CODEC.encode(WorkloadCategory.MACHINE), _build_device_body)

    async def create(self, request: MachinePlanCreateRequest) -> ProtectionPlan:
        """Create a Machine (DEVICE) Protection Plan.

        Args:
            request: Plan creation parameters.

        Returns:
            The created plan with all config fields populated.

        Raises:
            PlanNameConflictError: A plan with this name already exists.
        """
        return await self._create(request)

    async def update(self, plan_id: str, request: MachinePlanCreateRequest) -> ProtectionPlan:
        """Update an existing Machine Protection Plan.

        Args:
            plan_id: UUID of the plan to update.
            request: New plan configuration.

        Returns:
            The updated plan with all config fields populated.

        Raises:
            PlanNameConflictError: The new name is already taken by another plan.
        """
        return await self._update(plan_id, request)

    async def delete(self, plan: ProtectionPlan | str) -> None:
        """Delete a Protection Plan by plan object or UUID.

        Deleting a plan that does not exist is a no-op (the operation succeeds silently).

        Args:
            plan: ProtectionPlan object or plan UUID string.

        Raises:
            PlanInUseError: The plan is still assigned to workloads or used as a server template.
        """
        await self._delete(plan)

    async def get(self, plan_id: str) -> ProtectionPlan:
        """Fetch a Protection Plan by UUID.

        Args:
            plan_id: Plan UUID.

        Raises:
            ResourceNotFoundError: No matching plan found.
        """
        return await self._get(plan_id)

    async def get_by_name(self, name: str) -> ProtectionPlan:
        """Fetch a Protection Plan by name.

        Args:
            name: Plan name (exact match, case-insensitive).

        Raises:
            ResourceNotFoundError: Plan not found.
        """
        return await self._get_by_name(name)

    async def list(
        self,
        keyword: str | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> ListResult[ProtectionPlan]:
        """List Protection Plans.

        Args:
            keyword: Name fuzzy search. None = no filter.
            limit:   Maximum records to return (default 500).
            offset:  Pagination start offset (default 0).

        Returns:
            (list of ProtectionPlan, total count matching the filter)
        """
        return await self._list(keyword, limit, offset)


# ── M365PlanCollection ────────────────────────────────────────────────────


class M365PlanCollection(_BasePlanCollection[ProtectionPlan, M365PlanCreateRequest]):
    """Collection interface for managing M365 backup plans.

    Accessed via APMClient.m365.plans; should not be instantiated directly.
    """

    _spec = _plan_spec(_SERVICE_TYPE_CODEC.encode(WorkloadCategory.M365), _build_m365_body)

    async def create(self, request: M365PlanCreateRequest) -> ProtectionPlan:
        """Create an M365 Protection Plan.

        Args:
            request: Plan creation parameters.

        Returns:
            The created plan with all fields populated.

        Raises:
            PlanNameConflictError: A plan with this name already exists.
        """
        return await self._create(request)

    async def update(self, plan_id: str, request: M365PlanCreateRequest) -> ProtectionPlan:
        """Update an existing M365 Protection Plan.

        Args:
            plan_id: UUID of the plan to update.
            request: New plan configuration.

        Returns:
            The updated plan with all fields populated.

        Raises:
            PlanNameConflictError: The new name is already taken by another plan.
        """
        return await self._update(plan_id, request)

    async def delete(self, plan: ProtectionPlan | str) -> None:
        """Delete a Protection Plan by plan object or UUID.

        Deleting a plan that does not exist is a no-op (the operation succeeds silently).

        Args:
            plan: ProtectionPlan object or plan UUID string.

        Raises:
            PlanInUseError: The plan is still assigned to workloads or used as a server template.
        """
        await self._delete(plan)

    async def get(self, plan_id: str) -> ProtectionPlan:
        """Fetch a Protection Plan by UUID.

        Args:
            plan_id: Plan UUID.

        Raises:
            ResourceNotFoundError: No matching plan found.
        """
        return await self._get(plan_id)

    async def get_by_name(self, name: str) -> ProtectionPlan:
        """Fetch a Protection Plan by name.

        Args:
            name: Plan name (exact match, case-insensitive).

        Raises:
            ResourceNotFoundError: Plan not found.
        """
        return await self._get_by_name(name)

    async def list(
        self,
        keyword: str | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> ListResult[ProtectionPlan]:
        """List Protection Plans.

        Args:
            keyword: Name fuzzy search. None = no filter.
            limit:   Maximum records to return (default 500).
            offset:  Pagination start offset (default 0).

        Returns:
            (list of ProtectionPlan, total count matching the filter)
        """
        return await self._list(keyword, limit, offset)


# ── GWSPlanCollection ─────────────────────────────────────────────────────


class GWSPlanCollection(_BasePlanCollection[ProtectionPlan, GWSPlanCreateRequest]):
    """Collection interface for managing GWS backup plans.

    Accessed via APMClient.gws.plans; should not be instantiated directly.
    """

    _spec = _plan_spec(_SERVICE_TYPE_CODEC.encode(WorkloadCategory.GWS), _build_gws_body)

    async def create(self, request: GWSPlanCreateRequest) -> ProtectionPlan:
        """Create a GWS Protection Plan.

        Args:
            request: Plan creation parameters.

        Returns:
            The created plan with all fields populated.

        Raises:
            PlanNameConflictError: A plan with this name already exists.
        """
        return await self._create(request)

    async def update(self, plan_id: str, request: GWSPlanCreateRequest) -> ProtectionPlan:
        """Update an existing GWS Protection Plan.

        Args:
            plan_id: UUID of the plan to update.
            request: New plan configuration.

        Returns:
            The updated plan with all fields populated.

        Raises:
            PlanNameConflictError: The new name is already taken by another plan.
        """
        return await self._update(plan_id, request)

    async def delete(self, plan: ProtectionPlan | str) -> None:
        """Delete a Protection Plan by plan object or UUID.

        Deleting a plan that does not exist is a no-op (the operation succeeds silently).

        Args:
            plan: ProtectionPlan object or plan UUID string.

        Raises:
            PlanInUseError: The plan is still assigned to workloads or used as a server template.
        """
        await self._delete(plan)

    async def get(self, plan_id: str) -> ProtectionPlan:
        """Fetch a Protection Plan by UUID.

        Args:
            plan_id: Plan UUID.

        Raises:
            ResourceNotFoundError: No matching plan found.
        """
        return await self._get(plan_id)

    async def get_by_name(self, name: str) -> ProtectionPlan:
        """Fetch a Protection Plan by name.

        Args:
            name: Plan name (exact match, case-insensitive).

        Raises:
            ResourceNotFoundError: Plan not found.
        """
        return await self._get_by_name(name)

    async def list(
        self,
        keyword: str | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> ListResult[ProtectionPlan]:
        """List Protection Plans.

        Args:
            keyword: Name fuzzy search. None = no filter.
            limit:   Maximum records to return (default 500).
            offset:  Pagination start offset (default 0).

        Returns:
            (list of ProtectionPlan, total count matching the filter)
        """
        return await self._list(keyword, limit, offset)