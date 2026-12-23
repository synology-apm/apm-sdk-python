"""Security utilities: operation mode, audit log, and destructive-tool confirmation."""
from __future__ import annotations

import asyncio
import json
import os
import sys
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, TypeVar, overload

from synology_apm.mcp._errors import ToolResult, raise_tool_error

_T = TypeVar("_T")

_LEVELS: dict[str, int] = {"readonly": 0, "operator": 1, "admin": 2}

DESTRUCTIVE_PREVIEW_SUFFIX = "When confirm=false (default), returns a preview. Pass confirm=true to execute."
"""Append to a destructive tool's description= so every confirm/preview tool
documents the same confirm=false/true contract in the same words, instead of
each call site retyping (and risking drift from) this sentence."""


def mode_allows(required: str, current: str) -> bool:
    """Return True when current mode is at least as permissive as required."""
    return _LEVELS.get(current, 0) >= _LEVELS.get(required, 0)


def audit_log(action: str, params: dict[str, Any], outcome: str) -> None:
    """Append one JSON line to the audit log file, if APM_MCP_AUDIT_LOG is set."""
    log_path = os.environ.get("APM_MCP_AUDIT_LOG", "")
    if not log_path:
        return
    entry = {
        "ts": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tool": action,
        "params": params,
        "outcome": outcome,
    }
    try:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    except OSError as exc:
        print(f"Warning: audit log write failed: {exc}", file=sys.stderr)


def confirm_or_preview(action: str, target: dict[str, Any], warning: str) -> dict[str, Any]:
    """Return a dry-run preview dict (no execution)."""
    return {
        "preview": True,
        "action": action,
        "target": target,
        "warning": warning,
    }


@overload
async def run_audited_tool(coro: Awaitable[ToolResult | None], action: str, params: dict[str, Any]) -> ToolResult: ...
@overload
async def run_audited_tool(coro: Awaitable[_T], action: str, params: dict[str, Any]) -> _T: ...
async def run_audited_tool(coro: Awaitable[Any], action: str, params: dict[str, Any]) -> Any:
    """Await an audited coroutine (a mutation or an access grant), log the outcome, return the result.

    The result is returned as-is ({} when the coroutine returns None), so a tool can
    return a non-dict content type such as an image. Raises a ToolError (via
    raise_tool_error()) on exception, after audit-logging the failure.
    """
    try:
        result = await coro
        await asyncio.to_thread(audit_log, action, params, "ok")
        return result if result is not None else {}
    except Exception as exc:
        await asyncio.to_thread(audit_log, action, params, f"error: {type(exc).__name__}")
        raise_tool_error(exc)


async def destructive_tool(
    confirm: bool,
    action: str,
    warning: str,
    resolve_coro: Awaitable[Any],
    preview_target_fn: Callable[[Any], dict[str, Any]],
    execute_fn: Callable[[Any], Awaitable[ToolResult | None]],
    params: dict[str, Any],
) -> ToolResult:
    """Generic handler for admin+confirm tools: resolve → preview-or-execute.

    The resolve step and preview-building step are both wrapped in try/except
    so a ResourceNotFoundError during lookup, or any failure while building the
    preview, raises our standardized ToolError rather than propagating
    unhandled. When confirm=False, returns a dry-run preview. When confirm=True,
    calls execute_fn(target) via run_audited_tool().

    A resolve/preview failure is audit-logged only when confirm=True: that is
    an attempted action that failed, matching the outcome recorded for an
    execute-time failure. A confirm=False failure never attempted anything
    (only a preview was requested), so it is not logged.
    """
    try:
        target = await resolve_coro
        if not confirm:
            return confirm_or_preview(action, preview_target_fn(target), warning)
    except Exception as exc:
        if confirm:
            await asyncio.to_thread(audit_log, action, params, f"error: {type(exc).__name__}")
        raise_tool_error(exc)
    return await run_audited_tool(execute_fn(target), action, params)
