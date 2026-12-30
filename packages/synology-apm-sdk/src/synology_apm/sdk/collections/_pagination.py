"""Iteration over the items of a list endpoint."""
from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import TypeVar

from ..models.list_result import ListResult

_T = TypeVar("_T")


async def _single_page(fetch: Callable[[], Awaitable[ListResult[_T]]]) -> AsyncIterator[_T]:
    """Yield the items of an endpoint that returns everything at once."""
    for item in (await fetch()).items:
        yield item


async def _paginate(
    fetch_page: Callable[[int, int], Awaitable[tuple[list[_T], int | None]]],
    page_size: int = 100,
) -> AsyncIterator[_T]:
    """Yield items across pages of a paginated endpoint.

    fetch_page(offset, limit) returns (items, total). Iteration stops once offset
    reaches total; when total is None (endpoint does not report one), it stops on
    the first short page instead. An empty page always ends it, because the reported
    total can be larger than the number of items the endpoint returns.
    """
    offset = 0
    while True:
        items, total = await fetch_page(offset, page_size)
        if not items:
            break
        for item in items:
            yield item
        offset += page_size
        if total is not None:
            if offset >= total:
                break
        elif len(items) < page_size:
            break
