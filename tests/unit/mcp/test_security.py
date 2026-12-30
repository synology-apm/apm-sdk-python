"""Tests for _security.py: mode_allows, audit_log, audit_params, run_audited_tool, destructive_tool."""
from __future__ import annotations

import asyncio
import json
import os
import threading
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastmcp.exceptions import ToolError

from tests.unit.mcp.conftest import audit_entries


class TestModeAllows:
    @pytest.mark.parametrize(("required", "current", "expected"), [
        ("readonly",  "readonly",  True),
        ("readonly",  "operator",  True),
        ("readonly",  "admin",     True),
        ("operator",  "readonly",  False),
        ("operator",  "operator",  True),
        ("operator",  "admin",     True),
        ("admin",     "readonly",  False),
        ("admin",     "operator",  False),
        ("admin",     "admin",     True),
    ])
    def test_all_mode_pairs(self, required: str, current: str, expected: bool) -> None:
        from synology_apm.mcp._security import mode_allows
        assert mode_allows(required, current) is expected

    @pytest.mark.parametrize(("required", "current"), [("operator", "superuser"), ("superuser", "admin")])
    def test_unknown_mode_is_rejected(self, required: str, current: str) -> None:
        from synology_apm.mcp._security import mode_allows

        with pytest.raises(ValueError, match=r"'superuser' is not an operation mode.*readonly, operator, admin"):
            mode_allows(required, current)


