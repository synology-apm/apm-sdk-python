"""Security utilities: operation mode, audit log, and destructive-tool confirmation."""
from __future__ import annotations

import asyncio
import json
import os
import sys
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, TypeVar

from pydantic import BaseModel

from synology_apm.mcp._errors import ToolResult, raise_tool_error
from synology_apm.mcp._helpers import is_given

_T = TypeVar("_T")


class OperationMode(StrEnum):
    """How much the server may do, from the least to the most permissive mode.

    The one definition of the modes. Constructing it from an unknown name raises a ValueError
    that lists the modes.
    """

    READONLY = "readonly"
    OPERATOR = "operator"
    ADMIN = "admin"

    @classmethod
    def _missing_(cls, value: object) -> OperationMode:
        raise ValueError(f"{value!r} is not an operation mode. Choose one of: {', '.join(cls)}")

DESTRUCTIVE_PREVIEW_SUFFIX = "When confirm=false (default), returns a preview. Pass confirm=true to execute."
"""End of every destructive tool's description=."""


def mode_allows(required: str, current: str) -> bool:
    """Return True when current mode is at least as permissive as required.

    Raises:
        ValueError: Either is not an operation mode.
    """
    order = list(OperationMode)
    return order.index(OperationMode(current)) >= order.index(OperationMode(required))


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


_IDENTIFYING_NAMES = frozenset({
    "category", "domain", "workload_type", "storage_type", "uid", "rule_uid", "identifier", "name",
    "vault_name", "account_name", "export_name", "endpoint", "host_ip",
})
_IDENTIFYING_SUFFIXES = ("_id", "namespace")
_SECRET_PARTS = ("key", "secret", "password")
# Not identifying, and recorded all the same: whether a destructive call was confirmed, and the
# whole content of a change that names nothing else.
_ALSO_RECORDED = frozenset({"confirm", "include_unlicensed_accounts", "include_archived_accounts"})


def audit_params(**arguments: Any) -> dict[str, Any]:
    """Build an audit record's params from a tool's arguments, as the caller gave them.

    Pass every argument that names something or holds an object. Of these, a scalar is recorded
    when its name identifies what the call acts on and it is given (see is_given()). An object is
    recorded as an object of the same nesting with only its identifying values, so one without any
    is {}. Nothing whose name says it is a key, a secret or a password is recorded.
    """
    params: dict[str, Any] = {}
    for name, value in arguments.items():
        if isinstance(value, BaseModel):
            value = value.model_dump(mode="json", exclude_unset=True)
        if isinstance(value, Mapping):
            params[name] = _identifying_part(value)
        elif (_identifies(name) or name in _ALSO_RECORDED) and is_given(value):
            params[name] = value
    return params


def _identifying_part(value: Mapping[str, Any]) -> dict[str, Any]:
    """The identifying values of an object, at every depth, without null ones; a list of objects keeps one entry per
    item."""
    part: dict[str, Any] = {}
    for name, child in value.items():
        if _is_secret(name):
            continue
        if isinstance(child, Mapping):
            if nested := _identifying_part(child):
                part[name] = nested
        elif isinstance(child, list):
            if child and all(isinstance(item, Mapping) for item in child):
                part[name] = [_identifying_part(item) for item in child]
        elif child is not None and _identifies(name):
            part[name] = child
    return part


def _identifies(name: str) -> bool:
    return not _is_secret(name) and (name in _IDENTIFYING_NAMES or name.endswith(_IDENTIFYING_SUFFIXES))


def _is_secret(name: str) -> bool:
    return any(part in name for part in _SECRET_PARTS)


def confirm_or_preview(action: str, target: dict[str, Any], warning: str) -> dict[str, Any]:
    """Build the preview a destructive tool returns without confirm."""
    return {
        "preview": True,
        "action": action,
        "target": target,
        "warning": warning,
    }


def _record(action: str, params: dict[str, Any], outcome: str) -> asyncio.Future[None]:
    """Start writing an audit record in a thread; await the result to wait for it.

    Once started, the write is finished whether or not it is awaited, and even if the awaiting call
    is cancelled.
    """
    return asyncio.shield(asyncio.get_running_loop().run_in_executor(None, audit_log, action, params, outcome))


async def run_audited_tool(coro: Awaitable[_T], action: str, params: dict[str, Any]) -> _T:
    """Await an audited coroutine (a mutation or an access grant), log the outcome, return the result.

    The result is returned as-is, so a tool can return a non-dict content type such as an
    image. A failure is logged too, then raised as a ToolError. So is a cancelled call, which stays
    cancelled: what it had already asked of APM is not undone.
    """
    try:
        result = await coro
    except asyncio.CancelledError as exc:
        _record(action, params, f"error: {type(exc).__name__}")  # not awaited: a cancelled call may not wait
        raise
    except Exception as exc:  # noqa: BLE001 -- tool boundary: every failure is audited and becomes a ToolError
        await _record(action, params, f"error: {type(exc).__name__}")
        raise_tool_error(exc)
    await _record(action, params, "ok")
    return result


async def destructive_tool(
    confirm: bool,
    action: str,
    warning: str,
    resolve_coro: Awaitable[Any],
    preview_target_fn: Callable[[Any], dict[str, Any]],
    execute_fn: Callable[[Any], Awaitable[ToolResult]],
    params: dict[str, Any],
) -> ToolResult:
    """Shared body of the tools with a confirm parameter: resolve, then preview or execute.

    A failure to resolve, or a cancellation meanwhile, is audit-logged only with confirm=True: without
    it, only a preview was requested and no action was attempted.
    """
    try:
        target = await resolve_coro
        if not confirm:
            return confirm_or_preview(action, preview_target_fn(target), warning)
    except asyncio.CancelledError as exc:
        if confirm:
            _record(action, params, f"error: {type(exc).__name__}")
        raise
    except Exception as exc:  # noqa: BLE001 -- tool boundary: every failure becomes a ToolError
        if confirm:
            await _record(action, params, f"error: {type(exc).__name__}")
        raise_tool_error(exc)
    return await run_audited_tool(execute_fn(target), action, params)
