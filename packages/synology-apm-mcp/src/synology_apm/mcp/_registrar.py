"""ToolRegistrar: single declarative call-site for mode-gated tool registration."""
from __future__ import annotations

import functools
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

from mcp.types import ToolAnnotations
from synology_apm.mcp._errors import raise_tool_error
from synology_apm.mcp._security import OperationMode, mode_allows

_F = TypeVar("_F", bound=Callable[..., Awaitable[Any]])


def _annotations_for(required_mode: OperationMode, *, destructive: bool, idempotent: bool) -> ToolAnnotations:
    """The hints of a tool, from its mode and what its registration declares.

    Raises:
        ValueError: A readonly tool is declared destructive or idempotent.
    """
    is_readonly = required_mode is OperationMode.READONLY
    if is_readonly and (destructive or idempotent):
        raise ValueError("A readonly tool is never destructive and is always idempotent: do not declare either.")
    # By their names in the protocol: the attribute names differ between the versions of the MCP
    # library this package can run with, which take an unknown name without an error.
    return ToolAnnotations.model_validate({
        "readOnlyHint": is_readonly,
        "destructiveHint": destructive,
        "idempotentHint": is_readonly or idempotent,
    })


def _with_structured_errors(fn: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    """Wrap a tool function so that every failure reaches the client as the standard error dict."""

    @functools.wraps(fn)
    async def tool(*args: Any, **kwargs: Any) -> Any:
        try:
            return await fn(*args, **kwargs)
        except ToolError:
            raise
        except Exception as exc:  # noqa: BLE001 -- tool boundary: every failure becomes a ToolError
            raise_tool_error(exc)

    return tool


class ToolRegistrar:
    """Wraps a FastMCP server + the current APM_MCP_MODE for tool registration.

    Every registered function is wrapped to convert its failures, so a tool body raises freely.

    `tool()` is used as `@registrar.tool(required_mode, description=...)` above
    a tool function, or called directly with `name=` for a dynamically named one.

    `destructive` declares a tool that goes through destructive_tool(), and `idempotent` one whose
    repeated call changes nothing more; both become hints to the client.

    required_modes records every tool considered — registered or not — before
    the mode_allows() check runs, so a single register() pass yields a complete
    {tool_name: required_mode} table (see _server.py::tool_required_modes()).

    A mode is an OperationMode or its name; an unknown name raises a ValueError.
    """

    def __init__(self, server: FastMCP, mode: str) -> None:
        self._server = server
        self._mode = OperationMode(mode)
        self.required_modes: dict[str, OperationMode] = {}

    def tool(
        self,
        required_mode: str = OperationMode.READONLY,
        *,
        name: str | None = None,
        destructive: bool = False,
        idempotent: bool = False,
        description: str,
    ) -> Callable[[_F], _F]:
        required = OperationMode(required_mode)
        annotations = _annotations_for(required, destructive=destructive, idempotent=idempotent)

        def decorate(fn: _F) -> _F:
            tool_name = name if name is not None else fn.__name__
            self.required_modes[tool_name] = required
            if mode_allows(required, self._mode):
                if name is not None:
                    fn.__name__ = name
                self._server.tool(description=description, annotations=annotations)(_with_structured_errors(fn))
            return fn

        return decorate
