"""Unit tests for the SDK smoke tool's API trace (tests/smoke/sdk/_trace.py)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from aiointercept import aiointercept

from synology_apm.sdk.exceptions import ResourceNotFoundError
from tests.smoke.sdk._trace import install_trace
from tests.unit.sdk.conftest import BASE_URL, LOGIN_OK, LOGIN_URL, LOGOUT_OK, make_session


async def test_trace_has_one_line_per_call_also_when_retried_after_a_401(tmp_path: Path) -> None:
    session = make_session()
    path = tmp_path / "api_trace.jsonl"
    with install_trace(session, path):
        async with aiointercept(mock_external_urls=True) as m:
            m.get(LOGIN_URL, payload=LOGIN_OK, repeat=True)
            m.get(f"{BASE_URL}/x?id=1", status=401)
            m.get(f"{BASE_URL}/x?id=1", payload={"ok": True})
            m.get(f"{BASE_URL}/missing", status=404)
            m.get(f"{BASE_URL}/api/v1/preference/logout", payload=LOGOUT_OK)
            await session.connect()
            await session.get("/x", params={"id": "1"})
            with pytest.raises(ResourceNotFoundError):
                await session.get("/missing")
            await session.disconnect()

    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [(line["seq"], line["kind"], line.get("path")) for line in lines] == [
        (1, "login", None), (2, "login", None), (3, "api", "/x"), (4, "api", "/missing"),
        (5, "api", "/api/v1/preference/logout"),
    ]
    assert lines[2]["params"] == {"id": "1"}
    assert lines[2]["result"] == {"type": "data", "status": None, "data": {"ok": True}}
    assert (lines[3]["result"]["error_class"], lines[3]["result"]["status"]) == ("ResourceNotFoundError", 404)
