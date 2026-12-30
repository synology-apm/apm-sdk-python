"""Unit tests for _map_concurrently() and for the methods that send one request per item with it."""
from __future__ import annotations

import asyncio
from typing import Any

import pytest

from synology_apm.sdk.collections._concurrency import _map_concurrently
from synology_apm.sdk.collections.backup_servers import BackupServerCollection
from synology_apm.sdk.enums import SandboxAdapterModel
from synology_apm.sdk.models.sandbox import SandboxNetworkAdapter
from tests.unit.sandbox_builders import make_sandbox_settings
from tests.unit.sdk.collections._sandbox_fixtures import Env, make_location, make_version, make_workload
from tests.unit.sdk.conftest import make_session, patched_session

LIMIT = 8
COUNT = 20


class InFlight:
    """Counts the calls in progress, and the most there were at once."""

    def __init__(self) -> None:
        self._now = 0
        self.peak = 0

    async def __aenter__(self) -> None:
        self._now += 1
        self.peak = max(self.peak, self._now)

    async def __aexit__(self, *exc: object) -> None:
        self._now -= 1


# ── _map_concurrently() ───────────────────────────────────────────────────────


async def test_returns_results_in_input_order_with_at_most_eight_in_flight() -> None:
    in_flight = InFlight()
    finished: list[int] = []

    async def work(item: int) -> str:
        async with in_flight:
            for _ in range(COUNT - item):  # later items finish first
                await asyncio.sleep(0)
            finished.append(item)
            return f"result-{item}"

    results = await _map_concurrently(work, range(COUNT))

    assert results == [f"result-{i}" for i in range(COUNT)]
    assert finished != sorted(finished)
    assert in_flight.peak == LIMIT


async def test_no_items_give_no_results() -> None:
    async def work(item: int) -> int:
        raise AssertionError("not called")

    assert await _map_concurrently(work, []) == []


async def test_raises_the_first_exception_at_once_and_lets_the_other_calls_finish() -> None:
    release = asyncio.Event()
    all_done = asyncio.Event()
    finished: list[int] = []

    async def work(item: int) -> None:
        if item == 3:
            raise ValueError("item 3")
        await release.wait()
        finished.append(item)
        if len(finished) == COUNT - 1:
            all_done.set()

    with pytest.raises(ValueError, match="item 3"):
        await _map_concurrently(work, range(COUNT))
    assert finished == []

    release.set()
    await asyncio.wait_for(all_done.wait(), timeout=5)
    assert sorted(finished) == [i for i in range(COUNT) if i != 3]


async def test_cancelling_the_caller_cancels_running_and_waiting_calls() -> None:
    started: list[int] = []
    cancelled: list[int] = []
    slots_full = asyncio.Event()

    async def work(item: int) -> None:
        started.append(item)
        if len(started) == LIMIT:
            slots_full.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.append(item)
            raise

    caller = asyncio.create_task(_map_concurrently(work, range(COUNT)))
    await asyncio.wait_for(slots_full.wait(), timeout=5)
    caller.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller

    assert started == cancelled == list(range(LIMIT))


# ── Methods that send one request per item ────────────────────────────────────


async def test_backup_server_list_bounds_tiering_plan_and_destination_requests() -> None:
    """Listing servers with a tiering plan each sends at most eight plan, then destination, requests at once."""
    plans, destinations = InFlight(), InFlight()

    async def get(path: str, params: Any = None, headers: Any = None) -> dict[str, Any]:
        name = path.rsplit("/", 1)[-1]
        if path.startswith("/api/v1/plan/tiering_plan/"):
            async with plans:
                await asyncio.sleep(0)
                return {"id": name, "spec": {"name": f"name-{name}", "destination": f"dest-of-{name}"}}
        if path.startswith("/api/v1/external_storage/"):
            async with destinations:
                await asyncio.sleep(0)
                return {"id": name, "displayName": f"name-{name}"}
        servers = [
            {"id": f"bs-{i}", "namespace": f"ns-{i}", "spec": {"tieringPlanRef": {"uid": f"plan-{i}"}}}
            for i in range(COUNT)
        ]
        return {"backupServers": servers, "total": COUNT}

    session = make_session()
    with patched_session(session, get=get):
        servers, _ = await BackupServerCollection(session).list()

    assert [s.tiering_plan_name for s in servers] == [f"name-plan-{i}" for i in range(COUNT)]
    assert [s.tiering_plan_destination.name for s in servers if s.tiering_plan_destination] == [
        f"name-dest-of-plan-{i}" for i in range(COUNT)
    ]
    assert (plans.peak, destinations.peak) == (LIMIT, LIMIT)


async def test_sandbox_resources_bounds_requests_per_location(env: Env) -> None:
    locations = [make_location(f"loc-{i}", f"ns-{i}", f"server-{i:02}", "192.0.2.1") for i in range(COUNT)]
    resources = await env.sandboxes.get_resources(make_workload(), make_version(locations))

    assert [loc.name for loc in resources.locations] == [f"server-{i:02}" for i in range(COUNT)]
    assert env.vmm.max_in_flight == {"load": LIMIT}


async def test_sandbox_start_bounds_mac_address_requests(env: Env) -> None:
    macs = [f"02:11:32:00:00:{i:02}" for i in range(COUNT)]
    env.vmm.macs = iter({"mac": mac} for mac in macs)
    adapters = tuple(SandboxNetworkAdapter("net-1", SandboxAdapterModel.E1000, False) for _ in range(COUNT))
    await env.sandboxes.start(make_workload(), make_version(), make_sandbox_settings(network_adapters=adapters))

    assert env.vmm.max_in_flight["gen_mac"] == LIMIT
    assert [vnic["mac"] for vnic in env.vmm.one("open_in_vm").body["vnics"]] == macs
