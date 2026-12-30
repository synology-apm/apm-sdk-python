"""Describe what an MCP client sees of the server: every tool, resource and resource template.

FastMCP and pydantic generate the JSON schemas, and their versions write the same schema in
different ways. `normalize_schema()` removes only these differences:

- `title` keywords, which pydantic derives from names and FastMCP prunes (a property that is
  itself called "title" stays);
- `$defs`, with every local `$ref` replaced by the definition it names, so neither the names of
  the definitions nor the choice to inline them counts;
- `additionalProperties: true`, which is what leaving the keyword out means;
- the order of `required`; the order of an object's keys does not count either, because the
  snapshot is written with sorted keys and compared without regard to it.

Everything else is recorded as generated, `additionalProperties: false` and the order of `enum`
and `anyOf` included. Tool annotations are recorded by the names they have in the MCP protocol,
without the unset ones.
"""
from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

from fastmcp import FastMCP

from synology_apm.mcp._server import create_server, tool_required_modes

_LOCAL_REF = "#/$defs/"
_NAMED_SCHEMAS = frozenset({"properties", "patternProperties"})  # keywords whose keys are names, not keywords
_PLAIN_VALUES = frozenset({"default", "enum", "const", "examples"})  # keywords holding data, not schemas


def normalize_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Return the schema in the form described in the module docstring."""
    normalized: dict[str, Any] = _normalize(schema, schema.get("$defs", {}))
    return normalized


def _normalize(node: Any, definitions: dict[str, Any]) -> Any:
    if isinstance(node, list):
        return [_normalize(item, definitions) for item in node]
    if not isinstance(node, dict):
        return node
    reference = node.get("$ref")
    if isinstance(reference, str) and reference.startswith(_LOCAL_REF):
        siblings = {key: value for key, value in node.items() if key != "$ref"}
        return _normalize({**definitions[reference.removeprefix(_LOCAL_REF)], **siblings}, definitions)
    normalized: dict[str, Any] = {}
    for key, value in node.items():
        if key in ("title", "$defs") or (key == "additionalProperties" and value is True):
            continue
        if key == "required":
            normalized[key] = sorted(value)
        elif key in _PLAIN_VALUES:
            normalized[key] = value
        elif key in _NAMED_SCHEMAS:
            normalized[key] = {name: _normalize(sub, definitions) for name, sub in value.items()}
        else:
            normalized[key] = _normalize(value, definitions)
    return normalized


async def _describe_server(server: FastMCP, required_modes: Mapping[str, str]) -> dict[str, Any]:
    tools = {}
    for tool in await server.list_tools():
        annotations = tool.annotations.model_dump(by_alias=True, exclude_none=True) if tool.annotations else {}
        tools[tool.name] = {
            "required_mode": str(required_modes[tool.name]),
            "description": tool.description,
            "annotations": annotations,
            "input_schema": normalize_schema(tool.parameters),
        }
        if tool.output_schema is not None:
            tools[tool.name]["output_schema"] = normalize_schema(tool.output_schema)
    resources = {
        str(resource.uri): {
            "name": resource.name, "description": resource.description, "mime_type": resource.mime_type,
        }
        for resource in await server.list_resources()
    }
    templates = {
        template.uri_template: {
            "name": template.name, "description": template.description, "mime_type": template.mime_type,
        }
        for template in await server.list_resource_templates()
    }
    return {"tools": tools, "resources": resources, "resource_templates": templates}


def describe_server(server: FastMCP, required_modes: Mapping[str, str]) -> dict[str, Any]:
    """Describe the tools, resources and resource templates registered on a server."""
    return asyncio.run(_describe_server(server, required_modes))


def describe_mcp_tools() -> dict[str, Any]:
    """Describe the server built in admin mode, which registers every tool."""
    return describe_server(create_server("admin"), tool_required_modes())
