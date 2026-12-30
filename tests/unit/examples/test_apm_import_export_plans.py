"""Unit tests for the plan kinds of examples/apm_import_export.py.

Covers how protection, retirement and tiering plans are imported: which action an entry gets,
waiting for a storage that is still to be created, and what the SDK is called with.
"""
from __future__ import annotations

from datetime import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from _apm_import_export.plans import PlanKind
from _apm_import_export.protection_plans import ProtectionPlans
from _apm_import_export.retirement_plans import RetirementPlans
from _apm_import_export.tiering_plans import TieringPlans, serialize_tiering_plan

from synology_apm.sdk import (
    APMError,
    PlanNameConflictError,
    ResourceNotFoundError,
    RetirementPlan,
    TieringPlan,
    WorkloadCategory,
)
from tests.unit.examples._fixtures import make_fake_apm, make_protection_plan, make_remote_storage
from tests.unit.examples._import_export_kinds import make_import_context, plan_import, run_import_of

_PLAN_UUID = "123e4567-e89b-12d3-a456-426614174001"

_RETIREMENT_PLAN = RetirementPlan(plan_id=_PLAN_UUID, name="Compliance Retention", retention=None)
_TIERING_PLAN = TieringPlan(
    plan_id=_PLAN_UUID,
    name="Tier Old Versions",
    description="",
    tiering_after_days=30,
    daily_check_time=time(20, 0),
    destination=None,
    server_count=0,
    run_schedule_by_controller_time=False,
)


def _protection(**overrides: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "name_or_id": "Daily Backup",
        "type": "machine",
        "retention": {"type": "keep_days", "days": 30},
        "schedule": {"frequency": "daily", "start_time": "02:00", "weekdays": []},
        **overrides,
    }
    return {"protection_plans": [entry]}


def _protection_copied_to(ref: str, frequency: str = "after_backup", **overrides: Any) -> dict[str, Any]:
    return _protection(**overrides, backup_copy={
        "destination_type": "remote_storage",
        "destination_ref": ref,
        "retention": {"type": "keep_days", "days": 7},
        "schedule": {"frequency": frequency, "start_time": None, "weekdays": []},
    })


def _retirement(**overrides: Any) -> dict[str, Any]:
    return {"retirement_plans": [{"name_or_id": "Compliance Retention", "retention_days": 365, **overrides}]}


def _tiering(ref: str = "storage-1", name: str = "Tier Old Versions") -> dict[str, Any]:
    return {"tiering_plans": [{
        "name_or_id": name, "tiering_after_days": 30, "destination_ref": ref, "daily_check_time": "20:00",
    }]}


@pytest.fixture
def apm() -> MagicMock:
    """A target without retirement and tiering plans, whose plan collections accept everything."""
    apm = make_fake_apm()
    not_found = ResourceNotFoundError("not found", resource_type="Plan", resource_id="")
    for collection in (apm.retirement_plans, apm.tiering_plans):
        collection.get = AsyncMock(side_effect=not_found)
        collection.get_by_name = AsyncMock(side_effect=not_found)
    for collection in (
        apm.machine.plans, apm.m365.plans, apm.gws.plans, apm.retirement_plans, apm.tiering_plans,
    ):
        collection.create = AsyncMock()
        collection.update = AsyncMock()
    return apm


# ── Choosing the action ───────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("exists", "on_conflict", "expected"),
    [(False, "skip", "create"), (False, "overwrite", "create"), (True, "skip", "skip"),
     (True, "overwrite", "overwrite")],
)
@pytest.mark.parametrize("kind_class", [ProtectionPlans, RetirementPlans, TieringPlans])
async def test_action_depends_on_what_the_target_has(
    apm: MagicMock, kind_class: type[PlanKind], exists: bool, on_conflict: str, expected: str
) -> None:
    if exists:
        apm.retirement_plans.get_by_name = AsyncMock(return_value=_RETIREMENT_PLAN)
        apm.tiering_plans.get_by_name = AsyncMock(return_value=_TIERING_PLAN)
    ctx = make_import_context(
        {**_protection(), **_retirement(), **_tiering()},
        apm=apm,
        on_conflict=on_conflict,
        storages_by_ref={"storage-1": make_remote_storage()},
        # The name of a protection plan is compared without regard to case.
        plans=[make_protection_plan(plan_id=_PLAN_UUID, name="DAILY BACKUP")] if exists else [],
    )

    assert await plan_import(kind_class(), ctx) == [expected]


