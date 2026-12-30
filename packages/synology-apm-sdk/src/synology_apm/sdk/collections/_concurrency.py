"""Concurrent requests, one per item, with a bound on how many are in flight."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from typing import TypeVar

_T = TypeVar("_T")
_R = TypeVar("_R")

_MAX_IN_FLIGHT = 8


async def _map_concurrently(func: Callable[[_T], Awaitable[_R]], items: Iterable[_T]) -> list[_R]:
    """Await func(item) for every item, at most _MAX_IN_FLIGHT at a time; return the results in input order.

    Raises what asyncio.gather() raises: the first exception, at once. The remaining calls are not
    cancelled then, and those still waiting for their turn are made. Cancelling the caller cancels
    them all.
    """
    slots = asyncio.Semaphore(_MAX_IN_FLIGHT)

    async def call(item: _T) -> _R:
        async with slots:
            return await func(item)

    return await asyncio.gather(*(call(item) for item in items))
