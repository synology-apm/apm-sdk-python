"""The MCP server's tools and resources match the snapshot, and the description notices every change."""
from __future__ import annotations

from typing import Annotated, Any, Literal

import pytest
from fastmcp import FastMCP
from pydantic import Field

from tests.compat import describe
from tests.compat.mcp_tools import describe_mcp_tools, describe_server, normalize_schema
from tests.unit.compat._snapshots import assert_no_changes


def test_mcp_tools_match_snapshot() -> None:
    changes = describe.diff(describe.load_snapshot(describe.MCP_SNAPSHOT), describe_mcp_tools())
    assert_no_changes(describe.MCP_SNAPSHOT, changes)


# ── Sensitivity of the description ────────────────────────────────────────────


_LIMIT = Annotated[int, Field(ge=1)]


def _describe_synthetic_server(
    *,
    name: str = "list_things",
    description: str = "List things.",
    mode: str = "readonly",
    destructive: bool = False,
    limit: Any = _LIMIT,
    default: int = 25,
    kind: Any = Literal["a", "b"],
    returns: Any = dict[str, Any],
    uri: str = "apm://things",
    mime_type: str = "text/plain",
    template: str = "apm://thing/{thing_id}",
) -> dict[str, Any]:
    server = FastMCP("synthetic")

    async def tool(kind, limit=default):  # type: ignore[no-untyped-def]
        return {}

    async def things() -> str:
        return ""

    async def thing(thing_id: str) -> str:
        return thing_id

    tool.__annotations__ = {"kind": kind, "limit": limit, "return": returns}
    server.tool(name=name, description=description, annotations={"destructiveHint": destructive})(tool)
    server.resource(uri, description="All things.", mime_type=mime_type)(things)
    server.resource(template, description="One thing.")(thing)
    return describe_server(server, {name: mode})


_TOOL = "tools.list_things"


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"name": "list_items"}, f"removed {_TOOL}"),
        ({"description": "List all."}, f"changed {_TOOL}.description"),
        ({"mode": "admin"}, f"changed {_TOOL}.required_mode"),
        ({"destructive": True}, f"changed {_TOOL}.annotations.destructiveHint"),
        ({"limit": int}, f"removed {_TOOL}.input_schema.properties.limit.minimum"),
        ({"default": 50}, f"changed {_TOOL}.input_schema.properties.limit.default"),
        ({"kind": Literal["a", "b", "c"]}, f"added {_TOOL}.input_schema.properties.kind.enum.c"),
        ({"returns": None}, f"removed {_TOOL}.output_schema"),
        ({"uri": "apm://items"}, "removed resources.apm://things"),
        ({"mime_type": "application/json"}, "changed resources.apm://things.mime_type"),
        ({"template": "apm://item/{thing_id}"}, "removed resource_templates.apm://thing/{thing_id}"),
    ],
    ids=[
        "renamed-tool", "description", "mode", "annotation", "bound", "default", "enum-value", "output-schema",
        "resource-uri", "mime-type", "template-uri",
    ],
)
def test_description_notices_change(change: dict[str, Any], expected: str) -> None:
    changes = describe.diff(_describe_synthetic_server(), _describe_synthetic_server(**change))

    assert expected in [line.split(": ", 1)[0] for line in changes]


# ── What the normalisation removes ────────────────────────────────────────────


def test_schemas_written_differently_by_library_versions_are_equal() -> None:
    with_definitions = {
        "$defs": {"Entry": {
            "title": "Entry", "type": "object", "additionalProperties": True,
            "properties": {"title": {"title": "Title", "type": "string"}}, "required": ["title"],
        }},
        "title": "Arguments", "type": "object", "required": ["b", "a"],
        "properties": {"a": {"$ref": "#/$defs/Entry", "description": "An entry."}, "b": {"type": "string"}},
    }
    inlined = {
        "properties": {
            "b": {"type": "string"},
            "a": {
                "type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"],
                "description": "An entry.",
            },
        },
        "required": ["a", "b"], "type": "object",
    }

    assert normalize_schema(with_definitions) == normalize_schema(inlined) == inlined


def test_a_closed_object_and_a_default_value_are_kept_as_written() -> None:
    schema = {"type": "object", "additionalProperties": False, "properties": {"a": {"default": {"title": "x"}}}}

    assert normalize_schema(schema) == schema
