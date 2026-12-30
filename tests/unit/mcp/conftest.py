"""Shared fixtures for MCP unit tests."""
from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from types import UnionType
from typing import Annotated, Any, Union, cast, get_args, get_origin, get_type_hints
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from pydantic import BaseModel, TypeAdapter

from synology_apm.sdk import (
    ActivityWorkloadType,
    BackupActivity,
    BackupActivityStatus,
    BackupCopyConfig,
    BackupServer,
    GWSPlanCreateRequest,
    GWSUserInfo,
    GWSWorkload,
    GWSWorkloadType,
    HypervisorType,
    LocationInfo,
    M365ExportActivity,
    M365ExportStatus,
    M365PlanCreateRequest,
    M365UserInfo,
    M365Workload,
    M365WorkloadType,
    MachinePlanCreateRequest,
    MachineWorkload,
    MachineWorkloadType,
    ProtectionPlan,
    ProtectionRetentionPolicy,
    ProtectionSchedule,
    RemoteStorage,
    RestoreActivity,
    RestoreActivityStatus,
    RetentionType,
    ScheduleFrequency,
    TieringPlan,
    VersionStatus,
    WorkloadCategory,
    WorkloadStatus,
    WorkloadVersion,
)
from tests.unit.client_double import make_mock_client


@pytest.fixture
def mock_apm() -> Any:
    """Return a double of the APM client for configuring per-test SDK return values."""
    return make_mock_client()


@pytest.fixture
def mock_ctx(mock_apm: MagicMock) -> MagicMock:
    """Return a mocked FastMCP Context with lifespan_context["apm"] set."""
    ctx = MagicMock()
    ctx.lifespan_context = {"apm": mock_apm}
    return ctx


@pytest.fixture(scope="session")
def admin_server() -> FastMCP:
    """Return a FastMCP server with every tool registered (mode="admin").

    Session-scoped: registration depends only on mode, not on any per-test mock
    (the APM client is looked up from ctx.lifespan_context at call time, not baked
    in at registration).
    """
    from synology_apm.mcp._server import create_server

    return create_server(mode="admin")


@pytest.fixture
def resource_server(mock_apm: MagicMock) -> FastMCP:
    """Return a FastMCP server with only resources registered, plus a real
    lifespan yielding mock_apm — required because FastMCP resolves a resource's
    ctx via contextvar-based dependency injection rather than accepting it as an
    overridable argument (unlike tools), so exercising real resource wiring needs
    an in-memory fastmcp.Client session rather than a direct .fn() call.
    """
    from synology_apm.mcp import resources

    @asynccontextmanager
    async def lifespan(server: FastMCP) -> AsyncIterator[dict[str, Any]]:
        yield {"apm": mock_apm}

    server = FastMCP("synology-apm", lifespan=lifespan)
    resources.register(server)
    return server


@pytest.fixture
def client_server(mock_apm: MagicMock) -> Callable[[str], FastMCP]:
    """Return a factory: client_server(mode) builds a real server with that mode's tools and a
    lifespan yielding mock_apm.

    Use it with an in-memory ``fastmcp.Client`` when a test needs FastMCP's real argument
    validation or result conversion, which ``call_tool()`` skips.
    """
    from synology_apm.mcp._server import create_server

    @asynccontextmanager
    async def lifespan(server: FastMCP) -> AsyncIterator[dict[str, Any]]:
        yield {"apm": mock_apm}

    def build(mode: str) -> FastMCP:
        return create_server(mode=mode, lifespan=lifespan)

    return build


