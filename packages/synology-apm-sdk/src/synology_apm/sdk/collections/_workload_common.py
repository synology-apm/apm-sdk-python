"""Helpers shared by the machine, M365 and GWS workload collections.

Covers how a workload is referenced in a request, how a workload list is filtered and its
entries parsed, and what a workload must satisfy before an action is sent.
"""
from __future__ import annotations

from typing import Any

from .._codec import FallbackEnumCodec
from ..enums import MachineWorkloadType, WorkloadCategory, WorkloadStatus
from ..exceptions import InvalidOperationError
from ..models.protection_plan import ProtectionPlan
from ..models.retirement_plan import RetirementPlan
from ..models.workload import Workload
from ._fields import _uid_ref

# workloadType of a device workload and of a protection plan task.
_MACHINE_WORKLOAD_TYPE_CODEC = FallbackEnumCodec({
    "PC": MachineWorkloadType.PC,
    "PS": MachineWorkloadType.PS,
    "VM": MachineWorkloadType.VM,
    "FS": MachineWorkloadType.FS,
}, fallback=MachineWorkloadType.PC)


# ── Workload references ───────────────────────────────────────────────────────


def _wl_ref(workload: Workload) -> dict[str, str]:
    """The ``{uid, namespace}`` reference of a workload in a request body."""
    return _uid_ref(workload.workload_id, workload.namespace)


def _wl_params(workload: Workload) -> list[tuple[str, str | int]]:
    """The ``workload.uid`` / ``workload.namespace`` query params that select one workload."""
    return [("workload.uid", workload.workload_id), ("workload.namespace", workload.namespace)]


def _build_workload_plan_ref(
    plan_id: str, name: str, *, is_archive: bool, category: WorkloadCategory
) -> ProtectionPlan | RetirementPlan:
    """Build a lightweight Plan reference embedded in a workload response."""
    if is_archive:
        return RetirementPlan(plan_id=plan_id, name=name)
    return ProtectionPlan(plan_id=plan_id, name=name, category=category)


# ── Retirement filters ────────────────────────────────────────────────────────


def _machine_protect_status(is_retired: bool) -> str:
    """Return the protectStatus filter value for a device workload query."""
    return "PROTECT_STATUS_ARCHIVED" if is_retired else "PROTECT_STATUS_PROTECTED"


def _plan_type_filter(is_retired: bool) -> str:
    """Return the planType filter value for an M365/GWS workload query."""
    return "ARCHIVE" if is_retired else "BACKUP"


# ── SaaS backup status parsing (shared by M365/GWS workload collections) ──────

# RETIRED has no entry: a retired workload is recognised by its plan type, and listed through the
# is_retired parameter of list() rather than its `status` filter.
_SAAS_BACKUP_STATUS_CODEC = FallbackEnumCodec({
    "SUCCESS":           WorkloadStatus.SUCCESS,
    "WARNING":           WorkloadStatus.PARTIAL,
    "ERROR":             WorkloadStatus.FAILED,
    "CANCELED":          WorkloadStatus.CANCELED,
    "NOT_BACKED_UP_YET": WorkloadStatus.NO_BACKUPS,
    "BACKUPING":         WorkloadStatus.BACKING_UP,
    "QUEUING":           WorkloadStatus.QUEUING,
    "DELETING":          WorkloadStatus.DELETING,
}, fallback=WorkloadStatus.NO_BACKUPS)


def _resolve_saas_workload_status(
    raw: dict[str, Any], *, is_retired: bool
) -> tuple[WorkloadStatus, int | None]:
    """Resolve (status, items_backed_up) for an M365/GWS workload from its raw backupStatus.

    processItemCount is declared int32, not string, in the API schema — same reasoning as
    machine._parse_workload()'s processedSuccessCount guard: a compliant
    numeric field can't legally serialize as "", so only None is guarded here.
    """
    status = _SAAS_BACKUP_STATUS_CODEC.decode(raw.get("backupStatus"))
    if is_retired and status != WorkloadStatus.DELETING:
        return WorkloadStatus.RETIRED, None
    if status == WorkloadStatus.BACKING_UP:
        raw_items = raw.get("processItemCount")
        return status, (int(raw_items) if raw_items is not None else None)
    return status, None


# ── Action preconditions and batch errors ─────────────────────────────────────


def _check_active_for_write(workload: Workload, action: str) -> None:
    """Raise InvalidOperationError if workload.is_retired (for operations a retired workload does not allow)."""
    if workload.is_retired:
        raise InvalidOperationError(
            f"Workload '{workload.name}' is retired and {action}.",
            resource_type="Workload",
            resource_id=workload.workload_id,
        )


def _check_not_retired(workload: Workload) -> None:
    """Raise InvalidOperationError if workload.is_retired is already True; used by retire()."""
    if workload.is_retired:
        raise InvalidOperationError(
            f"Workload '{workload.name}' is already retired.",
            resource_type="Workload",
            resource_id=workload.workload_id,
        )


def _check_change_plan_preconditions(workload: Workload, plan: ProtectionPlan | RetirementPlan) -> None:
    """Validate the workload/plan-type/category combination accepted by change_plan()."""
    if isinstance(plan, RetirementPlan):
        if not workload.is_retired:
            raise InvalidOperationError(
                f"Workload '{workload.name}' must be retired before a retirement plan can be assigned.",
                resource_type="Workload",
                resource_id=workload.workload_id,
            )
    else:
        if workload.is_retired:
            raise InvalidOperationError(
                f"Cannot apply a protection plan to retired workload '{workload.name}'.",
                resource_type="Workload",
                resource_id=workload.workload_id,
            )
        if plan.category is not workload.category:
            raise InvalidOperationError(
                f"Plan '{plan.name}' belongs to category '{plan.category.value}', which "
                f"does not match the category '{workload.category.value}' of workload '{workload.name}'.",
                resource_type="Workload",
                resource_id=workload.workload_id,
            )


def _raise_first_batch_error(
    errors: list[dict[str, Any]],
    workload: Workload,
    *,
    default_message: str,
    response_body: Any,
) -> None:
    """Raise InvalidOperationError from the first error of a batch-mutation response.

    Used by Machine/M365/GWS workload delete() and _put_plan_change() after a batch
    delete/change-plan request; errors is a flat list of {"message", "errorCode"}
    dicts — callers normalize their endpoint's own response shape to this before
    calling (e.g. unwrapping each entry's nested "error" key). No-op when errors
    is empty.
    """
    if not errors:
        return
    err = errors[0]
    raise InvalidOperationError(
        err.get("message") or default_message,
        resource_type="Workload",
        resource_id=workload.workload_id,
        error_code=err.get("errorCode"),
        response_body=response_body,
    )
