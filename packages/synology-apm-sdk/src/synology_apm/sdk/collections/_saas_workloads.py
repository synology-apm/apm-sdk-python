"""Workload operations shared by the M365 and GWS workload collections.

Both categories are served by endpoints of the same shape. `_SaasCategory` describes what
differs between them, once per category; `_SaasWorkloads` implements the operations from it.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any, Generic, TypedDict, TypeVar

from .._codec import EnumCodec
from .._transport import WebAPISession
from ..enums import WorkloadCategory, WorkloadStatus
from ..exceptions import ResourceNotFoundError
from ..models.list_result import ListResult
from ..models.protection_plan import ProtectionPlan
from ..models.retirement_plan import RetirementPlan
from ..models.workload import Workload
from ._fields import _parse_ts_optional, _uid_ref
from ._lookup import _find_by_name, _not_found_as
from ._pagination import _paginate
from ._servers import _resolve_namespaces_to_server_ids
from ._workload_common import (
    _SAAS_BACKUP_STATUS_CODEC,
    _build_workload_plan_ref,
    _check_active_for_write,
    _check_change_plan_preconditions,
    _check_not_retired,
    _plan_type_filter,
    _raise_first_batch_error,
    _resolve_saas_workload_status,
    _wl_ref,
)

_WorkloadT = TypeVar("_WorkloadT", bound=Workload)
_TypeT = TypeVar("_TypeT", bound=Enum)


@dataclass(frozen=True)
class _SaasCategory(Generic[_WorkloadT, _TypeT]):
    """What distinguishes the workload API of one SaaS category.

    The scope is what a workload belongs to: the tenant ID in M365, the domain in GWS. Each
    kind of request carries it under its own field names.

    Attributes:
        resource_type: Name of the workload model, for not-found errors.
        list_path: Endpoint that lists workloads.
        batch_path: Endpoint of the batch operations; also the one that deletes.
        items_key: Response field that holds the listed workloads.
        type_filter_keys: Filter block that selects the service sub-type, and the field in it.
        type_codec: workloadType values.
        scope_of: Reads the scope of a workload.
        backup_scope_keys: Fields that carry the scope in a backup request.
        change_plan_scope_keys: Fields that carry the scope in a plan change request.
        delete_scope_keys: Fields that carry the scope in a delete request.
        parse: Converts a listed workload to the model; None drops it.
        identifier_of: Reads the identifier get_by_name() matches besides the display name;
            None or "" when the workload has no other.
    """

    resource_type: str
    list_path: str
    batch_path: str
    items_key: str
    type_filter_keys: tuple[str, str]
    type_codec: EnumCodec[str, _TypeT]
    scope_of: Callable[[_WorkloadT], str]
    backup_scope_keys: tuple[str, ...]
    change_plan_scope_keys: tuple[str, ...]
    delete_scope_keys: tuple[str, ...]
    parse: Callable[[dict[str, Any]], _WorkloadT | None]
    identifier_of: Callable[[_WorkloadT], str | None]

    def list_filter(
        self,
        scope: str,
        workload_type: _TypeT,
        *,
        limit: int,
        offset: int,
        uid_pair: dict[str, str] | None = None,
        keyword: str | None = None,
        plan_type: str | None = None,
        backup_server_ids: list[str] | None = None,
        plan: list[ProtectionPlan | RetirementPlan] | None = None,
        status: list[WorkloadStatus] | None = None,
    ) -> dict[str, Any]:
        """Build the filter of a list request; a criterion that is None is not sent.

        An empty keyword is sent, an empty list is not.
        """
        type_block, type_field = self.type_filter_keys
        filter_body: dict[str, Any] = {
            "primKey": scope,
            type_block: {type_field: self.type_codec.encode(workload_type)},
            "limit": limit,
            "offset": offset,
        }
        if uid_pair is not None:
            filter_body["nsUidPair"] = uid_pair
        if keyword is not None:
            filter_body["keyword"] = keyword
        if plan_type is not None:
            filter_body["planType"] = plan_type
        if backup_server_ids:
            filter_body["backupServerUids"] = backup_server_ids
        if plan:
            filter_body["planUids"] = [p.plan_id for p in plan]
        if status:
            filter_body["backupStatus"] = [
                api for s in status for api in _SAAS_BACKUP_STATUS_CODEC.filter_values(s)
            ]
        return filter_body


# ── Response parsing ──────────────────────────────────────────────────────────


class _SaasWorkloadFields(TypedDict):
    """The model fields both categories read from the same response fields."""

    workload_id: str
    category: WorkloadCategory
    namespace: str
    last_backup_at: datetime | None
    is_retired: bool
    protected_data_bytes: int
    status: WorkloadStatus
    plan: ProtectionPlan | RetirementPlan
    items_backed_up: int | None
    backup_copy_data_bytes: int


def _parse_saas_spec(raw: dict[str, Any]) -> dict[str, Any]:
    """The entityMeta.spec block, which describes the protected account, site, team or drive."""
    entity_meta: dict[str, Any] = raw.get("entityMeta") or {}
    return entity_meta.get("spec") or {}


def _parse_saas_workload_fields(raw: dict[str, Any], category: WorkloadCategory) -> _SaasWorkloadFields:
    """Parse the fields common to both categories from one listed workload."""
    is_retired = (raw.get("planType") or "") == "ARCHIVE"
    plan = _build_workload_plan_ref(
        raw.get("planId") or "", raw.get("planName") or "", is_archive=is_retired, category=category
    )
    last_backup_at = _parse_ts_optional(raw.get("lastBackupTime"))
    protected_data_bytes = int(raw.get("backupUsage") or 0)
    backup_copy_data_bytes = int(raw.get("copyUsage") or 0)
    status, items_backed_up = _resolve_saas_workload_status(raw, is_retired=is_retired)
    return {
        "workload_id": raw.get("uid") or "",
        "category": category,
        "namespace": raw.get("namespace") or "",
        "last_backup_at": last_backup_at,
        "is_retired": is_retired,
        "protected_data_bytes": protected_data_bytes,
        "status": status,
        "plan": plan,
        "items_backed_up": items_backed_up,
        "backup_copy_data_bytes": backup_copy_data_bytes,
    }


# ── Operations ────────────────────────────────────────────────────────────────


class _SaasWorkloads(Generic[_WorkloadT, _TypeT]):
    """The operations of a SaaS workload collection, for the category it is given.

    The public collections document each operation; the methods here have the same names.
    """

    def __init__(self, session: WebAPISession, category: _SaasCategory[_WorkloadT, _TypeT]) -> None:
        self._session = session
        self._category = category

    async def list(
        self,
        scope: str,
        workload_type: _TypeT,
        *,
        namespace: list[str] | None,
        plan: list[ProtectionPlan | RetirementPlan] | None,
        keyword: str | None,
        is_retired: bool,
        status: list[WorkloadStatus] | None,
        limit: int,
        offset: int,
    ) -> ListResult[_WorkloadT]:
        if status and WorkloadStatus.RETIRED in status:
            raise ValueError(
                "WorkloadStatus.RETIRED cannot be used as a status filter; use is_retired=True instead."
            )

        # Resolve namespace(s) → backup_server_ids; a namespace filter that matches no
        # backup server at all short-circuits to an empty result instead of falling
        # through to an unfiltered lookup.
        backup_server_ids = None
        if namespace:
            backup_server_ids = await _resolve_namespaces_to_server_ids(self._session, namespace)
            if not backup_server_ids:
                return ListResult([], 0)

        raw = await self._query(
            self._category.list_filter(
                scope,
                workload_type,
                limit=limit,
                offset=offset,
                keyword=keyword or None,
                plan_type=_plan_type_filter(is_retired),
                backup_server_ids=backup_server_ids,
                plan=plan,
                status=status,
            )
        )
        parsed = [self._category.parse(w) for w in raw.get(self._category.items_key) or []]
        return ListResult([wl for wl in parsed if wl is not None], raw.get("total"))

    async def get(self, workload_id: str, namespace: str, scope: str, workload_type: _TypeT) -> _WorkloadT:
        filter_body = self._category.list_filter(
            scope, workload_type, limit=1, offset=0, uid_pair=_uid_ref(workload_id, namespace)
        )
        resource_type = self._category.resource_type
        msg = f"{resource_type} not found (namespace={namespace!r}, uid={workload_id!r})."
        with _not_found_as(resource_type, workload_id, message=msg):
            raw = await self._query(filter_body)
            for w in raw.get(self._category.items_key) or []:
                parsed = self._category.parse(w)
                if parsed is not None:
                    return parsed
            raise ResourceNotFoundError("no matching workload", resource_type="unknown", resource_id="")

    async def get_by_name(
        self, name: str, scope: str, workload_type: _TypeT, *, is_retired: bool
    ) -> _WorkloadT:
        async def fetch(offset: int, limit: int) -> tuple[list[dict[str, Any]], int | None]:
            raw = await self._query(
                self._category.list_filter(
                    scope,
                    workload_type,
                    limit=limit,
                    offset=offset,
                    keyword=name,
                    plan_type=_plan_type_filter(is_retired),
                )
            )
            return raw.get(self._category.items_key) or [], raw.get("total")

        workloads = (wl async for w in _paginate(fetch) if (wl := self._category.parse(w)) is not None)
        return await _find_by_name(
            workloads, name, lambda wl: (wl.name, self._category.identifier_of(wl)), self._category.resource_type
        )

    async def backup_now(self, workload: _WorkloadT) -> None:
        _check_active_for_write(workload, "cannot be backed up")
        await self._session.post(
            f"{self._category.batch_path}/backup",
            json={
                **self._scope_fields(workload, self._category.backup_scope_keys),
                "nsUidPairs": [_wl_ref(workload)],
            },
        )

    async def cancel_backup(self, workload: _WorkloadT) -> None:
        _check_active_for_write(workload, "has no active backup to cancel")
        await self._session.post(
            f"{self._category.batch_path}/cancel",
            json={"nsUidPairs": [_wl_ref(workload)]},
        )

    async def retire(self, workload: _WorkloadT, plan: RetirementPlan) -> None:
        _check_not_retired(workload)
        await self._put_plan_change(workload, plan.plan_id, "ARCHIVE")

    async def change_plan(self, workload: _WorkloadT, plan: ProtectionPlan | RetirementPlan) -> None:
        _check_change_plan_preconditions(workload, plan)
        plan_type = "ARCHIVE" if isinstance(plan, RetirementPlan) else "BACKUP"
        await self._put_plan_change(workload, plan.plan_id, plan_type)

    async def delete(self, workload: _WorkloadT) -> None:
        resp = await self._session.delete(
            self._category.batch_path,
            json={
                **self._scope_fields(workload, self._category.delete_scope_keys),
                "isFromUnmanagedWorkload": False,
                "nsUidPairs": [_wl_ref(workload)],
            },
        )
        _raise_first_batch_error(
            (resp or {}).get("errors") or [],
            workload,
            default_message="Workload delete failed",
            response_body=resp,
        )

    async def _put_plan_change(self, workload: _WorkloadT, plan_id: str, plan_type: str) -> None:
        resp = await self._session.put(
            f"{self._category.batch_path}/change_plan",
            json={
                **self._scope_fields(workload, self._category.change_plan_scope_keys),
                "planId": plan_id,
                "planType": plan_type,
                "nsUidPairs": [_wl_ref(workload)],
                "isFromUnmanagedWorkload": False,
            },
        )
        _raise_first_batch_error(
            (resp or {}).get("errors") or [],
            workload,
            default_message="Workload plan change failed",
            response_body=resp,
        )

    def _scope_fields(self, workload: _WorkloadT, keys: tuple[str, ...]) -> dict[str, str]:
        return {key: self._category.scope_of(workload) for key in keys}

    async def _query(self, filter_body: dict[str, Any]) -> dict[str, Any]:
        raw: dict[str, Any] = await self._session.post(self._category.list_path, json={"filter": filter_body})
        return raw