async def test_plan_matched_by_name_keeps_the_name_of_the_document(apm: MagicMock) -> None:
    """The names may differ in case; the document's is the one that is sent."""
    ctx = make_import_context(
        _protection(), apm=apm, on_conflict="overwrite",
        plans=[make_protection_plan(plan_id=_PLAN_UUID, name="DAILY BACKUP")],
    )
    kind = ProtectionPlans()

    assert await run_import_of(kind, ctx) == [("overwrite", "ok", "")]

    assert kind.entries[0].resolved_name is None
    plan_id, request = apm.machine.plans.update.await_args.args
    assert (plan_id, request.name) == (_PLAN_UUID, "Daily Backup")


@pytest.mark.parametrize(
    ("kind_class", "data", "plan"),
    [
        (RetirementPlans, _retirement(name_or_id=_PLAN_UUID), _RETIREMENT_PLAN),
        (TieringPlans, _tiering(name=_PLAN_UUID), _TIERING_PLAN),
    ],
    ids=["retirement", "tiering"],
)
async def test_plan_given_by_uuid_is_looked_up_by_id(
    apm: MagicMock, kind_class: type[PlanKind], data: dict[str, Any], plan: RetirementPlan | TieringPlan
) -> None:
    collection = apm.retirement_plans if kind_class is RetirementPlans else apm.tiering_plans
    collection.get = AsyncMock(return_value=plan)
    ctx = make_import_context(data, apm=apm, storages_by_ref={"storage-1": make_remote_storage()})

    assert await plan_import(kind_class(), ctx) == ["skip"]

    collection.get.assert_awaited_once_with(_PLAN_UUID)
    collection.get_by_name.assert_not_awaited()


async def test_unusable_entry_is_an_error_even_if_the_plan_exists(apm: MagicMock) -> None:
    ctx = make_import_context(
        _protection(retention={"type": "forever"}), apm=apm, on_conflict="overwrite",
        plans=[make_protection_plan(plan_id=_PLAN_UUID, name="Daily Backup")],
    )
    kind = ProtectionPlans()

    assert await plan_import(kind, ctx) == ["error"]
    assert kind.errors() == ["  [protection-plan] 'Daily Backup': 'forever' is not a valid RetentionType"]


async def test_retirement_plan_with_invalid_retention_days_is_an_error(apm: MagicMock) -> None:
    kind = RetirementPlans()

    assert await plan_import(kind, make_import_context(_retirement(retention_days="soon"), apm=apm)) == ["error"]
    assert kind.errors() == [
        "  [retirement-plan] 'Compliance Retention': invalid literal for int() with base 10: 'soon'"
    ]


@pytest.mark.parametrize(
    ("declared", "existing"),
    [
        ("m365", WorkloadCategory.MACHINE),
        ("gws", WorkloadCategory.MACHINE),
        ("machine", WorkloadCategory.M365),
        ("machine", WorkloadCategory.GWS),
    ],
)
async def test_plan_of_another_type_is_a_conflict(
    apm: MagicMock, declared: str, existing: WorkloadCategory
) -> None:
    ctx = make_import_context(
        _protection(type=declared), apm=apm,
        plans=[make_protection_plan(plan_id=_PLAN_UUID, name="Daily Backup", category=existing)],
    )
    kind = ProtectionPlans()

    assert await plan_import(kind, ctx) == ["error"]
    assert kind.entries[0].parse_error == (
        f"type conflict: YAML declares type={declared!r} but the existing plan is type={existing.value!r}"
    )


