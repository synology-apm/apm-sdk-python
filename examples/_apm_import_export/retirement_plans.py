"""Retirement plans."""
from __future__ import annotations

import sys
from typing import Any

from _common import paginate

from synology_apm.sdk import APMClient, RetirementPlan, RetirementPlanCreateRequest

from .document import Section, write_commented_entries
from .kind import ExportContext, ImportContext
from .plans import PlanEntry, PlanKind

_DESCRIPTION = (
    "Retirement plans — compliance / regulatory retention for decommissioned workloads.",
    "  name_or_id                      — plan display name or UUID.",
    "                                      If a UUID is given, only an exact UUID match is used;",
    "                                      UUID not found on this server is an error.",
    "                                      If a display name is given, a case-insensitive name match",
    "                                      is used; no match triggers plan creation.",
    "  description                     — optional description.",
    "  retention_days                  — days to retain data; null to retain indefinitely.",
    "  keep_latest_version             — true to always keep at least one version.",
    "  run_schedule_by_controller_time — true to use the management server's local clock.",
)


def serialize_retirement_plan(plan: RetirementPlan) -> dict[str, Any]:
    return {
        "_comment": f"name_or_id: {plan.plan_id}",
        "name_or_id": plan.name,
        "description": plan.description,
        "retention_days": plan.retention.days if plan.retention is not None else None,
        "keep_latest_version": plan.retention.keep_latest_version if plan.retention is not None else True,
        "run_schedule_by_controller_time": plan.run_schedule_by_controller_time,
    }


def parse_retirement_request(d: dict[str, Any]) -> RetirementPlanCreateRequest:
    raw_days = d.get("retention_days")
    return RetirementPlanCreateRequest(
        name=str(d.get("name_or_id") or d.get("name", "")),
        retention_days=int(raw_days) if raw_days is not None else None,
        description=str(d.get("description", "")),
        keep_latest_version=bool(d.get("keep_latest_version", True)),
        run_schedule_by_controller_time=bool(d.get("run_schedule_by_controller_time", False)),
    )


class RetirementPlans(PlanKind):
    option = "retirement-plan"
    section = "retirement_plans"
    uuid_noun = "retirement-plan"

    def __init__(self) -> None:
        super().__init__()
        self._plans: list[RetirementPlan] = []

    async def fetch(self, ctx: ExportContext) -> None:
        self._plans, _ = await paginate(
            lambda limit, offset: ctx.apm.retirement_plans.list(limit=limit, offset=offset)
        )
        print(f"  Retirement plans: {len(self._plans)} found.", file=sys.stderr)

    async def export(self, ctx: ExportContext) -> list[Section]:
        return [Section(
            name=self.section,
            description=_DESCRIPTION,
            entries=[serialize_retirement_plan(plan) for plan in self._plans],
            counted_as="retirement",
            write=write_commented_entries,
        )]

    def parse_request(self, ctx: ImportContext, raw: dict[str, Any]) -> Any:
        return parse_retirement_request(raw)

    def collection(self, apm: APMClient, entry: PlanEntry) -> Any:
        return apm.retirement_plans
