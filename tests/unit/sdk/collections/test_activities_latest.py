"""Unit tests for get_latest_by_workload_name() of both activity collections, over several pages."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from synology_apm.sdk.collections.activities import BackupActivityCollection, RestoreActivityCollection
from synology_apm.sdk.exceptions import ResourceNotFoundError
from tests.unit.sdk.conftest import (
    assert_resource_error,
    make_backup_activity_raw,
    make_restore_activity_raw,
    make_session,
    patched_session,
)

NAME = "CORP-PC"
PAGE = 50

_Collection = type[BackupActivityCollection] | type[RestoreActivityCollection]
_MakeRaw = Callable[..., dict[str, Any]]

both_collections = pytest.mark.parametrize(("collection_class", "make_raw"), [
    (BackupActivityCollection, make_backup_activity_raw),
    (RestoreActivityCollection, make_restore_activity_raw),
], ids=["backup", "restore"])


class FakeActivities:
    """Answers the activity list requests from an ongoing and a history list, one page at a time."""

    def __init__(
        self, *, ongoing: list[dict[str, Any]], history: list[dict[str, Any]], total: int | None = None,
    ) -> None:
        self._lists = {"RECENT": ongoing, "HISTORY": history}
        self._total = total  # reported for both lists instead of their real lengths
        self.pages: list[tuple[str, int]] = []  # (list, offset) of each list request

    async def get(self, path: str, params: Any = None, headers: Any = None) -> dict[str, Any]:
        if not path.endswith("/activities"):
            return {}  # the details and logs of the match
        assert params == [
            ("listMethod", params[0][1]),
            ("offset", params[1][1]),
            ("limit", PAGE),
            ("orderBy", "ORDER_BY_START_TIME"),
            ("orderDirection", "ORDER_DIRECTION_DESC"),
            ("keyword", NAME),
        ]
        method, offset = params[0][1], params[1][1]
        self.pages.append((method, offset))
        rows = self._lists[method]
        return {"activities": rows[offset:offset + PAGE], "total": len(rows) if self._total is None else self._total}


def _others(make_raw: _MakeRaw, count: int) -> list[dict[str, Any]]:
    """Activities the keyword also finds, of workloads with a longer name."""
    return [make_raw(uid=f"other-{i}", spec={"workloadName": f"{NAME}-{i}"}) for i in range(count)]


def _match(make_raw: _MakeRaw, uid: str) -> dict[str, Any]:
    return make_raw(uid=uid, spec={"workloadName": NAME.lower()})


@both_collections
async def test_finds_the_match_behind_a_page_of_other_names(
    collection_class: _Collection, make_raw: _MakeRaw,
) -> None:
    """A match on the second history page is found, and nothing after its page is requested."""
    server = FakeActivities(
        ongoing=[], history=[*_others(make_raw, PAGE), _match(make_raw, "latest"), *_others(make_raw, PAGE)],
    )
    session = make_session()
    with patched_session(session, get=server.get):
        activity = await collection_class(session).get_latest_by_workload_name(NAME)

    assert activity.activity_id == "latest"
    assert server.pages == [("RECENT", 0), ("HISTORY", 0), ("HISTORY", PAGE)]


@both_collections
async def test_prefers_an_ongoing_match_on_a_later_page_to_history(
    collection_class: _Collection, make_raw: _MakeRaw,
) -> None:
    """The ongoing list is read to its end before history."""
    server = FakeActivities(
        ongoing=[*_others(make_raw, PAGE), _match(make_raw, "ongoing")], history=[_match(make_raw, "older")],
    )
    session = make_session()
    with patched_session(session, get=server.get):
        activity = await collection_class(session).get_latest_by_workload_name(NAME)

    assert activity.activity_id == "ongoing"
    assert server.pages == [("RECENT", 0), ("RECENT", PAGE)]


@both_collections
async def test_raises_not_found_after_the_end_of_both_lists(
    collection_class: _Collection, make_raw: _MakeRaw,
) -> None:
    server = FakeActivities(ongoing=_others(make_raw, PAGE + 1), history=_others(make_raw, PAGE * 2))
    session = make_session()
    with patched_session(session, get=server.get), pytest.raises(ResourceNotFoundError) as exc_info:
        await collection_class(session).get_latest_by_workload_name(NAME)

    assert_resource_error(exc_info, resource_type="Activity", resource_id=NAME)
    assert server.pages == [("RECENT", 0), ("RECENT", PAGE), ("HISTORY", 0), ("HISTORY", PAGE)]


@both_collections
async def test_stops_at_an_empty_page_when_the_total_is_too_large(
    collection_class: _Collection, make_raw: _MakeRaw,
) -> None:
    """Each list ends at its first empty page, although the reported total promises more."""
    server = FakeActivities(ongoing=_others(make_raw, 30), history=_others(make_raw, 30), total=100_000)
    session = make_session()
    with patched_session(session, get=server.get), pytest.raises(ResourceNotFoundError) as exc_info:
        await collection_class(session).get_latest_by_workload_name(NAME)

    assert_resource_error(exc_info, resource_type="Activity", resource_id=NAME)
    assert server.pages == [("RECENT", 0), ("RECENT", PAGE), ("HISTORY", 0), ("HISTORY", PAGE)]