@pytest.fixture
def audit_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Enable the audit log for this test; return its path (absent until a line is written)."""
    path = tmp_path / "audit.jsonl"
    monkeypatch.setenv("APM_MCP_AUDIT_LOG", str(path))
    return path


def audit_entries(path: Path) -> list[dict[str, Any]]:
    """The JSON entries of an audit log file, in order."""
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


async def call_tool(server: FastMCP, tool_name: str, ctx: Any, **kwargs: Any) -> dict[str, Any]:
    """Call the function of a tool registered on server (so mode gating applies) directly.

    An argument whose parameter takes a pydantic model is validated into that model, as FastMCP
    does, so a test passes plain dicts; a value the model rejects raises pydantic's ValidationError.
    FastMCP's other argument validation and its result conversion are skipped; use
    ``client_server`` when a test needs them.
    """
    tool = await server.get_tool(tool_name)
    assert tool is not None, f"tool {tool_name!r} is not registered"
    function = tool.fn  # type: ignore[attr-defined]
    parameters = get_type_hints(function, include_extras=True)
    arguments = {
        name: TypeAdapter(parameters[name]).validate_python(value) if _takes_model(parameters.get(name)) else value
        for name, value in kwargs.items()
    }
    result = await function(ctx=ctx, **arguments)
    return cast("dict[str, Any]", result)


def _takes_model(annotation: Any) -> bool:
    """Whether a parameter's annotation is a pydantic model, or a union with one."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return True
    return get_origin(annotation) in (Annotated, Union, UnionType) and any(map(_takes_model, get_args(annotation)))


def workload_key(workload: MachineWorkload | M365Workload | GWSWorkload) -> dict[str, str]:
    """The key a caller passes to address the workload, and that lists and get return beside it."""
    if isinstance(workload, M365Workload):
        return {
            "category": "m365", "workload_id": workload.workload_id, "namespace": workload.namespace,
            "tenant_id": workload.tenant_id, "workload_type": workload.workload_type.value,
        }
    if isinstance(workload, GWSWorkload):
        return {
            "category": "gws", "workload_id": workload.workload_id, "namespace": workload.namespace,
            "domain": workload.domain, "workload_type": workload.workload_type.value,
        }
    return {"category": "machine", "workload_id": workload.workload_id, "namespace": workload.namespace}


def plan_request(
    plan: ProtectionPlan, destination: BackupServer | RemoteStorage | None = None
) -> MachinePlanCreateRequest | M365PlanCreateRequest | GWSPlanCreateRequest:
    """The request that gives a plan the settings of the one passed, whose Backup Copy goes to `destination`."""
    assert plan.policy is not None
    assert plan.policy.schedule is not None
    copy = plan.backup_copy_policy
    assert (copy is None) == (destination is None)
    shared: dict[str, Any] = dict(
        name=plan.name, retention=plan.policy.retention, schedule=plan.policy.schedule, description=plan.description,
        is_immutable=plan.is_immutable, run_schedule_by_controller_time=plan.run_schedule_by_controller_time,
        backup_copy=BackupCopyConfig(destination=destination, retention=copy.retention, schedule=copy.schedule)
        if copy is not None and destination is not None else None,
    )
    if plan.category is WorkloadCategory.M365:
        return M365PlanCreateRequest(**shared)
    if plan.category is WorkloadCategory.GWS:
        return GWSPlanCreateRequest(**shared)
    return MachinePlanCreateRequest(
        **shared, vm_config=plan.vm_config, pc_config=plan.pc_config, ps_config=plan.ps_config,
        db_config=plan.db_config, backup_window=plan.backup_window, tasks=plan.tasks,
    )


async def tool_error(server: FastMCP, tool_name: str, ctx: Any, **kwargs: Any) -> dict[str, Any]:
    """Make a call_tool() call that must fail; return the error dict it fails with."""
    with pytest.raises(ToolError) as exc_info:
        await call_tool(server, tool_name, ctx, **kwargs)
    return cast("dict[str, Any]", json.loads(str(exc_info.value)))


