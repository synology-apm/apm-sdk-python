"""Server middleware around the tool calls."""
from __future__ import annotations

from typing import Any

from fastmcp.exceptions import ValidationError as ArgumentValidationError
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from pydantic import ValidationError

from synology_apm.mcp._errors import invalid_argument_from, raise_tool_error


class ArgumentErrorMiddleware(Middleware):
    """Report arguments that do not match a tool's schema in the standard error form.

    FastMCP checks them before it calls the tool's function, so the conversion ToolRegistrar
    adds to every tool does not see these failures.
    """

    async def on_call_tool(self, context: MiddlewareContext[Any], call_next: CallNext[Any, Any]) -> Any:
        try:
            return await call_next(context)
        except (ArgumentValidationError, ValidationError) as exc:
            cause = exc if isinstance(exc, ValidationError) else exc.__cause__
            raise_tool_error(invalid_argument_from(cause) if isinstance(cause, ValidationError) else exc)
