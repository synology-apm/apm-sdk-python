"""Error handling utilities for MCP tool and resource handlers."""
from __future__ import annotations

import json
import re
import sys
from collections.abc import Awaitable, Callable
from typing import Any, NoReturn, TypeAlias, TypeVar

from fastmcp.exceptions import ToolError
from pydantic import ValidationError

from synology_apm.sdk import (
    APMError,
    MachineOsType,
    MachineTaskScope,
    MachineWorkloadType,
    RetentionType,
    SandboxSettingsError,
    ScheduleFrequency,
    classify_error,
)

_T = TypeVar("_T")

ToolResult: TypeAlias = dict[str, Any]
"""The structured result every MCP tool returns; FastMCP derives each tool's outputSchema
from this annotation and populates structuredContent from the returned dict directly."""

RESTART_HINT = (
    "Correct the connection settings or credentials, then restart the MCP server, which reads "
    "them only when it starts: run `uvx synology-apm-cli config set --profile <name>` "
    "(<name> is the profile the server uses: APM_PROFILE, else default), or if configured directly "
    "via environment variables, fix APM_HOST/APM_USERNAME/APM_PASSWORD (or select a different "
    "configured profile via APM_PROFILE). If two-factor authentication is required, the same command "
    "completes the two-factor prompt and registers a trusted device. Until then every call fails, and an "
    "account can be locked after repeated rejected sign-ins."
)
"""Hint added to the error dict when no connection is possible with the current settings."""

RETRY_HINT = (
    "Check that the APM server is reachable, then call again: the MCP server reconnects by "
    "itself. If its address is wrong or its certificate is not trusted, correct the connection "
    "settings instead (run `uvx synology-apm-cli config set --profile <name>`, or if configured directly via "
    "environment variables, fix APM_HOST/APM_NO_VERIFY_SSL) and restart the MCP server, which "
    "reads them only when it starts."
)
"""Hint added to the error dict of a connection failure that can pass by itself."""

_CONNECTION_HINTS = {
    "authentication_error": RESTART_HINT,
    "otp_required": RESTART_HINT,
    "otp_incorrect": RESTART_HINT,
    "not_management_server": RESTART_HINT,
    "connection_timeout": RETRY_HINT,
    "ssl_error": RETRY_HINT,
    "connection_error": RETRY_HINT,
}


class InvalidArgumentError(ValueError):
    """An argument a tool cannot accept.

    ``argument`` is the tool parameter's name, or the path of the part at fault inside it
    (``plan.tasks[0].os_type``).
    """

    def __init__(self, argument: str, message: str) -> None:
        super().__init__(message)
        self.argument = argument


def invalid_argument_from(
    exc: ValidationError, root: str = "", explain: Callable[[tuple[int | str, ...], str], str] | None = None
) -> InvalidArgumentError:
    """Name the arguments a pydantic validation error is about.

    ``root`` is the parameter the validated value came from; without it, the value is the
    arguments object itself. ``explain`` turns a problem's location and pydantic's words for it into
    the words to use. The rejected values are left out of the message, because an
    argument can be a secret.
    """
    problems = [
        (argument_path(root, error["loc"]), explain(error["loc"], error["msg"]) if explain else error["msg"])
        for error in exc.errors(include_url=False, include_context=False, include_input=False)
    ]
    message = "; ".join(f"{path}: {problem}" if path else problem for path, problem in problems)
    return InvalidArgumentError(problems[0][0], message)


# What pydantic puts after the name of a parameter that takes a workload key of any category: the
# category whose key model it applied. It is not part of what the caller sent. It always leads to a
# field of the key, so a category that ends a path is an unknown field the caller gave.
_WORKLOAD_KEY_TAGS = {"machine", "m365", "gws"}


def argument_path(root: str, location: tuple[int | str, ...]) -> str:
    """Name a part of a parameter: ``plan.tasks[0].os_type``."""
    if not root and len(location) > 2 and location[0] == "workload" and location[1] in _WORKLOAD_KEY_TAGS:
        location = (location[0], *location[2:])
    path = root
    for part in location:
        if isinstance(part, int):
            path += f"[{part}]"
        else:
            path += f".{part}" if path else part
    return path


def describe(exc: Exception) -> str:
    """Name an exception by its type, with its message if it has one."""
    name, message = type(exc).__name__, str(exc)
    return f"{name}: {message}" if message else name


def log_error(msg: str) -> None:
    """Print an error message to stderr without exiting."""
    print(f"Error: {msg}", file=sys.stderr)


