"""Reading a listing page by page."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from typing import TypeVar

_T = TypeVar("_T")


async def iter_pages(
    fetch_page: Callable[[int, int], Awaitable[tuple[Sequence[_T], int | None]]],
    *,
    limit: int,
    offset: int = 0,
    delay_seconds: float = 0,
) -> AsyncIterator[tuple[Sequence[_T], int | None]]:
    """Yield the pages of a listing from ``offset`` on, each with the total reported for it.

    ``fetch_page(offset, limit)`` returns ``(items, total)``; a total of None, zero or less means that
    none is reported. The last page is the one that reaches the total or, when none is reported, the
    first with fewer items than ``limit``. An empty page is always the last, because the total can be
    larger than the number of items there are. The next page is fetched, after ``delay_seconds``, only
    when the caller asks for it.

    The offset advances by ``limit``, whatever a page holds, as in the SDK's own iteration: a page can
    be short because the SDK left out rows it could not read, and those count on the server.

    This relies on a server that returns ``limit`` rows as long as it has them. Rows are missed when
    it returns fewer, and the iteration does not end when it ignores the offset, returning the same
    full page every time, and reports no total.
    """
    while True:
        items, total = await fetch_page(offset, limit)
        yield items, total
        offset += limit
        if not items or (offset >= total if total is not None and total > 0 else len(items) < limit):
            return
        await asyncio.sleep(delay_seconds)


async def find_item(
    fetch_page: Callable[[int, int], Awaitable[tuple[Sequence[_T], int | None]]],
    matches: Callable[[_T], bool],
    *,
    limit: int = 500,
) -> _T | None:
    """Return the first item of a listing that matches, reading the pages of ``iter_pages()``; None if none does."""
    async for items, _ in iter_pages(fetch_page, limit=limit):
        for item in items:
            if matches(item):
                return item
    return None
