"""The workflow skills and the package README name only tools the server registers.

What is checked is every word of these files, inside code and outside it, that has the form of a tool name: one
of the verbs tool names begin with, an underscore, and the rest in lowercase. A word that is also the name of
a parameter, of a field inside one, or of a field a tool returns (``start_time``, ``backup_copy_policy``) is
not taken for a tool.

This does not see a wildcard (``update_*``), nor whether a parameter, a field or an example is right.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastmcp import FastMCP

from synology_apm.mcp._server import tool_required_modes

_ROOT = Path(__file__).resolve().parents[3]
_DOCUMENTS = [*sorted(_ROOT.glob("skills/*/SKILL.md")), _ROOT / "packages" / "synology-apm-mcp" / "README.md"]
_MODEL_DICTS = _ROOT / "tests" / "compat" / "model_dicts.json"
_TOOL_NAME = re.compile(
    r"\b(?:list|get|create|update|delete|add|backup|cancel|lock|unlock|change|retire|start)_[a-z0-9_]*[a-z0-9]\b"
)


def _property_names(schema: Any) -> Iterator[str]:
    """The name of every property in a schema, at every depth."""
    if isinstance(schema, list):
        for part in schema:
            yield from _property_names(part)
    elif isinstance(schema, dict):
        properties = schema.get("properties")
        if isinstance(properties, dict):
            yield from properties
        for part in schema.values():
            yield from _property_names(part)


def _keys(value: Any) -> Iterator[str]:
    """The key of every object in a JSON value, at every depth."""
    if isinstance(value, dict):
        yield from value
    for child in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
        yield from _keys(child)


def _returned_names() -> set[str]:
    """Every key in the recorded to_dict() output of the SDK's models, which is what tools return."""
    return set(_keys(json.loads(_MODEL_DICTS.read_text(encoding="utf-8"))))


def test_every_tool_has_the_form_the_check_looks_for() -> None:
    assert [name for name in tool_required_modes() if not _TOOL_NAME.fullmatch(name)] == []


def test_a_computed_field_is_not_taken_for_a_tool() -> None:
    """A field that to_dict() adds, and that is no dataclass field."""
    assert "backup_data_reduction_ratio" in _returned_names()


@pytest.mark.asyncio
@pytest.mark.parametrize("document", _DOCUMENTS, ids=lambda path: path.parent.name)
async def test_document_names_only_registered_tools(document: Path, admin_server: FastMCP) -> None:
    tools = await admin_server.list_tools()
    known = {tool.name for tool in tools} | _returned_names()
    known.update(name for tool in tools for name in _property_names(tool.parameters))

    lines = document.read_text(encoding="utf-8").splitlines()
    unknown = [
        f"line {number}: {name}"
        for number, line in enumerate(lines, start=1) for name in _TOOL_NAME.findall(line) if name not in known
    ]
    assert unknown == []
