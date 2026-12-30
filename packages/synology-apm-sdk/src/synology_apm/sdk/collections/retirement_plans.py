"""RetirementPlanCollection — collection interface for retirement plans."""
from __future__ import annotations

from typing import Any

from ..models.list_result import ListResult
from ..models.retirement_plan import RetirementPlan, RetirementPlanCreateRequest, RetirementRetentionPolicy
from ._plan_common import _BasePlanCollection, _PlanSpec


def _build_retirement_body(request: RetirementPlanCreateRequest) -> dict[str, Any]:
    if request.retention_days is None:
        retention: dict[str, Any] = {
            "keepAll": True,
            "keepVersions": 0,
            "keepDays": 0,
            "gfsDays": 0, "gfsWeeks": 0, "gfsMonths": 0, "gfsYears": 0,
        }
    else:
        retention = {
            "keepAll": False,
            "keepVersions": 1 if request.keep_latest_version else 0,
            "keepDays": request.retention_days,
            "gfsDays": 0, "gfsWeeks": 0, "gfsMonths": 0, "gfsYears": 0,
        }
    return {
        "plan": {
            "name": request.name,
            "description": request.description,
            "retention": retention,
        },
        "runScheduleByControllerTime": request.run_schedule_by_controller_time,
    }


def _parse_retirement_retention(raw: dict[str, Any]) -> RetirementRetentionPolicy:
    """Convert an API retention object to a RetirementRetentionPolicy.

    keepDays  → days (0 converted to None per SDK convention)
    keepVersions > 0 → keep_latest_version=True (boolean flag; value is irrelevant)
    keepAll is not handled separately: when keepAll=True the API returns keepDays=0 and
    keepVersions=0, which maps naturally to days=None, keep_latest_version=False.
    """
    keep_days = raw.get("keepDays") or 0
    return RetirementRetentionPolicy(
        days=keep_days if keep_days > 0 else None,
        keep_latest_version=(raw.get("keepVersions") or 0) > 0,
    )


def _parse_retirement_plan(raw: dict[str, Any]) -> RetirementPlan:
    """Convert an archive plan object from an API response to the RetirementPlan model."""
    spec: dict[str, Any] = raw.get("spec") or {}
    return RetirementPlan(
        plan_id=raw["id"],
        name=spec.get("name") or "",
        description=spec.get("description") or "",
        retention=_parse_retirement_retention(spec.get("retention") or {}),
        workload_count=raw.get("workloadCount") or 0,
        run_schedule_by_controller_time=spec.get("controllerUtcOffset") is not None,
    )


_SPEC = _PlanSpec(
    resource_type="RetirementPlan",
    path_segment="archive_plan",
    plan_type=RetirementPlan,
    not_found_code=4002,
    in_use_flags={4019: "has_workloads"},
    in_use_reason="plan is still in use.",
    build_body=_build_retirement_body,
    parse=lambda raw, _locations: _parse_retirement_plan(raw),
)


class RetirementPlanCollection(_BasePlanCollection[RetirementPlan, RetirementPlanCreateRequest]):
    """Collection interface for managing retirement plans.

    Accessed via APMClient.retirement_plans; should not be instantiated directly.
    Retirement plans are category-agnostic and apply across all workload categories.
    """

    _spec = _SPEC

    async def list(
        self,
        keyword: str | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> ListResult[RetirementPlan]:
        """List all Retirement Plans.

        Args:
            keyword: Name keyword search. None = no filter.
            limit:   Maximum records to return (default 500).
            offset:  Pagination start offset (default 0).

        Returns:
            ListResult of (list of RetirementPlan, total count matching the filter)
        """
        return await self._list(keyword, limit, offset)

    async def get(self, plan_id: str) -> RetirementPlan:
        """Fetch a Retirement Plan by UUID.

        Args:
            plan_id: Plan UUID.

        Raises:
            ResourceNotFoundError: No matching plan found.
        """
        return await self._get(plan_id)

    async def get_by_name(self, name: str) -> RetirementPlan:
        """Fetch a Retirement Plan by name.

        Args:
            name: Plan name (exact match, case-insensitive).

        Raises:
            ResourceNotFoundError: Plan not found.
        """
        return await self._get_by_name(name)

    async def create(self, request: RetirementPlanCreateRequest) -> RetirementPlan:
        """Create a Retirement Plan.

        Args:
            request: Plan creation parameters.

        Returns:
            The created plan.

        Raises:
            PlanNameConflictError: A plan with this name already exists.
        """
        return await self._create(request)

    async def update(self, plan_id: str, request: RetirementPlanCreateRequest) -> RetirementPlan:
        """Update an existing Retirement Plan.

        Args:
            plan_id: UUID of the plan to update.
            request: New plan configuration.

        Returns:
            The updated plan.

        Raises:
            PlanNameConflictError: The new name is already taken by another plan.
        """
        return await self._update(plan_id, request)

    async def delete(self, plan: RetirementPlan | str) -> None:
        """Delete a Retirement Plan by plan object or UUID.

        Deleting a plan that does not exist is a no-op (the operation succeeds silently).

        Args:
            plan: RetirementPlan object or plan UUID string.

        Raises:
            PlanInUseError: The plan is still assigned to workloads.
        """
        await self._delete(plan)