class TestAuditLog:
    def test_writes_when_enabled(self, tmp_path: Path) -> None:
        from synology_apm.mcp._security import audit_log

        log_file = tmp_path / "audit.jsonl"
        with patch.dict(os.environ, {"APM_MCP_AUDIT_LOG": str(log_file)}):
            audit_log("backup_workload", {"workload_name": "vm-web-01"}, "ok")

        lines = log_file.read_text().strip().splitlines()
        assert len(lines) == 1
        entry = json.loads(lines[0])
        assert entry["tool"] == "backup_workload"
        assert entry["params"] == {"workload_name": "vm-web-01"}
        assert entry["outcome"] == "ok"
        assert "ts" in entry

    def test_skips_when_disabled(self, tmp_path: Path) -> None:
        from synology_apm.mcp._security import audit_log

        log_file = tmp_path / "audit.jsonl"
        with patch.dict(os.environ, {"APM_MCP_AUDIT_LOG": ""}):
            audit_log("some_tool", {}, "ok")

        assert not log_file.exists()
        assert not any(tmp_path.iterdir())

    def test_appends_multiple_entries(self, tmp_path: Path) -> None:
        from synology_apm.mcp._security import audit_log

        log_file = tmp_path / "audit.jsonl"
        with patch.dict(os.environ, {"APM_MCP_AUDIT_LOG": str(log_file)}):
            audit_log("tool_a", {}, "ok")
            audit_log("tool_b", {}, "error: ValueError")

        lines = log_file.read_text().strip().splitlines()
        assert len(lines) == 2
        assert json.loads(lines[0])["tool"] == "tool_a"
        assert json.loads(lines[1])["outcome"] == "error: ValueError"

    def test_logs_warning_on_unwritable_path(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        from synology_apm.mcp._security import audit_log

        # Passing a directory path triggers an OSError; audit_log must not raise,
        # but the failure must be surfaced (not silently swallowed).
        with patch.dict(os.environ, {"APM_MCP_AUDIT_LOG": str(tmp_path)}):
            audit_log("test_tool", {}, "ok")  # should not raise

        captured = capsys.readouterr()
        assert "audit log write failed" in captured.err

    def test_non_json_serializable_param_does_not_raise(self, tmp_path: Path) -> None:
        """A non-primitive value in params (e.g. a datetime) must not escape as an
        unhandled TypeError; it is coerced to its str() form instead."""
        from datetime import datetime

        from synology_apm.mcp._security import audit_log

        log_file = tmp_path / "audit.jsonl"
        ts = datetime(2026, 7, 1, 0, 0, 0)
        with patch.dict(os.environ, {"APM_MCP_AUDIT_LOG": str(log_file)}):
            audit_log("test_tool", {"since": ts}, "ok")  # should not raise

        entry = json.loads(log_file.read_text().strip())
        assert entry["params"]["since"] == str(ts)


class TestAuditParams:
    def test_records_given_identifying_scalars_only(self) -> None:
        from synology_apm.mcp._security import audit_params

        assert audit_params(
            plan_id="plan-1", rule_uid="rule-1", namespace="ns-1", name="Daily Backup", confirm=False,
            include_archived_accounts=False, version_id=None, tenant_id="", description="nightly", days=3,
        ) == {
            "plan_id": "plan-1", "rule_uid": "rule-1", "namespace": "ns-1", "name": "Daily Backup",
            "confirm": False, "include_archived_accounts": False,
        }

    def test_keeps_the_identifying_leaves_of_an_object_where_they_are(self) -> None:
        from synology_apm.mcp._security import audit_params

        plan = {
            "policy": {"retention": {"days": 30}},
            "backup_copy_policy": {"destination": {"identifier": "storage-1", "is_remote_storage": True}},
            "category": None,
            "teams": {"plan_id": "", "namespace": None},
            "sharepoint": {"plan_id": None},
            "tasks": [{"workload_type": "vm", "scope": None}, {"scope": "system_volume"}],
        }

        assert audit_params(plan=plan) == {"plan": {
            "backup_copy_policy": {"destination": {"identifier": "storage-1"}},
            "teams": {"plan_id": ""},
            "tasks": [{"workload_type": "vm"}, {}],
        }}

    def test_an_object_that_identifies_nothing_is_recorded_empty(self) -> None:
        from synology_apm.mcp._security import audit_params

        assert audit_params(plan={"policy": {"retention": {"days": 30}}}, storage=None) == {"plan": {}}

    def test_a_model_is_recorded_as_the_caller_sent_it(self) -> None:
        from pydantic import BaseModel

        from synology_apm.mcp._security import audit_params

        class Destination(BaseModel):
            identifier: str
            endpoint: str = "default"

        class Plan(BaseModel):
            name: str = "default"
            destination: Destination

        plan = Plan.model_validate({"destination": {"identifier": "storage-1"}})

        assert audit_params(plan=plan) == {"plan": {"destination": {"identifier": "storage-1"}}}

    def test_leaves_out_everything_named_as_a_secret(self) -> None:
        from synology_apm.mcp._security import audit_params

        secrets = {"access_key_id": "S3CR3T", "secret_name": {"name": "S3CR3T"}, "login_password": "S3CR3T"}

        assert audit_params(**{"access_key_id": "S3CR3T"}, storage={**secrets, "vault_name": "MyVault"}) == {
            "storage": {"vault_name": "MyVault"},
        }


class TestRunAuditedTool:
    @pytest.mark.asyncio
    async def test_success_logs_ok(self, tmp_path: Path) -> None:
        from synology_apm.mcp._security import run_audited_tool

        log_file = tmp_path / "audit.jsonl"
        with patch.dict(os.environ, {"APM_MCP_AUDIT_LOG": str(log_file)}):
            result = await run_audited_tool(
                AsyncMock(return_value={"ok": True})(),
                action="test_action",
                params={"x": 1},
            )

        assert result == {"ok": True}
        entry = json.loads(log_file.read_text().strip())
        assert entry["outcome"] == "ok"

    @pytest.mark.asyncio
    async def test_exception_logs_error_type(self, tmp_path: Path) -> None:
        from synology_apm.mcp._security import run_audited_tool
        from synology_apm.sdk import ResourceNotFoundError

        async def _fail() -> None:
            raise ResourceNotFoundError("not found", "workload", "wl-001")

        log_file = tmp_path / "audit.jsonl"
        with patch.dict(os.environ, {"APM_MCP_AUDIT_LOG": str(log_file)}), pytest.raises(ToolError) as exc_info:
            await run_audited_tool(_fail(), action="test_action", params={})

        parsed = json.loads(str(exc_info.value))
        assert parsed["error"] == "not_found"
        entry = json.loads(log_file.read_text().strip())
        assert "ResourceNotFoundError" in entry["outcome"]

    @pytest.mark.asyncio
    async def test_audit_log_runs_in_thread(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """audit_log() does blocking file I/O; run_audited_tool must not call it
        directly on the event loop, so a slow/network-mounted log path can't stall
        other concurrent tool calls."""
        from synology_apm.mcp._security import run_audited_tool

        threads: list[int] = []
        monkeypatch.setattr(
            "synology_apm.mcp._security.audit_log", lambda *_: threads.append(threading.get_ident())
        )

        await run_audited_tool(AsyncMock(return_value={"ok": True})(), action="test_action", params={})

        assert len(threads) == 1
        assert threads[0] != threading.get_ident()

    @pytest.mark.asyncio
    async def test_cancelled_call_is_recorded_and_stays_cancelled(self, audit_log: Path) -> None:
        from synology_apm.mcp._security import run_audited_tool

        await _cancel_once_started(lambda hang: run_audited_tool(hang, action="test_action", params={"x": 1}))

        [entry] = audit_entries(audit_log)
        assert (entry["tool"], entry["params"], entry["outcome"]) == ("test_action", {"x": 1}, "error: CancelledError")

    @pytest.mark.asyncio
    async def test_call_cancelled_while_its_success_is_recorded_leaves_that_one_record(
        self, audit_log: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from synology_apm.mcp import _security

        loop = asyncio.get_running_loop()
        writing, written = asyncio.Event(), threading.Event()
        write = _security.audit_log

        def slow_write(action: str, params: dict[str, Any], outcome: str) -> None:
            loop.call_soon_threadsafe(writing.set)
            written.wait(5)
            write(action, params, outcome)

        monkeypatch.setattr(_security, "audit_log", slow_write)
        task = asyncio.create_task(
            _security.run_audited_tool(AsyncMock(return_value={"ok": True})(), action="test_action", params={})
        )
        await writing.wait()
        task.cancel()
        written.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        await loop.shutdown_default_executor()

        assert [entry["outcome"] for entry in audit_entries(audit_log)] == ["ok"]


async def _cancel_once_started(call: Callable[[Awaitable[Any]], Awaitable[Any]]) -> None:
    """Cancel call(hang) while it awaits hang, which never ends; return once every record is written."""
    started = asyncio.Event()

    async def hang() -> None:
        started.set()
        await asyncio.Event().wait()

    task = asyncio.ensure_future(call(hang()))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.get_running_loop().shutdown_default_executor()


class TestDestructiveTool:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(("confirm", "outcomes"), [
        (True, ["error: CancelledError"]), (False, []),
    ], ids=["confirmed", "preview"])
    async def test_only_a_confirmed_call_cancelled_while_it_resolves_is_recorded(
        self, audit_log: Path, confirm: bool, outcomes: list[str]
    ) -> None:
        from synology_apm.mcp._security import destructive_tool

        await _cancel_once_started(lambda hang: destructive_tool(
            confirm=confirm, action="delete_something", warning="...", resolve_coro=hang,
            preview_target_fn=lambda t: {}, execute_fn=AsyncMock(), params={},
        ))

        entries = audit_entries(audit_log) if audit_log.exists() else []
        assert [entry["outcome"] for entry in entries] == outcomes

    @pytest.mark.asyncio
    async def test_returns_preview_when_not_confirmed(self) -> None:
        from synology_apm.mcp._security import destructive_tool

        result = await destructive_tool(
            confirm=False,
            action="delete_something",
            warning="This is destructive.",
            resolve_coro=AsyncMock(return_value={"id": "x", "name": "foo"})(),
            preview_target_fn=lambda t: {"name": t["name"], "id": t["id"]},
            execute_fn=AsyncMock(),
            params={"id": "x"},
        )

        assert result["preview"] is True
        assert result["action"] == "delete_something"
        assert result["target"]["name"] == "foo"

    @pytest.mark.asyncio
    async def test_executes_when_confirmed(self) -> None:
        from synology_apm.mcp._security import destructive_tool

        execute = AsyncMock(return_value={"deleted": True})

        result = await destructive_tool(
            confirm=True,
            action="delete_something",
            warning="This is destructive.",
            resolve_coro=AsyncMock(return_value={"id": "x"})(),
            preview_target_fn=lambda t: {"id": t["id"]},
            execute_fn=lambda t: execute(t),
            params={"id": "x"},
        )

        assert result == {"deleted": True}
        execute.assert_called_once()

    @pytest.mark.asyncio
    async def test_resolve_error_returns_error_json(self) -> None:
        from synology_apm.mcp._security import destructive_tool
        from synology_apm.sdk import ResourceNotFoundError

        async def _fail() -> None:
            raise ResourceNotFoundError("not found", "workload", "wl-001")

        with pytest.raises(ToolError) as exc_info:
            await destructive_tool(
                confirm=True,
                action="delete_something",
                warning="...",
                resolve_coro=_fail(),
                preview_target_fn=lambda t: {},
                execute_fn=AsyncMock(),
                params={},
            )

        parsed = json.loads(str(exc_info.value))
        assert parsed["error"] == "not_found"

    @pytest.mark.asyncio
    async def test_resolve_error_with_confirm_is_audit_logged(self, tmp_path: Path) -> None:
        """A resolve failure during a confirm=True call is an attempted action
        that failed, and must leave an audit trail like an execute-time failure."""
        from synology_apm.mcp._security import destructive_tool
        from synology_apm.sdk import ResourceNotFoundError

        async def _fail() -> None:
            raise ResourceNotFoundError("not found", "workload", "wl-001")

        log_file = tmp_path / "audit.jsonl"
        with patch.dict(os.environ, {"APM_MCP_AUDIT_LOG": str(log_file)}), pytest.raises(ToolError) as exc_info:
            await destructive_tool(
                confirm=True,
                action="delete_something",
                warning="...",
                resolve_coro=_fail(),
                preview_target_fn=lambda t: {},
                execute_fn=AsyncMock(),
                params={"workload_id": "wl-001"},
            )

        parsed = json.loads(str(exc_info.value))
        assert parsed["error"] == "not_found"
        entry = json.loads(log_file.read_text().strip())
        assert entry["tool"] == "delete_something"
        assert entry["params"] == {"workload_id": "wl-001"}
        assert "ResourceNotFoundError" in entry["outcome"]

    @pytest.mark.asyncio
    async def test_resolve_error_without_confirm_is_not_audit_logged(self, tmp_path: Path) -> None:
        """A resolve failure during a confirm=False (preview-only) call attempted
        nothing, so it must not be logged."""
        from synology_apm.mcp._security import destructive_tool
        from synology_apm.sdk import ResourceNotFoundError

        async def _fail() -> None:
            raise ResourceNotFoundError("not found", "workload", "wl-001")

        log_file = tmp_path / "audit.jsonl"
        with patch.dict(os.environ, {"APM_MCP_AUDIT_LOG": str(log_file)}), pytest.raises(ToolError) as exc_info:
            await destructive_tool(
                confirm=False,
                action="delete_something",
                warning="...",
                resolve_coro=_fail(),
                preview_target_fn=lambda t: {},
                execute_fn=AsyncMock(),
                params={"workload_id": "wl-001"},
            )

        parsed = json.loads(str(exc_info.value))
        assert parsed["error"] == "not_found"
        assert not log_file.exists()

    @pytest.mark.asyncio
    async def test_preview_preserves_non_ascii(self) -> None:
        """Preview and execute paths must both surface non-ASCII resource names
        verbatim (no lossy mangling), not just the execute path."""
        from synology_apm.mcp._security import destructive_tool

        result = await destructive_tool(
            confirm=False,
            action="delete_something",
            warning="This is destructive.",
            resolve_coro=AsyncMock(return_value={"id": "x", "name": "vm-日本-01"})(),
            preview_target_fn=lambda t: {"name": t["name"], "id": t["id"]},
            execute_fn=AsyncMock(),
            params={"id": "x"},
        )

        assert result["target"]["name"] == "vm-日本-01"

    @pytest.mark.asyncio
    async def test_preview_target_fn_error_raises_tool_error(self) -> None:
        """A failure while building the preview (not just during resolve) must also
        raise the standardized ToolError instead of propagating unhandled."""
        from synology_apm.mcp._security import destructive_tool

        def _bad_preview(_target: Any) -> dict[str, Any]:
            raise AttributeError("boom")

        with pytest.raises(ToolError) as exc_info:
            await destructive_tool(
                confirm=False,
                action="delete_something",
                warning="...",
                resolve_coro=AsyncMock(return_value={"id": "x"})(),
                preview_target_fn=_bad_preview,
                execute_fn=AsyncMock(),
                params={},
            )

        parsed = json.loads(str(exc_info.value))
        assert parsed["error"] == "unexpected_error"


class TestConfirmOrPreview:
    def test_shape(self) -> None:
        from synology_apm.mcp._security import confirm_or_preview

        result = confirm_or_preview("delete_x", {"name": "foo"}, "Warning message.")
        assert result == {
            "preview": True,
            "action": "delete_x",
            "target": {"name": "foo"},
            "warning": "Warning message.",
        }