def startup_error(msg: str) -> NoReturn:
    """Print an error message to stderr and exit with status 1."""
    log_error(msg)
    sys.exit(1)


# How the SDK begins the message of each connection failure it reports as a plain APIError.
_CONNECTION_FAILURE_PREFIXES = (
    "Cannot connect to ",
    "The connection was refused",
    "The sandbox console refused the connection",
    "The sandbox console connection closed",
)


def _classify_unclassified(exc: APMError) -> str:
    """Give an unclassified APIError (connection/SSL failures) a specific code.

    Mirrors the CLI's message-prefix handling in cli/errors.py::handle_apm_error():
    classify_error() leaves a bare APIError to each consumer's own fallback.
    """
    msg = exc.message
    if msg.startswith("SSL certificate verification failed"):
        return "ssl_error"
    if msg.startswith(_CONNECTION_FAILURE_PREFIXES):
        return "connection_error"
    return "apm_error"


# What an SDK message tells its caller to do or use, in the terms of the tools.
_REWORDED = {
    "poll list() until status changes from PREPARING":
        "call list_m365_exports until its status is no longer preparing",
    "see get_resources()": "see get_machine_sandbox_resources",
    "identical MachineTaskConfig": "identical task",
    "scope=None": "scope=null",
    "use_main_schedule=False": "use_main_schedule=false",
}

# The names of enum members in the SDK's checks of a request, which tools take and return as values.
_VALUES_BY_NAME: dict[str, str] = {
    member.name: member.value
    for enum in (ScheduleFrequency, RetentionType, MachineTaskScope, MachineWorkloadType, MachineOsType)
    for member in enum
}
_ENUM_NAME = re.compile(rf"\b(?:{'|'.join(_VALUES_BY_NAME)})\b")
_ENUM_REPR = re.compile(r"<\w+\.\w+: '(\w+)'>")


def _in_tool_terms(message: str) -> str:
    """Replace what names an SDK method or class in a message of the SDK."""
    for text, replacement in _REWORDED.items():
        message = message.replace(text, replacement)
    return message


def _check_in_tool_terms(message: str) -> str:
    """The same for the message of a check the SDK makes on a request, which also names enum members."""
    message = _ENUM_REPR.sub(r"\1", _in_tool_terms(message))
    return _ENUM_NAME.sub(lambda name: _VALUES_BY_NAME[name.group()], message)


def sdk_error_to_dict(exc: Exception) -> dict[str, Any]:
    """Convert an SDK exception to a standardized error dict.

    An invalid argument also carries ``argument``, the parameter (or the path inside it) the
    error is about. A sandbox settings error carries ``field`` and ``other_field`` instead: the
    setting(s) the error is about, keyed like the sandbox settings object. A message of the SDK that
    names one of its methods or enum members names the tool or the value instead. An exception
    without a message is reported by its type name.
    """
    result = _error_dict(exc)
    return result if result["message"] else {**result, "message": type(exc).__name__}


def _error_dict(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, APMError):
        code = classify_error(exc) or _classify_unclassified(exc)
        result = {"error": code, **exc.to_dict(), "message": _in_tool_terms(exc.message)}
        if code in _CONNECTION_HINTS:
            result["hint"] = _CONNECTION_HINTS[code]
        return result
    if isinstance(exc, SandboxSettingsError):
        return {"error": "invalid_argument", **exc.to_dict(), "message": _in_tool_terms(exc.message)}
    if isinstance(exc, InvalidArgumentError):
        return {"error": "invalid_argument", "argument": exc.argument, "message": str(exc)}
    if isinstance(exc, ValueError):
        return {"error": "invalid_argument", "message": _check_in_tool_terms(str(exc))}
    return {"error": "unexpected_error", "message": str(exc)}


def raise_tool_error(exc: Exception) -> NoReturn:
    """Raise a ToolError carrying the JSON-encoded standardized error dict as its message.

    FastMCP passes an explicitly raised ToolError through untouched, as isError=true.
    """
    raise ToolError(json.dumps(sdk_error_to_dict(exc), ensure_ascii=False)) from exc


async def run_resource(coro: Awaitable[_T], serializer: Callable[[_T], ToolResult]) -> ToolResult:
    """Await a resource's coroutine and serialize the result; every failure becomes a ToolError."""
    try:
        return serializer(await coro)
    except Exception as exc:  # noqa: BLE001 -- resource boundary: every failure becomes a ToolError
        raise_tool_error(exc)
