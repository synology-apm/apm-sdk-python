"""Tiering plans."""
from __future__ import annotations

import sys
from datetime import time
from typing import Any

from _common import paginate

from synology_apm.sdk import APMClient, RemoteStorage, TieringPlan, TieringPlanCreateRequest

from .document import Section, write_commented_entries
from .kind import ExportContext, ImportContext
from .plans import PlanEntry, PlanKind, StorageNotFoundError, format_time, parse_time

_DESCRIPTION = (
    "Tiering plans — move older backup versions to remote storage.",
    "  name_or_id                      — plan display name or UUID.",
    "                                      If a UUID is given, only an exact UUID match is used;",
    "                                      UUID not found on this server is an error.",
    "                                      If a display name is given, a case-insensitive name match",
    "                                      is used; no match triggers plan creation.",
    "  description                     — optional description.",
    "  tiering_after_days              — move versions older than this many days to the destination.",
    "  destination_ref                 — ref_key of the remote storage target (remote_storages above).",
    "                                      Plans with a missing destination are skipped on import.",
    "  daily_check_time                — daily time (HH:MM) to check for versions eligible for tiering.",
    "  run_schedule_by_controller_time — true to use the management server's local clock.",
)


def serialize_tiering_plan(plan: TieringPlan, rs_ref_keys: dict[str, str]) -> dict[str, Any]:
    dest_ref: str | None = None
    if plan.destination is not None:
        dest_ref = rs_ref_keys.get(plan.destination.name, plan.destination.name)
    return {
        "_comment": f"name_or_id: {plan.plan_id}",
        "name_or_id": plan.name,
        "description": plan.description,
        "tiering_after_days": plan.tiering_after_days,
        "destination_ref": dest_ref,
        "daily_check_time": format_time(plan.daily_check_time),
        "run_schedule_by_controller_time": plan.run_schedule_by_controller_time,
    }


def parse_tiering_request(
    d: dict[str, Any],
    remote_storages_by_ref: dict[str, RemoteStorage],
) -> TieringPlanCreateRequest:
    name = str(d.get("name_or_id") or d.get("name", ""))
    dest_ref = str(d.get("destination_ref") or "")
    dest = remote_storages_by_ref.get(dest_ref)
    if dest is None:
        raise StorageNotFoundError(f"destination not found (remote_storage ref={dest_ref!r})", dest_ref)
    check_time = parse_time(d.get("daily_check_time")) or time(20, 0)
    return TieringPlanCreateRequest(
        name=name,
        tiering_after_days=int(d["tiering_after_days"]),
        destination=dest,
        daily_check_time=check_time,
        description=str(d.get("description", "")),
        run_schedule_by_controller_time=bool(d.get("run_schedule_by_controller_time", False)),
    )


class TieringPlans(PlanKind):
    option = "tiering-plan"
    section = "tiering_plans"
    uuid_noun = "tiering-plan"

    def __init__(self) -> None:
        super().__init__()
        self._plans: list[TieringPlan] = []

    async def fetch(self, ctx: ExportContext) -> None:
        self._plans, _ = await paginate(
            lambda limit, offset: ctx.apm.tiering_plans.list(limit=limit, offset=offset)
        )
        print(f"  Tiering plans: {len(self._plans)} found.", file=sys.stderr)

    async def export(self, ctx: ExportContext) -> list[Section]:
        return [Section(
            name=self.section,
            description=_DESCRIPTION,
            entries=[serialize_tiering_plan(plan, ctx.storage_refs) for plan in self._plans],
            counted_as="tiering plan(s)",
            write=write_commented_entries,
        )]

    def parse_request(self, ctx: ImportContext, raw: dict[str, Any]) -> Any:
        return parse_tiering_request(raw, ctx.storages_by_ref)

    def collection(self, apm: APMClient, entry: PlanEntry) -> Any:
        return apm.tiering_plans
