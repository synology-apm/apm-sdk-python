"""Requests that the APM host passes on to the backup server owning a namespace (tunnel methods).

The x-syno-tunnel-route header names that server. An operation is a tunnel method when the service
that serves it has a name ending in "Tunnel". APM answers HTTP 400 to any other operation that
carries the header; a tunnel method sent without it is not refused, but runs on the management
server.
"""
from __future__ import annotations

from typing import Any

from .._transport import WebAPISession

# The tunnel methods the SDK calls, "{}" standing for one path segment. The API description shows the
# service in the operation's operationId (for example AEMTunnel_ConnectToVM); add an operation only
# when that service's name ends in "Tunnel".
_TUNNEL_METHODS = (
    ("GET", "/api/v1/log/aem-log"),
    ("GET", "/api/v1/log/connection-log"),
    ("GET", "/api/v1/log/detail-log"),
    ("GET", "/api/v1/log/drive-log"),
    ("GET", "/api/v1/log/general-log"),
    ("POST", "/api/v1/portal/entries:download"),
    ("POST", "/api/v1/portal/microsoft365/cancel/export"),
    ("GET", "/api/v1/portal/microsoft365/workloads/{}/{}/exchange/mail/versions/{}/folders"),
    ("POST", "/api/v1/portal/microsoft365/workloads/{}/{}/exchange/mail/versions/{}/start_export"),
    ("POST", "/api/v1/portal/vmm/connect_to_vm"),
    ("GET", "/api/v1/portal/vmm/gen_mac"),
    ("GET", "/api/v1/portal/vmm/list_basic"),
    ("POST", "/api/v1/portal/vmm/list_repo"),
    ("GET", "/api/v1/portal/vmm/list_resource"),
    ("POST", "/api/v1/portal/vmm/list_spec"),
    ("POST", "/api/v1/version/{}/video:download"),
)


def _route_headers(namespace: str, method: str, path: str) -> dict[str, str]:
    """The header that routes this request; ValueError when the operation is not a tunnel method."""
    # The portal serves the same operations under a "/portal" prefix.
    segments = path.removeprefix("/portal").split("/")
    for tunnel_method, template in _TUNNEL_METHODS:
        expected = template.split("/")
        if (
            method == tunnel_method
            and len(segments) == len(expected)
            and all(want in ("{}", got) for want, got in zip(expected, segments, strict=True))
        ):
            return {"x-syno-tunnel-route": namespace}
    raise ValueError(f"{method} {path} is not a tunnel method; send it without a tunnel route.")


async def _tunnel_get(
    session: WebAPISession,
    namespace: str,
    path: str,
    *,
    params: dict[str, Any] | list[tuple[str, str | int]] | None = None,
) -> Any:
    """Send a GET request to the backup server owning `namespace`."""
    return await session.get(path, params=params, headers=_route_headers(namespace, "GET", path))


async def _tunnel_post(session: WebAPISession, namespace: str, path: str, *, json: Any = None) -> Any:
    """Send a POST request to the backup server owning `namespace`."""
    return await session.post(path, json=json, headers=_route_headers(namespace, "POST", path))
