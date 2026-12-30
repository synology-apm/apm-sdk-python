"""Console traffic: requests to the hosts a sandbox console link authorizes (private module).

The caller passes the client to use, one that keeps no cookies.
"""
from __future__ import annotations

import time
import weakref
from collections.abc import Mapping

import aiohttp

from .._redact import _redact
from ..exceptions import APIError, PermissionDeniedError
from .errors import CONNECTION_ERRORS, connection_error, origin_of
from .trace import Trace


async def fetch_cookies(
    client: aiohttp.ClientSession, url: str, *, shown: str, ssl: bool, trace: Trace,
) -> tuple[int, dict[str, str]]:
    """Implement WebAPISession.fetch_cookies() on client."""
    req_id = trace.next_id()
    if trace.enabled:
        trace.request(req_id, "GET", shown)
    start = time.monotonic()
    try:
        async with client.get(url, ssl=ssl) as resp:
            await resp.read()
            status = resp.status
            cookies = {k: m.value for r in (*resp.history, resp) for k, m in r.cookies.items()}
    except CONNECTION_ERRORS as exc:
        raise connection_error(exc, origin_of(url), url=url) from None
    if trace.enabled:
        trace.response(req_id, status, None, method="GET", url=shown, duration=time.monotonic() - start)
    return status, cookies


async def ws_connect(
    client: aiohttp.ClientSession,
    url: str,
    *,
    params: Mapping[str, str],
    cookies: Mapping[str, str],
    ssl: bool,
    trace: Trace,
    websockets: weakref.WeakSet[aiohttp.ClientWebSocketResponse],
) -> aiohttp.ClientWebSocketResponse:
    """Implement WebAPISession.ws_connect() on client; add the opened WebSocket to websockets."""
    if trace.enabled:
        trace.request(trace.next_id(), "WEBSOCKET", url, params=_redact(dict(params)))
    headers = {"Cookie": "; ".join(f"{k}={v}" for k, v in cookies.items())} if cookies else None
    try:
        ws = await client.ws_connect(
            url, params=dict(params), headers=headers, protocols=("binary",),
            ssl=ssl, max_msg_size=0,
        )
    except aiohttp.WSServerHandshakeError as exc:
        # Not chained: its text names the URL, whose query carries the console link's id.
        if exc.status == 403:
            raise PermissionDeniedError("Permission denied", error_code=403) from None
        raise APIError(f"The connection was refused (HTTP {exc.status}).", error_code=exc.status) from None
    except CONNECTION_ERRORS as exc:
        raise connection_error(exc, origin_of(url), url=url) from None
    websockets.add(ws)
    return ws
