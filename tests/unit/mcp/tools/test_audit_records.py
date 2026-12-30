"""The audit record of every audited tool identifies what the call acted on, and holds no secret."""
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

from synology_apm.mcp._connection import DeferredClient
from synology_apm.mcp._security import OperationMode
from synology_apm.mcp._server import tool_required_modes
from synology_apm.sdk import APIError
from tests.compat.mcp_tools import normalize_schema
from tests.unit.mcp.conftest import audit_entries, call_tool

_IDENTIFYING_NAMES = {
    "category", "domain", "workload_type", "storage_type", "uid", "rule_uid", "identifier", "name",
    "vault_name", "account_name", "export_name", "endpoint", "host_ip",
}
_SECRET_PARTS = ("key", "secret", "password")


def _identifies(name: str) -> bool:
    return not _is_secret(name) and (name in _IDENTIFYING_NAMES or name.endswith(("_id", "namespace")))


def _is_secret(name: str) -> bool:
    return any(part in name for part in _SECRET_PARTS)


def _value(name: str, schema: dict[str, Any]) -> Any:
    """A value the schema allows, with every property of every object; a text value names its place."""
    options = schema.get("anyOf") or schema.get("oneOf") or []
    if options:
        return _value(name, next(option for option in options if option.get("type") != "null"))
    if "const" in schema:
        return schema["const"]
    if "enum" in schema:
        return schema["enum"][0]
    if "properties" in schema:
        return {key: _value(key, part) for key, part in schema["properties"].items()}
    if schema.get("type") == "array":
        items = schema["items"]
        return [_value(name, items)] if "properties" in items else []
    if "pattern" in schema:
        return "00:00"
    by_type = {"integer": 1, "number": 1, "boolean": name == "confirm", "object": {}, "null": None}
    return by_type.get(schema.get("type", ""), f"value-of-{name}")


def _leaves(value: Any, path: tuple[str | int, ...] = ()) -> Iterator[tuple[tuple[str | int, ...], Any]]:
    """Every value inside an object or list that is neither, with its path."""
    if isinstance(value, dict | list):
        for key, child in value.items() if isinstance(value, dict) else enumerate(value):
            yield from _leaves(child, (*path, key))
    else:
        yield path, value


def _names(path: tuple[str | int, ...]) -> list[str]:
    return [part for part in path if isinstance(part, str)]


@pytest.mark.asyncio
async def test_every_audit_record_identifies_the_target_without_secrets(
    admin_server: FastMCP, audit_log: Path
) -> None:
    """Each tool is called with a value for every parameter and every property at every depth. No call
    reaches APM: a failed one is recorded with the same parameters as one that succeeds."""
    async def unreachable() -> Any:
        raise APIError("Cannot connect to apm.corp.com: Connection refused")

    ctx = MagicMock(lifespan_context={"apm": DeferredClient(unreachable)})
    problems: dict[str, Any] = {}
    unaudited = set()
    for tool in await admin_server.list_tools():
        properties = normalize_schema(tool.parameters)["properties"]
        arguments = {name: _value(name, schema) for name, schema in properties.items()}
        audit_log.write_text("")
        with pytest.raises(ToolError):
            await call_tool(admin_server, tool.name, ctx, **arguments)

        entries = audit_entries(audit_log)
        if not entries:
            unaudited.add(tool.name)
            continue
        assert [entry["tool"] for entry in entries] == [tool.name]
        given, recorded = dict(_leaves(arguments)), dict(_leaves(entries[0]["params"]))
        missing = {
            path for path, value in given.items()
            if _identifies(_names(path)[-1]) and not any(map(_is_secret, _names(path))) and recorded.get(path) != value
        }
        secrets = {path for path in recorded if any(map(_is_secret, _names(path)))} | {
            path for path, value in given.items()
            if isinstance(value, str) and value and any(map(_is_secret, _names(path))) and value in audit_log.read_text()
        }
        if missing or secrets:
            problems[tool.name] = {"missing": sorted(missing), "secrets": sorted(secrets)}

    assert problems == {}
    assert unaudited == {name for name, mode in tool_required_modes().items() if mode is OperationMode.READONLY}
