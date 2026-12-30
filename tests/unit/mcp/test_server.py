"""Tests for _server.py: create_server factory."""
from __future__ import annotations

import asyncio
import gc
import json
import tomllib
import traceback
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock, patch

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError

from synology_apm.sdk import (
    APIError,
    APMError,
    AuthenticationError,
    ConnectionTimeoutError,
    NotManagementServerError,
    OTPIncorrectError,
    OTPRequiredError,
)
from tests.unit.client_double import make_mock_client
from tests.unit.mcp.conftest import client_error

_REFUSED = APIError("Cannot connect to apm.corp.com: Connection refused")
_UNTRUSTED = APIError("SSL certificate verification failed for apm.corp.com")
_REJECTIONS = [
    AuthenticationError("bad credentials"),
    OTPRequiredError("two-factor code required"),
    OTPIncorrectError("two-factor code incorrect"),
    NotManagementServerError("not the management server"),
]
_MANIFEST_PATH = Path(__file__).resolve().parents[3] / "scripts" / "mcp_coverage.toml"


def _load_expected_tool_modes() -> dict[str, str]:
    """Ground truth for every tool's minimum required mode, derived from the single
    declared source of intent (mcp_coverage.toml's [[mapping]] `mode` field) rather
    than a hand-typed mirror — otherwise this dict and the manifest, and each tool's
    own inline mode_allows() gate, are three independently-maintained copies of the
    same fact. This only checks the manifest agrees with what create_server() actually
    registers (via the tests below); scripts/check_mcp_coverage.py separately checks the
    manifest against the inline mode_allows() gates themselves.
    """
    with open(_MANIFEST_PATH, "rb") as f:
        data = tomllib.load(f)
    return {m["mcp_tool"]: m["mode"] for m in data.get("mapping", [])}


_EXPECTED_TOOL_MODES = _load_expected_tool_modes()


class TestCreateServer:
    def test_returns_fastmcp_instance(self) -> None:
        from synology_apm.mcp._server import create_server

        server = create_server(mode="admin")
        assert isinstance(server, FastMCP)
        assert server.name == "synology-apm"

    @pytest.mark.asyncio
    async def test_readonly_mode_registers_fewer_tools(self) -> None:
        from synology_apm.mcp._server import create_server

        readonly = create_server(mode="readonly")
        admin = create_server(mode="admin")
        readonly_names = {t.name for t in (await readonly.list_tools())}
        admin_names = {t.name for t in (await admin.list_tools())}

        assert len(readonly_names) < len(admin_names)
        assert "delete_workload" not in readonly_names
        assert "delete_workload" in admin_names
        assert "list_machine_workloads" in readonly_names
        assert "list_machine_workloads" in admin_names

    @pytest.mark.asyncio
    async def test_hidden_tool_raises_not_found_when_called_directly(self) -> None:
        """Mode gating works by never registering the tool, not by filtering
        tools/list after the fact — calling a hidden tool's name directly
        (as a client that learned it elsewhere would) must fail at lookup."""
        from fastmcp.exceptions import NotFoundError

        from synology_apm.mcp._server import create_server

        server = create_server(mode="readonly")
        with pytest.raises(NotFoundError, match="delete_workload"):
            await server.call_tool("delete_workload", {})


class TestPerToolModeGating:
    """Every tool's mode gate, checked individually (not just one representative
    tool per level) — a tool accidentally registered inside the wrong
    mode_allows() block, or outside any block, changes its computed mode here
    without touching _EXPECTED_TOOL_MODES, so the mismatch surfaces immediately."""

    @pytest.mark.asyncio
    async def test_table_covers_every_registered_tool(self) -> None:
        """Guards the guard: a newly added tool with no entry in
        _EXPECTED_TOOL_MODES must fail loudly here rather than silently
        skipping mode-gate coverage."""
        from synology_apm.mcp._server import create_server

        admin = create_server(mode="admin")
        admin_names = {t.name for t in (await admin.list_tools())}

        assert admin_names == set(_EXPECTED_TOOL_MODES)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("mode", ["readonly", "operator", "admin"])
    async def test_registered_tools_match_expected_modes(self, mode: str) -> None:
        from synology_apm.mcp._security import mode_allows
        from synology_apm.mcp._server import create_server

        server = create_server(mode=mode)
        actual_names = {t.name for t in (await server.list_tools())}
        expected_names = {
            name for name, required in _EXPECTED_TOOL_MODES.items()
            if mode_allows(required, mode)
        }

        assert actual_names == expected_names