async def client_error(server: FastMCP, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Make a call through a real client that must fail; return the error dict the client gets."""
    async with Client(server) as client:
        with pytest.raises(ToolError) as exc_info:
            await client.call_tool(tool_name, arguments)
    return cast("dict[str, Any]", json.loads(str(exc_info.value)))


async def assert_destructive_preview_then_execute(
    server: FastMCP,
    ctx: Any,
    tool_name: str,
    tool_kwargs: dict[str, Any],
    execute_mock: AsyncMock,
    expected_target: dict[str, Any] | None = None,
) -> None:
    """Call a destructive tool (confirm=False then confirm=True) through its real
    wiring, asserting the preview-then-execute contract shared by every
    delete/retire tool: no execution without confirmation, exactly one execution
    once confirmed, whose result repeats what the call addressed."""
    preview = await call_tool(server, tool_name, ctx, confirm=False, **tool_kwargs)
    assert preview["preview"] is True
    if expected_target is not None:
        assert preview["target"] == expected_target
    execute_mock.assert_not_called()

    result = await call_tool(server, tool_name, ctx, confirm=True, **tool_kwargs)
    assert result == {"ok": True, **tool_kwargs}
    execute_mock.assert_called_once()


# ── Model factory helpers ─────────────────────────────────────────────────────

def make_protection_plan(**kwargs: Any) -> ProtectionPlan:
    from synology_apm.sdk import ProtectionPlanPolicy

    defaults: dict[str, Any] = dict(
        plan_id="plan-001",
        name="Daily Backup",
        category=WorkloadCategory.MACHINE,
        description="",
        workload_count=5,
        successful_workload_count=4,
        unsuccessful_workload_count=1,
        is_immutable=False,
        policy=ProtectionPlanPolicy(
            retention=ProtectionRetentionPolicy(
                retention_type=RetentionType.KEEP_DAYS,
                days=30,
            ),
            schedule=ProtectionSchedule(
                frequency=ScheduleFrequency.DAILY,
                start_time=None,
            ),
        ),
        backup_copy_policy=None,
        backup_copy_status=None,
        run_schedule_by_controller_time=False,
        vm_config=None,
        pc_config=None,
        ps_config=None,
        db_config=None,
        backup_window=None,
        tasks=None,
    )
    defaults.update(kwargs)
    return ProtectionPlan(**defaults)


def make_machine_workload(**kwargs: Any) -> MachineWorkload:
    from datetime import UTC, datetime

    defaults: dict[str, Any] = dict(
        workload_id="123e4567-e89b-12d3-a456-426614174001",
        name="vm-web-01",
        category=WorkloadCategory.MACHINE,
        workload_type=MachineWorkloadType.VM,
        namespace="default",
        last_backup_at=datetime(2026, 7, 14, 2, 0, tzinfo=UTC),
        is_retired=False,
        protected_data_bytes=50_000_000_000,
        status=WorkloadStatus.SUCCESS,
        plan=make_protection_plan(),
        backup_progress=None,
        items_backed_up=None,
        backup_server=LocationInfo(is_remote_storage=False, identifier="srv-001", name="apm-server-01", endpoint="192.0.2.1", vault=None),
        backup_copy_destination=None,
        backup_copy_data_bytes=0,
        agent_version="1.2.0",
        verify_status=None,
        device_uuid=None,
        ip_address="192.0.2.100",
        inventory_name="vm-web-01",
        inventory_type=HypervisorType.VSPHERE_ESXI,
        fs_config=None,
    )
    defaults.update(kwargs)
    return MachineWorkload(**defaults)


def make_workload_version(**kwargs: Any) -> WorkloadVersion:
    from datetime import UTC, datetime
    defaults: dict[str, Any] = dict(
        version_id="ver-001",
        workload_id="123e4567-e89b-12d3-a456-426614174001",
        namespace="default",
        created_at=datetime(2026, 7, 14, 2, 0, tzinfo=UTC),
        status=VersionStatus.SUCCESS,
        execution_id="exec-001",
        locked=False,
        changed_size_bytes=1_000_000,
    )
    defaults.update(kwargs)
    return WorkloadVersion(**defaults)


def make_backup_activity(**kwargs: Any) -> BackupActivity:
    from datetime import UTC, datetime
    defaults: dict[str, Any] = dict(
        activity_id="act-001",
        execution_id="exec-001",
        namespace="default",
        category=WorkloadCategory.MACHINE,
        workload_type=ActivityWorkloadType.MACHINE_VM,
        workload_id="123e4567-e89b-12d3-a456-426614174001",
        workload_namespace="default",
        workload_name="vm-web-01",
        plan_name="Daily Backup",
        started_at=datetime(2026, 7, 14, 2, 0, tzinfo=UTC),
        finished_at=datetime(2026, 7, 14, 2, 30, tzinfo=UTC),
        duration_seconds=1800,
        data_transferred_bytes=1_000_000,
        progress=100,
        status=BackupActivityStatus.SUCCESS,
    )
    defaults.update(kwargs)
    return BackupActivity(**defaults)


def make_restore_activity(**kwargs: Any) -> RestoreActivity:
    from datetime import UTC, datetime
    defaults: dict[str, Any] = dict(
        activity_id="rst-001",
        execution_id="exec-rst-001",
        namespace="default",
        category=WorkloadCategory.MACHINE,
        workload_type=ActivityWorkloadType.MACHINE_VM,
        workload_id="123e4567-e89b-12d3-a456-426614174001",
        workload_namespace="default",
        workload_name="vm-web-01",
        plan_name="Daily Backup",
        started_at=datetime(2026, 7, 14, 3, 0, tzinfo=UTC),
        finished_at=datetime(2026, 7, 14, 3, 15, tzinfo=UTC),
        duration_seconds=900,
        data_transferred_bytes=500_000,
        progress=100,
        status=RestoreActivityStatus.SUCCESS,
    )
    defaults.update(kwargs)
    return RestoreActivity(**defaults)


def make_tiering_plan(**kwargs: Any) -> TieringPlan:
    from datetime import time
    defaults: dict[str, Any] = dict(
        plan_id="tier-001",
        name="30-Day Tiering",
        description="",
        tiering_after_days=30,
        daily_check_time=time(2, 0),
        destination=None,
        server_count=2,
        tiering_status=None,
        run_schedule_by_controller_time=False,
    )
    defaults.update(kwargs)
    return TieringPlan(**defaults)


def make_export_activity(**kwargs: Any) -> M365ExportActivity:
    defaults: dict[str, Any] = dict(
        activity_id="exp-001",
        execution_id="exec-exp-001",
        namespace="default",
        workload_id="wl-001",
        workload_namespace="default",
        source_name="alice@contoso.com",
        is_archive_mail=False,
        status=M365ExportStatus.READY_TO_DOWNLOAD,
        started_at=None,
        finished_at=None,
        version_timestamp=None,
    )
    defaults.update(kwargs)
    return M365ExportActivity(**defaults)


def make_gws_workload(**kwargs: Any) -> GWSWorkload:
    from datetime import UTC, datetime
    defaults: dict[str, Any] = dict(
        workload_id="123e4567-e89b-12d3-a456-426614174003",
        name="alice@gwsdemo.example.com",
        category=WorkloadCategory.GWS,
        workload_type=GWSWorkloadType.MAIL,
        namespace="default",
        domain="gwsdemo.example.com",
        last_backup_at=datetime(2026, 7, 14, 3, 0, tzinfo=UTC),
        is_retired=False,
        protected_data_bytes=500_000_000,
        status=WorkloadStatus.SUCCESS,
        plan=make_protection_plan(category=WorkloadCategory.GWS),
        backup_progress=None,
        items_backed_up=None,
        backup_server=LocationInfo(
            is_remote_storage=False, identifier="srv-001",
            name="apm-server-01", endpoint="192.0.2.1", vault=None,
        ),
        backup_copy_destination=None,
        backup_copy_data_bytes=0,
        info=GWSUserInfo(email="alice@gwsdemo.example.com"),
        backup_user=None,
        is_anomaly=False,
    )
    defaults.update(kwargs)
    return GWSWorkload(**defaults)


def make_m365_workload(**kwargs: Any) -> M365Workload:
    from datetime import UTC, datetime
    defaults: dict[str, Any] = dict(
        workload_id="123e4567-e89b-12d3-a456-426614174002",
        name="alice@contoso.com",
        category=WorkloadCategory.M365,
        workload_type=M365WorkloadType.EXCHANGE,
        namespace="default",
        tenant_id="tenant-001",
        last_backup_at=datetime(2026, 7, 14, 3, 0, tzinfo=UTC),
        is_retired=False,
        protected_data_bytes=500_000_000,
        status=WorkloadStatus.SUCCESS,
        plan=make_protection_plan(category=WorkloadCategory.M365),
        backup_progress=None,
        backup_server=LocationInfo(
            is_remote_storage=False, identifier="srv-001",
            name="apm-server-01", endpoint="192.0.2.1", vault=None,
        ),
        backup_copy_destination=None,
        backup_copy_data_bytes=0,
        info=M365UserInfo(user_principal_name="alice@contoso.com"),
    )
    defaults.update(kwargs)
    return M365Workload(**defaults)
