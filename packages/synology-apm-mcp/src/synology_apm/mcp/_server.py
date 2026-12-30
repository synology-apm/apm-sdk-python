"""MCP server factory and entry point."""
from __future__ import annotations

import copy
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastmcp import FastMCP

from synology_apm.mcp import resources
from synology_apm.mcp._connection import APMConnection, DeferredClient
from synology_apm.mcp._middleware import ArgumentErrorMiddleware
from synology_apm.mcp._registrar import ToolRegistrar
from synology_apm.mcp._security import OperationMode
from synology_apm.mcp.tools import activity, gws, infra, log, m365, machine, plans, workload
from synology_apm.sdk import APMClient, APMError, ResolvedConnection


def _register_tools(registrar: ToolRegistrar) -> None:
    infra.register(registrar)
    workload.register(registrar)
    machine.register(registrar)
    m365.register(registrar)
    gws.register(registrar)
    plans.register(registrar)
    activity.register(registrar)
    log.register(registrar)


def _register_resources(server: FastMCP) -> None:
    resources.register(server)


def create_server(mode: str = OperationMode.OPERATOR, *, lifespan: Callable[[FastMCP], Any] | None = None) -> FastMCP:
    """Create a FastMCP server with every tool/resource registered.

    lifespan yields the ``{"apm": client}`` the tools use (see build_lifespan()); without it no
    tool can be called.

    Raises:
        ValueError: mode is not an operation mode.
    """
    server = FastMCP("synology-apm", lifespan=lifespan, middleware=[ArgumentErrorMiddleware()])
    _register_tools(ToolRegistrar(server, mode))
    _register_resources(server)
    return server


def tool_required_modes() -> dict[str, OperationMode]:
    """Return {tool_name: required_mode} for every tool the server can register.

    The coverage check compares the manifest with it.
    """
    registrar = ToolRegistrar(FastMCP("synology-apm"), OperationMode.ADMIN)
    _register_tools(registrar)
    return dict(registrar.required_modes)


def build_lifespan(
    resolved: ResolvedConnection, *, debug: bool, config_error: APMError | None = None
) -> Callable[[FastMCP], Any]:
    """Build the lifespan callable used by run(): one APMClient for the server's lifetime.

    The server serves whether or not it can connect. If the connect at startup fails (bad
    credentials, unreachable host, SSL error, the host is not the primary APM management server,
    or two-factor authentication is required and no valid trusted device is on file for this
    profile), tools and resources get a DeferredClient, and each call fails with the reason as a
    structured error, after trying to connect again if that can help (see APMConnection). With
    config_error (no usable connection settings were found) there is nothing to connect with, so
    every call fails with that error.

    MCP never prompts for a two-factor code itself; it only ever supplies whatever trusted-device
    id the resolved profile already has on file (registered via synology-apm-cli's ``config set``).
    """

    @asynccontextmanager
    async def lifespan(server: FastMCP) -> AsyncIterator[dict[str, Any]]:
        if config_error is not None:
            async def unconfigured() -> APMClient:
                raise copy.copy(config_error)  # raising one object repeatedly would grow its traceback

            yield {"apm": DeferredClient(unconfigured)}
            return
        client = APMClient(
            resolved.host, resolved.username, resolved.password,
            device_id=resolved.device_id or None,
            verify_ssl=resolved.verify_ssl, debug=debug,
        )
        connection = APMConnection(client)
        apm: APMClient | DeferredClient
        try:
            # Only the connect is guarded: an error raised after the yield must propagate, since
            # a lifespan may yield only once.
            try:
                apm = await connection.acquire()
            except APMError:
                apm = DeferredClient(connection.acquire)
            yield {"apm": apm}
        finally:
            await connection.close()

    return lifespan


def run(  # pragma: no cover
    resolved: ResolvedConnection,
    *,
    debug: bool,
    mode: str,
    config_error: APMError | None = None,
) -> None:
    """Create a server with a persistent APMClient lifespan and run it (stdio transport)."""
    lifespan = build_lifespan(resolved, debug=debug, config_error=config_error)
    server = create_server(mode, lifespan=lifespan)
    # FastMCP's banner comes with a check for a newer FastMCP on PyPI: the server contacts APM only.
    server.run(show_banner=False)
