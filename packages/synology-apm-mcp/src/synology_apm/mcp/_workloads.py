"""How a workload is addressed: its key, and the current workload and versions fetched by it.

A tool takes a workload as its key (see WorkloadKey in ``_models.py``) and fetches the workload on
every call, so nothing a caller says about a workload other than its key is acted on.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, NamedTuple, Protocol

from synology_apm.mcp._models import GWSWorkloadKey, M365WorkloadKey, MachineWorkloadKey, WorkloadKey
from synology_apm.sdk import (
    APMClient,
    GWSWorkload,
    GWSWorkloadType,
    ListResult,
    M365Workload,
    M365WorkloadType,
    MachineWorkload,
    ProtectionPlan,
    RetirementPlan,
    VersionStatus,
    Workload,
    WorkloadVersion,
)


class WorkloadCollection(Protocol):
    """What the workload collections of the three categories have in common.

    Each accepts only its own category's workloads, which is why FetchedWorkload keeps a workload
    and its collection together.
    """

    async def backup_now(self, workload: Any) -> None: ...
    async def cancel_backup(self, workload: Any) -> None: ...
    async def list_versions(
        self,
        workload: Any,
        limit: int = ...,
        offset: int = ...,
        since: datetime | None = ...,
        until: datetime | None = ...,
        statuses: list[VersionStatus] | None = ...,
    ) -> ListResult[WorkloadVersion]: ...
    async def get_version(self, workload: Any, version_id: str) -> WorkloadVersion: ...
    async def get_latest_version(self, workload: Any) -> WorkloadVersion: ...
    async def lock_version(self, version: WorkloadVersion) -> None: ...
    async def unlock_version(self, version: WorkloadVersion) -> None: ...
    async def change_plan(self, workload: Any, plan: ProtectionPlan | RetirementPlan) -> None: ...
    async def retire(self, workload: Any, plan: RetirementPlan) -> None: ...
    async def delete(self, workload: Any) -> None: ...


class FetchedWorkload(NamedTuple):
    """A workload and the collection of its category; unpacks as ``(collection, workload)``."""

    collection: WorkloadCollection
    workload: Workload


def key_of(workload: Workload) -> dict[str, str]:
    """The key that addresses the workload, in the form WorkloadKey accepts."""
    key = {
        "category": workload.category.value,
        "workload_id": workload.workload_id,
        "namespace": workload.namespace,
    }
    if isinstance(workload, M365Workload):
        key |= {"tenant_id": workload.tenant_id, "workload_type": workload.workload_type.value}
    elif isinstance(workload, GWSWorkload):
        key |= {"domain": workload.domain, "workload_type": workload.workload_type.value}
    return key


def workload_to_dict(workload: Workload) -> dict[str, Any]:
    """The workload as list and get tools return it: its key, then its own fields."""
    return {"key": key_of(workload), **workload.to_dict()}


async def fetch_machine_workload(apm: APMClient, key: MachineWorkloadKey) -> MachineWorkload:
    return await apm.machine.workloads.get(key.workload_id, key.namespace)


async def fetch_m365_workload(apm: APMClient, key: M365WorkloadKey) -> M365Workload:
    return await apm.m365.workloads.get(
        key.workload_id, key.namespace,
        tenant_id=key.tenant_id, workload_type=M365WorkloadType(key.workload_type),
    )


async def _fetch_gws_workload(apm: APMClient, key: GWSWorkloadKey) -> GWSWorkload:
    return await apm.gws.workloads.get(
        key.workload_id, key.namespace,
        domain=key.domain, workload_type=GWSWorkloadType(key.workload_type),
    )


async def fetch_workload(apm: APMClient, key: WorkloadKey) -> FetchedWorkload:
    """Fetch the workload of any category a key addresses."""
    if isinstance(key, MachineWorkloadKey):
        return FetchedWorkload(apm.machine.workloads, await fetch_machine_workload(apm, key))
    if isinstance(key, M365WorkloadKey):
        return FetchedWorkload(apm.m365.workloads, await fetch_m365_workload(apm, key))
    return FetchedWorkload(apm.gws.workloads, await _fetch_gws_workload(apm, key))
