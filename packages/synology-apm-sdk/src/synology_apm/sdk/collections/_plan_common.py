"""The implementation shared by the plan collections.

`_BasePlanCollection` implements every plan operation once; a `_PlanSpec` holds what differs
between the collections.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Generic, Protocol, TypeVar, cast

from .._transport import WebAPISession, all_detail_codes, has_detail_code
from ..exceptions import APIError, PlanInUseError, PlanNameConflictError
from ..models.list_result import ListResult
from ..models.location import LocationInfo
from ._fields import _seg
from ._lookup import _find_by_name, _not_found_as
from ._pagination import _paginate

# ── What differs between plan collections ─────────────────────────────────────


class _Plan(Protocol):
    @property
    def plan_id(self) -> str: ...


class _PlanRequest(Protocol):
    @property
    def name(self) -> str: ...


_PlanT = TypeVar("_PlanT", bound=_Plan)
_RequestT = TypeVar("_RequestT", bound=_PlanRequest)


def _raw_plan_name(raw: dict[str, Any]) -> str:
    return (raw.get("spec") or {}).get("name") or ""


async def _no_locations(session: WebAPISession, plans_raw: list[dict[str, Any]]) -> dict[str, LocationInfo]:
    return {}


@dataclass(frozen=True)
class _PlanSpec(Generic[_PlanT, _RequestT]):
    """What one kind of plan does differently from the others.

    Attributes:
        resource_type:     Resource type reported in exceptions.
        path_segment:      The kind's segment in the request path, /api/v1/plan/<path_segment>.
        plan_type:         Model class; delete() takes the ID from an instance of it.
        not_found_code:    Detail code of a failed lookup by ID.
        in_use_flags:      Detail code of a refused deletion → the PlanInUseError flag it sets.
        in_use_reason:     End of the PlanInUseError message.
        build_body:        Create/update request → request body.
        parse:             Raw plan and {destination ID: location} → model.
        resolve_locations: Looks up the destinations the raw plans refer to, for parse.
        service_type:      serviceType value(s) that list and name lookups are limited to; None
                           when the kind has no such filter.
        wrapped_in_plan:   Whether a lookup by ID may answer with the plan under a "plan" key.
    """
    resource_type: str
    path_segment: str
    plan_type: type[_PlanT]
    not_found_code: int
    in_use_flags: Mapping[int, str]
    in_use_reason: str
    build_body: Callable[[_RequestT], dict[str, Any]]
    parse: Callable[[dict[str, Any], dict[str, LocationInfo]], _PlanT]
    resolve_locations: Callable[[WebAPISession, list[dict[str, Any]]], Awaitable[dict[str, LocationInfo]]] = (
        _no_locations
    )
    service_type: str | tuple[str, ...] | None = None
    wrapped_in_plan: bool = False


# ── Shared implementation ─────────────────────────────────────────────────────


def _service_type_filter(service_type: str | tuple[str, ...] | None) -> dict[str, Any]:
    if service_type is None:
        return {}
    return {"serviceType": service_type if isinstance(service_type, str) else list(service_type)}


class _BasePlanCollection(Generic[_PlanT, _RequestT]):
    """Every operation of a plan collection, driven by the subclass's _spec.

    A subclass sets _spec and defines the public methods, which hold the signatures and
    docstrings and delegate to the methods here.
    """

    _spec: _PlanSpec[_PlanT, _RequestT]

    def __init__(self, session: WebAPISession) -> None:
        self._session = session

    def _collection_path(self) -> str:
        return f"/api/v1/plan/{_seg(self._spec.path_segment)}"

    def _plan_path(self, plan_id: str) -> str:
        return f"/api/v1/plan/{_seg(self._spec.path_segment)}/{_seg(plan_id)}"

    async def _fetch_page(self, params: dict[str, Any]) -> tuple[list[dict[str, Any]], int | None]:
        raw = await self._session.get(self._collection_path(), params=params)
        # Where a filteredTotal is reported (tiering plans), total ignores the keyword.
        total = raw.get("filteredTotal")
        return raw.get("plans") or [], raw.get("total") if total is None else total

    async def _parse_all(self, plans_raw: list[dict[str, Any]]) -> list[_PlanT]:
        locations = await self._spec.resolve_locations(self._session, plans_raw)
        return [self._spec.parse(raw, locations) for raw in plans_raw]

    async def _list(
        self, keyword: str | None, limit: int, offset: int, *, service_type: str | None = None
    ) -> ListResult[_PlanT]:
        """Fetch one page; service_type narrows the listing further than the spec does."""
        params = {"offset": offset, "limit": limit, **_service_type_filter(service_type or self._spec.service_type)}
        if keyword:
            params["keyword"] = keyword
        plans_raw, total = await self._fetch_page(params)
        return ListResult(await self._parse_all(plans_raw), total)

    async def _get(self, plan_id: str) -> _PlanT:
        spec = self._spec
        with _not_found_as(spec.resource_type, plan_id, detail_code=spec.not_found_code):
            raw = await self._session.get(self._plan_path(plan_id))
        if spec.wrapped_in_plan and "id" not in raw:
            raw = raw.get("plan") or raw
        [plan] = await self._parse_all([raw])
        return plan

    async def _get_by_name(self, name: str) -> _PlanT:
        """Page through the plans matching the name as a keyword until one has exactly that name.

        Only that plan is parsed.
        """
        spec = self._spec

        async def fetch(offset: int, limit: int) -> tuple[list[dict[str, Any]], int | None]:
            return await self._fetch_page(
                {"keyword": name, "limit": limit, "offset": offset, **_service_type_filter(spec.service_type)}
            )

        raw = await _find_by_name(_paginate(fetch), name, lambda raw: (_raw_plan_name(raw),), spec.resource_type)
        [plan] = await self._parse_all([raw])
        return plan

    async def _create(self, request: _RequestT) -> _PlanT:
        """Create a plan and fetch it: the API answers with its ID only."""
        body = self._spec.build_body(request)
        with self._name_conflict_as(request.name):
            resp = await self._session.post(self._collection_path(), json=body)
        plan_id: str | None = resp.get("id")
        if not plan_id:
            raise APIError("Plan created but response contained no plan ID", error_code=0, response_body=resp)
        return await self._get(plan_id)

    async def _update(self, plan_id: str, request: _RequestT) -> _PlanT:
        """Update a plan and fetch it: the API does not answer with the plan."""
        body = self._spec.build_body(request)
        with self._name_conflict_as(request.name):
            await self._session.put(self._plan_path(plan_id), json=body)
        return await self._get(plan_id)

    @contextmanager
    def _name_conflict_as(self, name: str) -> Iterator[None]:
        """Convert the API's name conflict error from the wrapped request."""
        try:
            yield
        except APIError as exc:
            if not has_detail_code(exc.response_body, 4013):
                raise
            raise PlanNameConflictError(
                f"A plan named {name!r} already exists.",
                resource_type=self._spec.resource_type,
                resource_id=name,
                error_code=4013,
                response_body=exc.response_body,
            ) from exc

    async def _delete(self, plan: _PlanT | str) -> None:
        """Delete a plan. Any code of in_use_flags in the error response makes it a
        PlanInUseError; each flag tells whether its own code was present."""
        spec = self._spec
        plan_id = plan.plan_id if isinstance(plan, spec.plan_type) else cast(str, plan)
        try:
            await self._session.delete(self._plan_path(plan_id))
        except APIError as exc:
            codes = all_detail_codes(exc.response_body)
            if codes & set(spec.in_use_flags):
                raise PlanInUseError(
                    f"Cannot delete plan {plan_id!r}: {spec.in_use_reason}",
                    resource_type=spec.resource_type,
                    resource_id=plan_id,
                    error_code=exc.error_code,
                    response_body=exc.response_body,
                    **{flag: (code in codes) for code, flag in spec.in_use_flags.items()},
                ) from exc
            raise