async def test_other_immutability_is_a_conflict(apm: MagicMock) -> None:
    ctx = make_import_context(
        _protection(is_immutable=True), apm=apm,
        plans=[make_protection_plan(plan_id=_PLAN_UUID, name="Daily Backup", is_immutable=False)],
    )
    kind = ProtectionPlans()

    assert await plan_import(kind, ctx) == ["error"]
    assert kind.entries[0].parse_error == (
        "immutability conflict: YAML declares is_immutable=True but the existing plan has is_immutable=False"
    )


@pytest.mark.parametrize(
    ("kind_class", "noun"),
    [
        (ProtectionPlans, "protection plan"),
        (RetirementPlans, "retirement-plan"),
        (TieringPlans, "tiering-plan"),
    ],
    ids=["protection", "retirement", "tiering"],
)
async def test_unknown_uuid_is_an_error(apm: MagicMock, kind_class: type[PlanKind], noun: str) -> None:
    """A UUID never creates a plan, unlike a name."""
    kind = kind_class()
    data = {**_protection(name_or_id=_PLAN_UUID), **_retirement(name_or_id=_PLAN_UUID), **_tiering(name=_PLAN_UUID)}
    ctx = make_import_context(data, apm=apm, storages_by_ref={"storage-1": make_remote_storage()})

    assert await plan_import(kind, ctx) == ["error"]
    assert kind.entries[0].parse_error == f"{noun} UUID {_PLAN_UUID!r} not found on this server"


async def test_failing_lookup_is_an_error_and_warns(
    apm: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    apm.retirement_plans.get_by_name = AsyncMock(side_effect=APMError("server unavailable"))
    kind = RetirementPlans()

    assert await plan_import(kind, make_import_context(_retirement(), apm=apm)) == ["error"]
    assert kind.entries[0].parse_error == "conflict check failed: server unavailable"
    assert "Warning: could not check 'Compliance Retention': server unavailable" in capsys.readouterr().err


# ── Waiting for a storage ─────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("kind_class", "data", "collection"),
    [
        (ProtectionPlans, _protection_copied_to("storage-1"), "machine.plans"),
        (TieringPlans, _tiering("storage-1"), "tiering_plans"),
    ],
    ids=["protection", "tiering"],
)
async def test_plan_waits_for_a_pending_storage(
    apm: MagicMock, kind_class: type[PlanKind], data: dict[str, Any], collection: str
) -> None:
    kind = kind_class()
    ctx = make_import_context(data, apm=apm, pending_storage_refs={"storage-1"})
    assert await plan_import(kind, ctx) == ["create"]

    storage = make_remote_storage(name="DSM-Storage")
    ctx.storages_by_ref["storage-1"] = storage
    await kind.apply(ctx)

    assert [(r.action, r.result) for r in kind.results] == [("create", "ok")]
    plans = apm.machine.plans if collection == "machine.plans" else apm.tiering_plans
    request = plans.create.await_args.args[0]
    destination = request.backup_copy.destination if collection == "machine.plans" else request.destination
    assert destination is storage


@pytest.mark.parametrize(
    ("kind_class", "data", "message"),
    [
        (ProtectionPlans, _protection_copied_to("storage-1"), "backup_copy destination not found"),
        (TieringPlans, _tiering("storage-1"), "destination not found (remote_storage ref='storage-1')"),
    ],
    ids=["protection", "tiering"],
)
@pytest.mark.parametrize(
    ("pending", "planned"), [({"storage-1"}, "create"), (set[str](), "error")], ids=["pending", "missing"],
)
async def test_plan_fails_without_its_storage(
    apm: MagicMock, kind_class: type[PlanKind], data: dict[str, Any], message: str, pending: set[str], planned: str
) -> None:
    """A storage that should have been created but was not is an error too, only later."""
    kind = kind_class()
    ctx = make_import_context(data, apm=apm, pending_storage_refs=pending)

    assert await plan_import(kind, ctx) == [planned]
    await kind.apply(ctx)

    [result] = kind.results
    assert (result.action, result.result) == ("error", "failed")
    assert message in result.message


