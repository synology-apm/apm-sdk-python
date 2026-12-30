"""The paginated result returned by collection list methods."""
from __future__ import annotations

from typing import Generic, NamedTuple, TypeVar

_T = TypeVar("_T")


class ListResult(NamedTuple, Generic[_T]):
    """Paginated list result; unpacks positionally as `(items, total)`.

    Attributes:
        items: The page of items returned.
        total: Total count of all matching items, or None when the underlying
               data source cannot report a reliable count (see the calling
               method's docstring for when that applies).
    """

    items: list[_T]
    total: int | None