# The tools whose repeated call changes nothing more.
_IDEMPOTENT = {
    "update_gws_auto_backup_rule", "update_gws_collab_settings", "update_gws_protected_account_types",
    "update_gws_protection_plan", "update_m365_auto_backup_rule", "update_m365_collab_settings",
    "update_m365_protection_plan", "update_machine_file_server", "update_machine_protection_plan",
    "update_remote_storage", "update_retirement_plan", "update_tiering_plan",
}


class TestAnnotations:
    @pytest.mark.asyncio
    async def test_destructive_tools_are_exactly_those_with_a_preview(self, admin_server: FastMCP) -> None:
        from synology_apm.mcp._security import DESTRUCTIVE_PREVIEW_SUFFIX

        takes_confirm, hinted, described = set(), set(), set()
        for tool in await admin_server.list_tools():
            assert tool.annotations is not None
            assert tool.description is not None
            if "confirm" in tool.parameters["properties"]:
                takes_confirm.add(tool.name)
            if tool.annotations.destructive_hint:
                hinted.add(tool.name)
            if tool.description.endswith(DESTRUCTIVE_PREVIEW_SUFFIX):
                described.add(tool.name)

        assert takes_confirm
        assert takes_confirm == hinted == described

    @pytest.mark.asyncio
    async def test_idempotent_mutations_are_exactly_the_update_tools(self, admin_server: FastMCP) -> None:
        idempotent = set()
        for tool in await admin_server.list_tools():
            assert tool.annotations is not None
            if tool.annotations.idempotent_hint and not tool.annotations.read_only_hint:
                idempotent.add(tool.name)

        assert idempotent == _IDEMPOTENT


