"""Tests for _workloads.py: a workload's key, and the workload fetched by it."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from pydantic import TypeAdapter

from synology_apm.mcp._models import GWSWorkloadKey, M365WorkloadKey, MachineWorkloadKey, WorkloadKey
from synology_apm.mcp._workloads import fetch_workload, key_of
from synology_apm.sdk import GWSWorkload, GWSWorkloadType, M365Workload, M365WorkloadType, MachineWorkload
from tests.unit.mcp.conftest import make_gws_workload, make_m365_workload, make_machine_workload, workload_key

_WORKLOAD_KEY: TypeAdapter[WorkloadKey] = TypeAdapter(WorkloadKey)


@pytest.mark.asyncio
@pytest.mark.parametrize(("kind", "make", "model", "positional", "keyword"), [
    ("machine", make_machine_workload, MachineWorkloadKey, ("wl-001", "ns-001"), {}),
    (
        "m365", make_m365_workload, M365WorkloadKey, ("wl-001", "ns-001"),
        {"tenant_id": "tenant-001", "workload_type": M365WorkloadType.EXCHANGE},
    ),
    (
        "gws", make_gws_workload, GWSWorkloadKey, ("wl-001", "ns-001"),
        {"domain": "gwsdemo.example.com", "workload_type": GWSWorkloadType.MAIL},
    ),
], ids=["machine", "m365", "gws"])
async def test_the_key_of_a_workload_fetches_it_again(
    mock_apm: MagicMock,
    kind: str,
    make: Callable[..., MachineWorkload | M365Workload | GWSWorkload],
    model: type,
    positional: tuple[str, ...],
    keyword: dict[str, Any],
) -> None:
    workload = make(workload_id="wl-001", namespace="ns-001")
    collections = {
        "machine": mock_apm.machine.workloads, "m365": mock_apm.m365.workloads, "gws": mock_apm.gws.workloads,
    }
    collection = cast("MagicMock", collections.pop(kind))
    collection.get.return_value = workload

    key = key_of(workload)
    assert key == workload_key(workload)
    parsed = _WORKLOAD_KEY.validate_python(key)
    assert type(parsed) is model
    fetched = await fetch_workload(mock_apm, parsed)

    assert fetched.workload is workload
    assert fetched.collection is collection
    collection.get.assert_called_once_with(*positional, **keyword)
    for other in collections.values():
        assert other.mock_calls == []