async def test_plan_that_does_not_wait_is_not_built_again(apm: MagicMock) -> None:
    kind = ProtectionPlans()
    ctx = make_import_context(
        _protection_copied_to("storage-1"), apm=apm, storages_by_ref={"storage-1": make_remote_storage()},
    )
    assert await plan_import(kind, ctx) == ["create"]
    request = kind.entries[0].request
    assert request is not None

    await kind.apply(ctx)

    assert kind.entries[0].request is request
    assert apm.machine.plans.create.await_args.args[0] is request


async def test_failed_plan_is_not_retried_when_its_storage_appears(apm: MagicMock) -> None:
    """Only a plan whose storage was pending waits for it."""
    kind = ProtectionPlans()
    ctx = make_import_context(_protection_copied_to("storage-1"), apm=apm)
    assert await plan_import(kind, ctx) == ["error"]
    error = kind.entries[0].parse_error
    assert error is not None
    assert "backup_copy destination not found" in error

    ctx.storages_by_ref["storage-1"] = make_remote_storage()
    await kind.apply(ctx)

    assert kind.entries[0].parse_error == error
    assert [(r.action, r.result, r.message) for r in kind.results] == [("error", "failed", error)]
    apm.machine.plans.create.assert_not_awaited()


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        (_protection_copied_to("storage-1", frequency="monthly"),
         "'monthly' is not a valid ScheduleFrequency"),
        (_protection_copied_to("storage-1", type="tape"),
         "Unknown protection plan type 'tape'; expected 'machine', 'm365', or 'gws'."),
    ],
    ids=["copy-schedule", "plan-type"],
)
async def test_other_error_of_a_waiting_plan_is_reported_at_once(
    apm: MagicMock, entry: dict[str, Any], message: str
) -> None:
    kind = ProtectionPlans()
    ctx = make_import_context(entry, apm=apm, pending_storage_refs={"storage-1"})

    assert await plan_import(kind, ctx) == ["error"]
    assert kind.entries[0].parse_error == message


# ── Calling the SDK ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("exists", [False, True], ids=["create", "overwrite"])
@pytest.mark.parametrize("plan_type", ["machine", "m365", "gws"])
async def test_protection_plan_goes_to_the_collection_of_its_type(
    apm: MagicMock, plan_type: str, exists: bool
) -> None:
    existing = make_protection_plan(
        plan_id=_PLAN_UUID, name="Daily Backup", category=WorkloadCategory(plan_type)
    )
    created = make_protection_plan(plan_id="123e4567-e89b-12d3-a456-426614174002")
    collections = {"machine": apm.machine.plans, "m365": apm.m365.plans, "gws": apm.gws.plans}
    for collection in collections.values():
        collection.create.return_value = created
    ctx = make_import_context(
        _protection(type=plan_type), apm=apm, on_conflict="overwrite", plans=[existing] if exists else [],
    )

    results = await run_import_of(ProtectionPlans(), ctx)

    assert results == [("overwrite" if exists else "create", "ok", "")]
    used = {name for name, c in collections.items() if c.create.await_count or c.update.await_count}
    assert used == {plan_type}
    if exists:
        plan_id, request = collections[plan_type].update.await_args.args
        assert plan_id == _PLAN_UUID
    else:
        [request] = collections[plan_type].create.await_args.args
        # What is applied after the plans can find the new one.
        assert ctx.plan_ids[plan_type]["Daily Backup"] == created.plan_id
    assert (request.name, request.retention.days) == ("Daily Backup", 30)


