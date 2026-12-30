"""Regression guard for the x-syno-tunnel-route header: only tunnel methods carry it.

APM rejects a request that carries the header when its operation is not a tunnel method. Two rules
keep the SDK from sending one:

- `_tunnel_get()` and `_tunnel_post()` (collections/_tunnel.py) refuse an operation that is not in
  the table of tunnel methods beside them, so any test that drives a collection method checks the
  operation it really sends, however its path was built.
- They are the only place that attaches the header. The scan below finds the header's name anywhere
  else in the SDK source.

What this cannot see: a wrong entry in the table, and a header name that is assembled at run time.
"""
from __future__ import annotations

import ast
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

import synology_apm.sdk as _sdk_pkg
from synology_apm.sdk.collections._tunnel import _tunnel_get, _tunnel_post
from tests.unit.sdk.conftest import make_session, patched_session

_SDK_DIR = Path(_sdk_pkg.__file__).parent
_HEADER = "x-syno-tunnel-route"
_HEADER_HOME = "collections/_tunnel.py"


def _header_uses(source: str) -> list[int]:
    """The lines of every string that names the header in code; comments and docstrings do not count."""
    tree = ast.parse(source)
    prose = {
        id(node.value) for node in ast.walk(tree)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    }
    return [
        node.lineno for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        and id(node) not in prose and _HEADER in node.value.lower()
    ]


def test_only_the_tunnel_module_attaches_the_header() -> None:
    uses = {
        path.relative_to(_SDK_DIR).as_posix(): lines
        for path in sorted(_SDK_DIR.rglob("*.py"))
        if (lines := _header_uses(path.read_text(encoding="utf-8")))
    }
    assert list(uses) == [_HEADER_HOME], (
        f"Send the request with _tunnel_get() or _tunnel_post() of {_HEADER_HOME} instead: {uses}"
    )


@pytest.mark.parametrize(("source", "expected"), [
    ('headers = {"x-syno-tunnel-route": namespace}', [1]),
    ('headers = {}\nheaders["X-Syno-Tunnel-Route"] = namespace', [2]),
    ('get(path, headers=dict([("x-syno-tunnel-route", namespace)]))', [1]),
    ('def f():\n    """Adds x-syno-tunnel-route."""\n    # x-syno-tunnel-route\n', []),
    ('headers = {"Accept": "application/json"}', []),
])
def test_scan_detects_the_header_in_code_only(source: str, expected: list[int]) -> None:
    assert _header_uses(source) == expected


@pytest.mark.parametrize("path", [
    "/api/v1/log/detail-log",
    "/portal/api/v1/portal/microsoft365/workloads/ns/uid/exchange/mail/versions/4/folders",
])
async def test_tunnel_get_routes_a_tunnel_method(path: str) -> None:
    session = make_session()
    get = AsyncMock(return_value={"total": 0})
    with patched_session(session, get=get):
        assert await _tunnel_get(session, "ns-1", path, params={"limit": 1}) == {"total": 0}
    get.assert_awaited_once_with(path, params={"limit": 1}, headers={_HEADER: "ns-1"})


async def test_tunnel_post_routes_a_tunnel_method() -> None:
    session = make_session()
    post = AsyncMock(return_value={"url": "u"})
    with patched_session(session, post=post):
        assert await _tunnel_post(session, "ns-1", "/api/v1/version/v-1/video:download", json={"a": 1}) == {"url": "u"}
    post.assert_awaited_once_with("/api/v1/version/v-1/video:download", json={"a": 1}, headers={_HEADER: "ns-1"})


@pytest.mark.parametrize(("method", "path"), [
    ("POST", "/api/v1/portal/vmm/open_in_vm"),
    ("GET", "/portal/api/v1/portal/activity/export/activities"),
    ("POST", "/api/v1/log/detail-log"),  # a tunnel method with GET only
    ("GET", "/api/v1/version/v-1/video:download"),  # a tunnel method with POST only
    ("POST", "/api/v1/version/v-1/extra/video:download"),
    ("GET", "/api/v1/log/detail-log/extra"),
])
async def test_tunnel_request_refuses_any_other_operation(method: str, path: str) -> None:
    session = make_session()
    send = AsyncMock()
    request = _tunnel_get if method == "GET" else _tunnel_post
    with patched_session(session, get=send, post=send), pytest.raises(ValueError, match="not a tunnel method"):
        await request(session, "ns-1", path)
    send.assert_not_called()