class TestBuildLifespan:
    """build_lifespan() must degrade gracefully instead of crashing the server process
    when the initial APM connection fails (bad credentials, unreachable host, SSL error,
    or not-the-primary-management-server)."""

    @pytest.mark.asyncio
    async def test_yields_apm_client_on_successful_connect(self) -> None:
        from synology_apm.mcp._server import build_lifespan
        from synology_apm.sdk import ResolvedConnection

        mock_client = make_mock_client()

        with patch("synology_apm.mcp._server.APMClient", return_value=mock_client):
            resolved = ResolvedConnection("apm.corp.com", "admin", "secret", True)
            lifespan = build_lifespan(resolved, debug=False)
            async with lifespan(cast(FastMCP, None)) as ctx:
                assert ctx["apm"] is mock_client

    @pytest.mark.asyncio
    async def test_calls_fail_with_the_connect_error_on_authentication_error(self) -> None:
        from synology_apm.mcp._server import build_lifespan
        from synology_apm.sdk import AuthenticationError, ResolvedConnection

        exc = AuthenticationError("bad credentials")
        mock_client = make_mock_client()
        mock_client.connect.side_effect = exc

        with patch("synology_apm.mcp._server.APMClient", return_value=mock_client):
            resolved = ResolvedConnection("apm.corp.com", "admin", "wrong", True)
            lifespan = build_lifespan(resolved, debug=False)
            async with lifespan(cast(FastMCP, None)) as ctx:
                with pytest.raises(AuthenticationError):
                    await ctx["apm"].get_site_info()

    @pytest.mark.asyncio
    async def test_calls_fail_with_the_connect_error_on_unreachable_host(self) -> None:
        from synology_apm.mcp._server import build_lifespan
        from synology_apm.sdk import APIError, ResolvedConnection

        exc = APIError("Cannot connect to apm.corp.com: Connection refused")
        mock_client = make_mock_client()
        mock_client.connect.side_effect = exc

        with patch("synology_apm.mcp._server.APMClient", return_value=mock_client):
            resolved = ResolvedConnection("apm.corp.com", "admin", "secret", True)
            lifespan = build_lifespan(resolved, debug=False)
            async with lifespan(cast(FastMCP, None)) as ctx:
                with pytest.raises(APIError):
                    await ctx["apm"].backup_servers.list()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("exc_type", ["OTPRequiredError", "OTPIncorrectError"])
    async def test_calls_fail_with_the_connect_error_on_otp_error(self, exc_type: str) -> None:
        """A missing/stale trusted-device token degrades gracefully like any other APMError —
        MCP never prompts for a two-factor code itself (see synology-apm-cli's `config set`
        for the only place that happens)."""
        from synology_apm.mcp._server import build_lifespan
        from synology_apm.sdk import ResolvedConnection
        from synology_apm.sdk import exceptions as sdk_exceptions

        exc = getattr(sdk_exceptions, exc_type)("two-factor authentication required")
        mock_client = make_mock_client()
        mock_client.connect.side_effect = exc

        with patch("synology_apm.mcp._server.APMClient", return_value=mock_client):
            resolved = ResolvedConnection("apm.corp.com", "admin", "secret", True)
            lifespan = build_lifespan(resolved, debug=False)
            async with lifespan(cast(FastMCP, None)) as ctx:
                with pytest.raises(type(exc)):
                    await ctx["apm"].get_site_info()

    @pytest.mark.asyncio
    async def test_apm_client_receives_device_token_from_resolved_connection(self) -> None:
        """build_lifespan() passes the resolved profile's device_id through to APMClient, but
        never an otp_code (MCP never has one to supply)."""
        from synology_apm.mcp._server import build_lifespan
        from synology_apm.sdk import ResolvedConnection

        mock_client = make_mock_client()

        with patch("synology_apm.mcp._server.APMClient", return_value=mock_client) as mock_client_cls:
            resolved = ResolvedConnection("apm.corp.com", "admin", "secret", True, device_id="did-abc")
            lifespan = build_lifespan(resolved, debug=False)
            async with lifespan(cast(FastMCP, None)):
                pass

        mock_client_cls.assert_called_once_with(
            "apm.corp.com", "admin", "secret",
            device_id="did-abc", verify_ssl=True, debug=False,
        )

    @pytest.mark.asyncio
    async def test_apm_client_receives_none_when_no_device_token_registered(self) -> None:
        """An empty device_id on the resolved profile is passed to APMClient as None, not ""."""
        from synology_apm.mcp._server import build_lifespan
        from synology_apm.sdk import ResolvedConnection

        mock_client = make_mock_client()

        with patch("synology_apm.mcp._server.APMClient", return_value=mock_client) as mock_client_cls:
            resolved = ResolvedConnection("apm.corp.com", "admin", "secret", True)
            lifespan = build_lifespan(resolved, debug=False)
            async with lifespan(cast(FastMCP, None)):
                pass

        mock_client_cls.assert_called_once_with(
            "apm.corp.com", "admin", "secret",
            device_id=None, verify_ssl=True, debug=False,
        )

    @pytest.mark.asyncio
    async def test_config_error_fails_every_call_without_connecting(self) -> None:
        """When credentials couldn't be resolved at all (see _config.py::load_credentials()),
        build_lifespan() must skip the real connection attempt entirely -- there's nothing
        usable to connect with -- and fail every call with that error."""
        from synology_apm.mcp._server import build_lifespan
        from synology_apm.sdk import AuthenticationError, ResolvedConnection

        exc = AuthenticationError("Missing credentials. Run `synology-apm-cli config set` ...")

        with patch("synology_apm.mcp._server.APMClient") as mock_apm_client_cls:
            resolved = ResolvedConnection("", "", "", True)
            lifespan = build_lifespan(resolved, debug=False, config_error=exc)
            async with lifespan(cast(FastMCP, None)) as ctx:
                for _ in range(3):
                    with pytest.raises(AuthenticationError, match="Missing credentials"):
                        await ctx["apm"].get_site_info()
        assert exc.__traceback__ is None
        mock_apm_client_cls.assert_not_called()

    @pytest.mark.asyncio
    async def test_disconnect_awaited_on_normal_exit(self) -> None:
        from synology_apm.mcp._server import build_lifespan
        from synology_apm.sdk import APMClient, ResolvedConnection

        with (
            patch.object(APMClient, "connect", AsyncMock()),
            patch.object(APMClient, "disconnect", AsyncMock()) as disconnect,
        ):
            lifespan = build_lifespan(ResolvedConnection("apm.corp.com", "admin", "secret", True), debug=False)
            async with lifespan(cast(FastMCP, None)):
                disconnect.assert_not_awaited()

        disconnect.assert_awaited_once_with()

    @pytest.mark.asyncio
    async def test_disconnect_error_propagates(self) -> None:
        """An APMError from disconnect is not mistaken for a connect failure: it reaches the
        caller instead of triggering a second yield."""
        from synology_apm.mcp._server import build_lifespan
        from synology_apm.sdk import APIError, APMClient, ResolvedConnection

        exc = APIError("disconnect failed")
        with (
            patch.object(APMClient, "connect", AsyncMock()),
            patch.object(APMClient, "disconnect", AsyncMock(side_effect=exc)),
        ):
            lifespan = build_lifespan(ResolvedConnection("apm.corp.com", "admin", "secret", True), debug=False)
            with pytest.raises(APIError) as exc_info:
                async with lifespan(cast(FastMCP, None)):
                    pass

        assert exc_info.value is exc

    @pytest.mark.asyncio
    async def test_error_while_running_disconnects_and_propagates(self) -> None:
        from synology_apm.mcp._server import build_lifespan
        from synology_apm.sdk import APIError, APMClient, ResolvedConnection

        exc = APIError("raised while the server is running")
        with (
            patch.object(APMClient, "connect", AsyncMock()),
            patch.object(APMClient, "disconnect", AsyncMock()) as disconnect,
        ):
            lifespan = build_lifespan(ResolvedConnection("apm.corp.com", "admin", "secret", True), debug=False)
            with pytest.raises(APIError) as exc_info:
                async with lifespan(cast(FastMCP, None)):
                    raise exc

        assert exc_info.value is exc
        disconnect.assert_awaited_once_with()


