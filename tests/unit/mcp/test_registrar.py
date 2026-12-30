"""Tests for _registrar.py: ToolRegistrar."""
from __future__ import annotations

import json
from typing import Any

import pytest
from fastmcp import FastMCP
from fastmcp.exceptions import NotFoundError, ToolError


class TestToolRegistrar:
    @pytest.mark.asyncio
    async def test_registers_when_mode_allows(self) -> None:
        from synology_apm.mcp._registrar import ToolRegistrar

        server = FastMCP("test")
        registrar = ToolRegistrar(server, "admin")

        @registrar.tool("admin", description="An admin tool.")
        async def delete_thing() -> str:
            return "deleted"

        tool = await server.get_tool("delete_thing")
        assert tool is not None
        assert registrar.required_modes["delete_thing"] == "admin"

    @pytest.mark.asyncio
    async def test_skips_registration_when_mode_insufficient(self) -> None:
        from synology_apm.mcp._registrar import ToolRegistrar

        server = FastMCP("test")
        registrar = ToolRegistrar(server, "readonly")

        @registrar.tool("admin", description="An admin tool.")
        async def delete_thing() -> str:
            return "deleted"

        with pytest.raises(NotFoundError):
            await server.call_tool("delete_thing", {})
        # still recorded, even though not registered at this mode
        assert registrar.required_modes["delete_thing"] == "admin"

    def test_defaults_to_readonly(self) -> None:
        from synology_apm.mcp._registrar import ToolRegistrar

        server = FastMCP("test")
        registrar = ToolRegistrar(server, "readonly")

        @registrar.tool(description="A readonly tool.")
        async def list_things() -> str:
            return "[]"

        assert registrar.required_modes["list_things"] == "readonly"

    @pytest.mark.asyncio
    async def test_decorator_form_uses_function_name(self) -> None:
        from synology_apm.mcp._registrar import ToolRegistrar

        server = FastMCP("test")
        registrar = ToolRegistrar(server, "admin")

        @registrar.tool("operator", description="...")
        async def backup_workload() -> str:
            return "ok"

        tool = await server.get_tool("backup_workload")
        assert tool is not None
        assert tool.name == "backup_workload"

    @pytest.mark.asyncio
    async def test_direct_call_form_registers_under_given_name(self) -> None:
        from synology_apm.mcp._registrar import ToolRegistrar

        server = FastMCP("test")
        registrar = ToolRegistrar(server, "admin")

        async def _delete(plan_id: str) -> str:
            return plan_id

        registrar.tool("admin", name="delete_tiering_plan", description="...")(_delete)

        tool = await server.get_tool("delete_tiering_plan")
        assert tool is not None
        assert _delete.__name__ == "delete_tiering_plan"
        assert registrar.required_modes["delete_tiering_plan"] == "admin"

    @pytest.mark.asyncio
    async def test_required_modes_populated_for_registered_and_skipped(self) -> None:
        from synology_apm.mcp._registrar import ToolRegistrar

        server = FastMCP("test")
        registrar = ToolRegistrar(server, "operator")

        @registrar.tool(description="readonly tool")
        async def list_things() -> str:
            return "[]"

        @registrar.tool("operator", description="operator tool")
        async def backup_thing() -> str:
            return "ok"

        @registrar.tool("admin", description="admin tool")
        async def delete_thing() -> str:
            return "deleted"

        assert registrar.required_modes == {
            "list_things": "readonly",
            "backup_thing": "operator",
            "delete_thing": "admin",
        }
        assert await server.get_tool("list_things") is not None
        assert await server.get_tool("backup_thing") is not None
        with pytest.raises(NotFoundError):
            await server.call_tool("delete_thing", {})


class TestErrorConversion:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("name", [None, "get_thing"], ids=["decorator", "given-name"])
    async def test_a_registered_function_fails_with_the_structured_error(self, name: str | None) -> None:
        from synology_apm.mcp._registrar import ToolRegistrar

        server = FastMCP("test")

        async def get_thing(thing_id: str) -> str:
            raise ValueError(f"bad {thing_id}")

        ToolRegistrar(server, "admin").tool(name=name, description="...")(get_thing)

        with pytest.raises(ToolError) as exc_info:
            await server.call_tool("get_thing", {"thing_id": "t-1"})
        assert json.loads(str(exc_info.value)) == {"error": "invalid_argument", "message": "bad t-1"}

    @pytest.mark.asyncio
    async def test_an_already_structured_error_passes_unchanged(self) -> None:
        from synology_apm.mcp._registrar import ToolRegistrar

        server = FastMCP("test")

        @ToolRegistrar(server, "admin").tool(description="...")
        async def get_thing() -> str:
            raise ToolError('{"error": "not_found"}')

        with pytest.raises(ToolError) as exc_info:
            await server.call_tool("get_thing", {})
        assert str(exc_info.value) == '{"error": "not_found"}'


