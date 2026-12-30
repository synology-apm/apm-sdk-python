"""Lookups of a single resource, by ID or by name, and the error when it does not exist."""
from __future__ import annotations

from collections.abc import AsyncIterable, Callable, Iterator
from contextlib import contextmanager
from typing import TypeVar

from .._transport import has_detail_code
from ..exceptions import APIError, ResourceNotFoundError

_T = TypeVar("_T")

# The names an item goes by: its primary name, then any other identifiers it can be found by.
_Names = tuple[str, *tuple[str | None, ...]]


@contextmanager
def _not_found_as(
    resource_type: str,
    resource_id: str,
    *,
    message: str | None = None,
    detail_code: int | None = None,
) -> Iterator[None]:
    """Attach the caller's resource identity to a not-found error from the wrapped lookup.

    Re-raises a ResourceNotFoundError escaping the block (the session's generic
    HTTP-404 mapping, or a bare one raised by the caller for an empty-body
    response) enriched with resource_type/resource_id, preserving error_code and
    response_body. When detail_code is given, an APIError carrying that detail
    code is converted to the same enriched ResourceNotFoundError.

    Wrap only the primary lookup call (plus its response guard) — not nested
    lookups such as location-cache building, whose own not-found errors would
    otherwise be mislabeled with this resource's identity.
    """
    try:
        yield
    except ResourceNotFoundError as exc:
        raise ResourceNotFoundError(
            message or f"{resource_type} '{resource_id}' not found.",
            resource_type=resource_type,
            resource_id=resource_id,
            error_code=exc.error_code,
            response_body=exc.response_body,
        ) from exc
    except APIError as exc:
        if detail_code is None or not has_detail_code(exc.response_body, detail_code):
            raise
        raise ResourceNotFoundError(
            message or f"{resource_type} '{resource_id}' not found.",
            resource_type=resource_type,
            resource_id=resource_id,
            error_code=exc.error_code,
            response_body=exc.response_body,
        ) from exc


async def _find_by_name(
    candidates: AsyncIterable[_T],
    name: str,
    names_of: Callable[[_T], _Names],
    resource_type: str,
) -> _T:
    """Return the first candidate one of whose names equals name, ignoring case.

    names_of reads the names a candidate goes by, its primary name first. The primary name always
    takes part, even when it is empty. Any other name that is empty or None means the candidate
    does not have that identifier, and never matches.

    Candidates are taken one at a time, so nothing after the match is fetched or parsed.

    Raises:
        ResourceNotFoundError: No candidate has the name.
    """
    q = name.lower()
    async for candidate in candidates:
        primary, *others = names_of(candidate)
        if primary.lower() == q or any(n.lower() == q for n in others if n):
            return candidate
    raise ResourceNotFoundError(f"{resource_type} '{name}' not found.", resource_type=resource_type, resource_id=name)