class TestReconnect:
    """A server that could not connect at startup connects when it is used."""

    @staticmethod
    def _lifespan() -> Any:
        from synology_apm.mcp._server import build_lifespan
        from synology_apm.sdk import ResolvedConnection

        return build_lifespan(ResolvedConnection("apm.corp.com", "admin", "secret", True), debug=False)

    @staticmethod
    @asynccontextmanager
    async def _serve(client: Any) -> AsyncIterator[Any]:
        """The object tools use as the APM client, for a server whose client is the given double."""
        with patch("synology_apm.mcp._server.APMClient", return_value=client):
            async with TestReconnect._lifespan()(cast(FastMCP, None)) as ctx:
                yield ctx["apm"]

    @pytest.mark.asyncio
    async def test_a_call_connects_after_a_failed_startup(self) -> None:
        client = make_mock_client()
        client.connect.side_effect = [_REFUSED, None]
        client.machine.workloads.get.return_value = "the workload"

        async with self._serve(client) as apm:
            assert await apm.machine.workloads.get("wl-001", "default") == "the workload"
            assert await apm.machine.workloads.get("wl-001", "default") == "the workload"
            client.disconnect.assert_not_awaited()

        assert client.connect.await_count == 2
        client.disconnect.assert_awaited_once_with()

    @pytest.mark.asyncio
    async def test_tools_and_resources_recover_through_the_server(self) -> None:
        client = make_mock_client()
        client.connect.side_effect = [_REFUSED, _REFUSED, None]
        client.backup_servers.list.return_value = ([], 0)

        from synology_apm.mcp._server import create_server

        with patch("synology_apm.mcp._server.APMClient", return_value=client):
            async with Client(create_server("readonly", lifespan=self._lifespan())) as session:
                with pytest.raises(ToolError) as exc_info:
                    await session.call_tool("list_backup_servers", {})
                error = json.loads(str(exc_info.value))
                assert error["error"] == "connection_error"
                assert "call again" in error["hint"]

                contents = await session.read_resource("apm://servers")
                assert json.loads(cast(Any, contents[0]).text) == {"items": [], "total": 0}

        client.disconnect.assert_awaited_once_with()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("failure", [_REFUSED, ConnectionTimeoutError("timed out"), _UNTRUSTED],
                             ids=["unreachable", "timeout", "certificate"])
    async def test_a_connection_failure_is_tried_again_by_the_next_call(self, failure: APMError) -> None:
        client = make_mock_client()
        client.connect.side_effect = failure

        async with self._serve(client) as apm:
            for _ in range(3):
                with pytest.raises(type(failure), match=failure.message):
                    await apm.get_site_info()

        assert client.connect.await_count == 4  # startup, and one for each call
        client.get_site_info.assert_not_called()
        client.disconnect.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("rejection", _REJECTIONS, ids=lambda exc: type(exc).__name__)
    async def test_a_rejection_at_startup_is_final(self, rejection: APMError) -> None:
        """Accounts lock after repeated rejected sign-ins, so only the first one is ever sent."""
        client = make_mock_client()
        client.connect.side_effect = rejection

        async with self._serve(client) as apm:
            for _ in range(5):
                with pytest.raises(type(rejection), match=rejection.message):
                    await apm.get_site_info()
            failures = await asyncio.gather(*(apm.get_site_info() for _ in range(5)), return_exceptions=True)

        assert [(type(exc), str(exc)) for exc in failures] == [(type(rejection), rejection.message)] * 5
        assert client.connect.await_count == 1
        client.disconnect.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("rejection", _REJECTIONS, ids=lambda exc: type(exc).__name__)
    async def test_a_rejection_of_a_later_attempt_is_final(self, rejection: APMError) -> None:
        client = make_mock_client()
        client.connect.side_effect = [_REFUSED, rejection]

        async with self._serve(client) as apm:
            failures = await asyncio.gather(*(apm.get_site_info() for _ in range(5)), return_exceptions=True)
            for _ in range(5):
                with pytest.raises(type(rejection), match=rejection.message):
                    await apm.get_site_info()

        assert [type(exc) for exc in failures] == [type(rejection)] * 5
        assert client.connect.await_count == 2

    @pytest.mark.asyncio
    async def test_a_repeated_rejection_keeps_its_details_and_a_traceback_of_its_own(self) -> None:
        client = make_mock_client()
        client.connect.side_effect = AuthenticationError("bad credentials", error_code=400)

        async def failure() -> AuthenticationError:
            with pytest.raises(AuthenticationError) as exc_info:
                await apm.get_site_info()
            return exc_info.value

        async with self._serve(client) as apm:
            first = await failure()
            depth = len(traceback.extract_tb(first.__traceback__))
            last = [await failure() for _ in range(5)][-1]

        assert last.error_code == 400
        assert last is not first
        assert len(traceback.extract_tb(last.__traceback__)) == depth
        assert len(traceback.extract_tb(first.__traceback__)) == depth

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("failure", "named"), [
        (ValueError("bad host"), "ValueError: bad host"), (RuntimeError(), "RuntimeError"),
    ], ids=["ValueError", "without-message"])
    async def test_an_unexpected_failure_of_a_later_attempt_is_not_the_callers_fault(
        self, failure: Exception, named: str
    ) -> None:
        from synology_apm.mcp._server import create_server

        client = make_mock_client()
        client.connect.side_effect = [_REFUSED, failure]

        with patch("synology_apm.mcp._server.APMClient", return_value=client):
            error = await client_error(create_server("readonly", lifespan=self._lifespan()), "get_site_info", {})

        assert error["error"] == "unexpected_error"
        assert named in error["message"]

    @pytest.mark.asyncio
    async def test_an_unexpected_failure_at_startup_propagates(self) -> None:
        failure = ValueError("bad host")
        client = make_mock_client()
        client.connect.side_effect = failure

        with pytest.raises(ValueError, match="bad host") as exc_info:
            async with self._serve(client):
                pass

        assert exc_info.value is failure

    @pytest.mark.asyncio
    @pytest.mark.parametrize("outcome", [None, _REFUSED], ids=["connects", "fails"])
    async def test_concurrent_calls_share_one_attempt(self, outcome: Exception | None) -> None:
        client = make_mock_client()
        client.get_site_info.return_value = "the site"
        connect = _HeldConnect(client, outcome)

        async with self._serve(client) as apm:
            calls = [asyncio.create_task(apm.get_site_info()) for _ in range(5)]
            await connect.started.wait()
            calls.append(asyncio.create_task(apm.get_site_info()))
            await asyncio.sleep(0)
            connect.release.set()
            results = await asyncio.gather(*calls, return_exceptions=True)

        assert results == [outcome or "the site"] * 6
        assert client.connect.await_count == 2  # startup, and one for all six

    @pytest.mark.asyncio
    async def test_cancelling_the_first_caller_leaves_the_attempt_to_the_others(self) -> None:
        client = make_mock_client()
        client.get_site_info.return_value = "the site"
        connect = _HeldConnect(client, None)

        async with self._serve(client) as apm:
            first = asyncio.create_task(apm.get_site_info())
            await connect.started.wait()
            second = asyncio.create_task(apm.get_site_info())
            await asyncio.sleep(0)
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
            connect.release.set()

            assert await asyncio.wait_for(second, 5) == "the site"
            assert await apm.get_site_info() == "the site"

        assert client.connect.await_count == 2
        client.disconnect.assert_awaited_once_with()

    @pytest.mark.asyncio
    async def test_an_attempt_that_fails_with_no_one_waiting_is_not_reported_to_the_loop(self) -> None:
        reported: list[dict[str, Any]] = []
        asyncio.get_running_loop().set_exception_handler(lambda _, context: reported.append(context))
        client = make_mock_client()
        connect = _HeldConnect(client, APIError("Cannot connect to apm.corp.com: no one is waiting"))

        async with self._serve(client) as apm:
            others = asyncio.all_tasks()
            starter = asyncio.create_task(apm.get_site_info())
            await connect.started.wait()
            (attempt,) = asyncio.all_tasks() - others - {starter}
            starter.cancel()
            with pytest.raises(asyncio.CancelledError):
                await starter
            connect.release.set()
            await asyncio.wait([attempt])
            del attempt, starter
            await asyncio.sleep(0)
            gc.collect()

        assert reported == []

    @pytest.mark.asyncio
    async def test_shutdown_ends_an_attempt_in_flight(self) -> None:
        client = make_mock_client()
        connect = _HeldConnect(client, None)

        async with self._serve(client) as apm:
            others = asyncio.all_tasks()
            calls = [asyncio.create_task(apm.get_site_info()) for _ in range(3)]
            await connect.started.wait()

        failures = await asyncio.wait_for(asyncio.gather(*calls, return_exceptions=True), 5)
        assert [_code_and_message(exc) for exc in failures] == [_SHUTTING_DOWN] * 3
        assert asyncio.all_tasks() <= others  # nothing is left to connect later
        client.get_site_info.assert_not_called()
        client.disconnect.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_a_caller_cancelled_while_waiting_ends_as_cancelled(self) -> None:
        client = make_mock_client()
        connect = _HeldConnect(client, None)

        async with self._serve(client) as apm:
            call = asyncio.create_task(apm.get_site_info())
            await connect.started.wait()
            call.cancel()

        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(call, 5)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("connects", [True, False], ids=["connected", "never-connected"])
    async def test_a_call_after_shutdown_does_not_connect(self, connects: bool) -> None:
        client = make_mock_client()
        client.connect.side_effect = [_REFUSED, None, None]

        async with self._serve(client) as apm:
            if connects:
                await apm.get_site_info()
        attempts = client.connect.await_count

        with pytest.raises(APIError) as exc_info:
            await apm.get_site_info()

        assert _code_and_message(exc_info.value) == _SHUTTING_DOWN
        assert client.connect.await_count == attempts
        assert client.disconnect.await_count == int(connects)


_SHUTTING_DOWN = ("connection_error", "Cannot connect to APM: the MCP server is shutting down.")


def _code_and_message(exc: object) -> tuple[str, str]:
    from synology_apm.mcp._errors import sdk_error_to_dict

    assert isinstance(exc, Exception)
    error = sdk_error_to_dict(exc)
    return error["error"], error["message"]


class _HeldConnect:
    """Makes the client's connect fail at startup; later ones wait for `release`, then end with `outcome`."""

    def __init__(self, client: Any, outcome: Exception | None) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self._outcome = outcome
        client.connect.side_effect = self._startup
        self._client = client

    async def _startup(self) -> None:
        self._client.connect.side_effect = self._later
        raise _REFUSED

    async def _later(self) -> None:
        self.started.set()
        await self.release.wait()
        if self._outcome is not None:
            raise self._outcome