async def test_retirement_and_tiering_plans_are_overwritten(apm: MagicMock) -> None:
    apm.retirement_plans.get_by_name = AsyncMock(return_value=_RETIREMENT_PLAN)
    apm.tiering_plans.get_by_name = AsyncMock(return_value=_TIERING_PLAN)
    storage = make_remote_storage()
    ctx = make_import_context(
        {**_retirement(), **_tiering()}, apm=apm, on_conflict="overwrite", storages_by_ref={"storage-1": storage},
    )

    assert await run_import_of(RetirementPlans(), ctx) == [("overwrite", "ok", "")]
    assert await run_import_of(TieringPlans(), ctx) == [("overwrite", "ok", "")]

    plan_id, request = apm.retirement_plans.update.await_args.args
    assert (plan_id, request.retention_days) == (_PLAN_UUID, 365)
    plan_id, request = apm.tiering_plans.update.await_args.args
    assert (plan_id, request.destination) == (_PLAN_UUID, storage)


@pytest.mark.parametrize(
    ("kind_class", "name"),
    [
        (ProtectionPlans, "Daily Backup"),
        (RetirementPlans, "Compliance Retention"),
        (TieringPlans, "Tier Old Versions"),
    ],
    ids=["protection", "retirement", "tiering"],
)
async def test_overwriting_by_uuid_keeps_the_name(apm: MagicMock, kind_class: type[PlanKind], name: str) -> None:
    apm.retirement_plans.get = AsyncMock(return_value=_RETIREMENT_PLAN)
    apm.tiering_plans.get = AsyncMock(return_value=_TIERING_PLAN)
    kind = kind_class()
    data = {**_protection(name_or_id=_PLAN_UUID), **_retirement(name_or_id=_PLAN_UUID), **_tiering(name=_PLAN_UUID)}
    ctx = make_import_context(
        data, apm=apm, on_conflict="overwrite", storages_by_ref={"storage-1": make_remote_storage()},
        plans=[make_protection_plan(plan_id=_PLAN_UUID, name="Daily Backup")],
    )

    assert await plan_import(kind, ctx) == ["overwrite"]
    original = kind.entries[0].request
    await kind.apply(ctx)

    assert [(r.action, r.result, r.message) for r in kind.results] == [("overwrite", "ok", "")]
    plan_id, request = kind.collection(apm, kind.entries[0]).update.await_args.args
    assert (plan_id, request.name) == (_PLAN_UUID, name)
    assert original.name == _PLAN_UUID  # what was read from the document is not changed


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (
            PlanNameConflictError("name taken", resource_type="ProtectionPlan", resource_id="Daily Backup"),
            "name conflict: name taken",
        ),
        (APMError("backend busy"), "backend busy"),
        (ValueError("invalid field combination"), "invalid field combination"),
    ],
    ids=["name-conflict", "apm-error", "value-error"],
)
async def test_refused_create_fails_the_entry(apm: MagicMock, error: Exception, message: str) -> None:
    apm.machine.plans.create = AsyncMock(side_effect=error)

    assert await run_import_of(ProtectionPlans(), make_import_context(_protection(), apm=apm)) == [
        ("create", "failed", message)
    ]


async def test_skipped_plan_is_left_alone(apm: MagicMock) -> None:
    ctx = make_import_context(
        _protection(), apm=apm, plans=[make_protection_plan(plan_id=_PLAN_UUID, name="Daily Backup")],
    )

    assert await run_import_of(ProtectionPlans(), ctx) == [("skip", "skipped", "")]
    apm.machine.plans.update.assert_not_awaited()


async def test_tiering_plan_without_a_destination_is_exported_but_not_imported(apm: MagicMock) -> None:
    entry = serialize_tiering_plan(_TIERING_PLAN, {})
    assert (entry["name_or_id"], entry["destination_ref"]) == ("Tier Old Versions", None)

    results = await run_import_of(TieringPlans(), make_import_context({"tiering_plans": [entry]}, apm=apm))

    assert results == [("error", "failed", "destination not found (remote_storage ref='')")]