class TestToolAnnotations:
    @pytest.mark.asyncio
    async def test_readonly_tool_gets_read_only_hint(self) -> None:
        from synology_apm.mcp._registrar import ToolRegistrar

        server = FastMCP("test")
        registrar = ToolRegistrar(server, "readonly")

        @registrar.tool(description="A readonly tool.")
        async def list_things() -> str:
            return "[]"

        tool = await server.get_tool("list_things")
        assert tool is not None
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.idempotent_hint is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("declared", "destructive", "idempotent"),
        [({}, False, False), ({"destructive": True}, True, False), ({"idempotent": True}, False, True)],
        ids=["nothing", "destructive", "idempotent"],
    )
    @pytest.mark.parametrize("name", ["delete_x", "retire_x", "update_x", "cancel_x"])
    async def test_hints_follow_the_declaration_and_not_the_name(
        self, name: str, declared: dict[str, Any], destructive: bool, idempotent: bool,
    ) -> None:
        from synology_apm.mcp._registrar import ToolRegistrar

        server = FastMCP("test")

        async def _tool(thing_id: str) -> str:
            return thing_id

        ToolRegistrar(server, "admin").tool("admin", name=name, description="A tool.", **declared)(_tool)

        tool = await server.get_tool(name)
        assert tool is not None
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is False
        assert tool.annotations.destructive_hint is destructive
        assert tool.annotations.idempotent_hint is idempotent

    @pytest.mark.parametrize("declared", [{"destructive": True}, {"idempotent": True}], ids=lambda d: next(iter(d)))
    def test_a_readonly_tool_declares_neither(self, declared: dict[str, Any]) -> None:
        from synology_apm.mcp._registrar import ToolRegistrar

        with pytest.raises(ValueError, match="A readonly tool is never destructive and is always idempotent"):
            ToolRegistrar(FastMCP("test"), "admin").tool(description="A tool.", **declared)

    def test_unknown_required_mode_is_rejected(self) -> None:
        from synology_apm.mcp._registrar import ToolRegistrar

        with pytest.raises(ValueError, match="'superuser' is not an operation mode"):
            ToolRegistrar(FastMCP("test"), "admin").tool("superuser", description="A tool.")

    def test_create_server_rejects_an_unknown_mode(self) -> None:
        from synology_apm.mcp._server import create_server

        with pytest.raises(ValueError, match="'superuser' is not an operation mode"):
            create_server(mode="superuser")

    @pytest.mark.asyncio
    async def test_plain_mutation_tool_gets_no_hints(self) -> None:
        """A tool that declares nothing (e.g. an operator-mode action like backup_*)
        should get all hints False -- not left unset -- since "not read-only, not
        destructive, not idempotent" is itself a meaningful, accurate signal for a plain triggered action."""
        from synology_apm.mcp._registrar import ToolRegistrar

        server = FastMCP("test")
        registrar = ToolRegistrar(server, "operator")

        @registrar.tool("operator", description="A plain action tool.")
        async def backup_thing() -> str:
            return "ok"

        tool = await server.get_tool("backup_thing")
        assert tool is not None
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is False
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.idempotent_hint is False


class TestToolRequiredModes:
    def test_returns_complete_table(self) -> None:
        """tool_required_modes() enumerates every tool the server can register,
        regardless of mode — the centralized {tool_name: required_mode} lookup."""
        from synology_apm.mcp._server import tool_required_modes

        table = tool_required_modes()

        assert table["list_machine_workloads"] == "readonly"
        assert table["backup_workload"] == "operator"
        assert table["lock_workload_version"] == "admin"
        assert table["delete_workload"] == "admin"

    @pytest.mark.asyncio
    async def test_matches_admin_mode_registered_tools(self) -> None:
        """The table's key set must equal what create_server(mode="admin") actually
        registers — every tool considered ends up registered at the top mode."""
        from synology_apm.mcp._server import create_server, tool_required_modes

        table = tool_required_modes()
        admin_server = create_server(mode="admin")
        admin_names = {t.name for t in await admin_server.list_tools()}

        assert set(table) == admin_names
