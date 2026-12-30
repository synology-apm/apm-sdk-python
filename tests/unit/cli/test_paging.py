"""Unit tests for cli/_paging.py."""
from __future__ import annotations

from unittest.mock import AsyncMock, call

import pytest

from synology_apm.cli._paging import find_item, iter_pages


@pytest.mark.parametrize(
    "pages",
    [
        [(["a", "b"], 3), (["c"], 3)],
        [(["a", "b"], 4), (["c", "d"], 4)],
        [(["a"], 4), (["c", "d"], 4)],
        [(["a"], 4), ([], 4)],
        [(["a", "b"], 100), ([], 100)],
        [(["a", "b"], None), (["c"], None)],
        [(["a", "b"], None), ([], None)],
        [(["a", "b"], 0), ([], 0)],
    ],
    ids=[
        "total-reached-by-short-page", "total-reached-by-full-page", "total-reached-after-short-page",
        "empty-page-after-short-page", "total-too-large", "no-total-and-short-page", "no-total-and-empty-page",
        "zero-total-and-empty-page",
    ],
)
async def test_iter_pages_yields_every_page_and_stops(pages: list[tuple[list[str], int | None]]) -> None:
    fetch = AsyncMock(side_effect=pages)

    assert [page async for page in iter_pages(fetch, limit=2)] == pages
    assert fetch.await_args_list == [call(0, 2), call(2, 2)]


async def test_iter_pages_reads_rows_after_a_page_with_a_dropped_row_once() -> None:
    """The SDK leaves out a row it cannot parse, so a page in the middle can be short."""
    async def fetch(offset: int, limit: int) -> tuple[list[int], int]:
        return [row for row in range(6)[offset:offset + limit] if row != 1], 6

    assert [row async for rows, _ in iter_pages(fetch, limit=2) for row in rows] == [0, 2, 3, 4, 5]


async def test_find_item_goes_on_after_a_short_page_until_the_total() -> None:
    fetch = AsyncMock(side_effect=[(["a"], 6), (["c", "d"], 6), (["e", "f"], 6)])

    assert await find_item(fetch, lambda item: item == "f", limit=2) == "f"
    assert fetch.await_args_list == [call(0, 2), call(2, 2), call(4, 2)]


async def test_find_item_stops_at_the_page_with_the_match() -> None:
    fetch = AsyncMock(side_effect=[(["a", "b"], 9), (["c", "d"], 9)])

    assert await find_item(fetch, lambda item: item >= "c", limit=2) == "c"
    assert fetch.await_args_list == [call(0, 2), call(2, 2)]


async def test_find_item_returns_none_after_the_last_page() -> None:
    fetch = AsyncMock(side_effect=[(["a", "b"], 3), (["c"], 3)])

    assert await find_item(fetch, lambda item: item == "x", limit=2) is None
    assert fetch.await_count == 2
