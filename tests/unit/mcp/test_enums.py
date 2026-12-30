"""Parity tests: _enums.py Literal aliases must stay in sync with the SDK Enums they mirror.

A Literal that intentionally covers a strict subset of its Enum's values is declared below.
"""
from __future__ import annotations

from collections.abc import Iterator
from enum import Enum
from typing import Any, get_args

import pytest
from fastmcp import FastMCP

from synology_apm.mcp import _enums
from synology_apm.sdk import (
    LISTED_VERSION_STATUSES,
    APMActivityLogType,
    BackupActivityStatus,
    BackupServerType,
    DbActionOnError,
    FileServerType,
    GWSWorkloadType,
    LogLevel,
    M365WorkloadType,
    MachineOsType,
    MachineTaskScope,
    MachineWorkloadType,
    MssqlLogSetting,
    OracleLogSetting,
    RemoteStorageType,
    RestoreActivityStatus,
    RetentionType,
    SandboxAdapterModel,
    SandboxDiskController,
    SandboxKey,
    SandboxMachineType,
    SandboxVideoCard,
    ScheduleFrequency,
    ServerStatus,
    VerifyStatus,
    VersionStatus,
    WeekDay,
    WorkloadCategory,
    WorkloadStatus,
)

# (Literal, corresponding SDK Enum, values intentionally excluded from the Literal)
_PARITY_CASES = [
    pytest.param(_enums.MachineWorkloadTypeLiteral, MachineWorkloadType, set(), id="MachineWorkloadType"),
    pytest.param(_enums.M365WorkloadTypeLiteral, M365WorkloadType, set(), id="M365WorkloadType"),
    pytest.param(_enums.BackupActivityStatusLiteral, BackupActivityStatus, set(), id="BackupActivityStatus"),
    pytest.param(_enums.RestoreActivityStatusLiteral, RestoreActivityStatus, set(), id="RestoreActivityStatus"),
    pytest.param(_enums.ServerStatusLiteral, ServerStatus, set(), id="ServerStatus"),
    pytest.param(_enums.BackupServerTypeLiteral, BackupServerType, set(), id="BackupServerType"),
    pytest.param(_enums.LogLevelLiteral, LogLevel, set(), id="LogLevel"),
    pytest.param(_enums.FileServerTypeLiteral, FileServerType, set(), id="FileServerType"),
    pytest.param(_enums.VerifyStatusLiteral, VerifyStatus, set(), id="VerifyStatus"),
    pytest.param(
        _enums.VersionListStatusLiteral,
        VersionStatus,
        {s.value for s in VersionStatus} - {s.value for s in LISTED_VERSION_STATUSES},
        # A version listing only ever holds the SDK's listed statuses.
        id="VersionStatus-listed-only",
    ),
    pytest.param(_enums.SandboxVideoCardLiteral, SandboxVideoCard, set(), id="SandboxVideoCard"),
    pytest.param(_enums.SandboxMachineTypeLiteral, SandboxMachineType, set(), id="SandboxMachineType"),
    pytest.param(_enums.SandboxAdapterModelLiteral, SandboxAdapterModel, set(), id="SandboxAdapterModel"),
    pytest.param(_enums.SandboxDiskControllerLiteral, SandboxDiskController, set(), id="SandboxDiskController"),
    pytest.param(_enums.SandboxKeyLiteral, SandboxKey, set(), id="SandboxKey"),
    pytest.param(
        _enums.WorkloadStatusLiteral,
        WorkloadStatus,
        {"retired"},
        # WorkloadStatus.RETIRED is deliberately not offered here -- retirement is
        # filtered via the separate is_retired: bool parameter instead (see
        # MachineWorkloadCollection.list()'s docstring).
        id="WorkloadStatus-excludes-retired",
    ),
    pytest.param(_enums.GWSWorkloadTypeLiteral, GWSWorkloadType, set(), id="GWSWorkloadType"),
    pytest.param(_enums.WorkloadCategoryLiteral, WorkloadCategory, set(), id="WorkloadCategory"),
    pytest.param(_enums.ActivityLogTypeLiteral, APMActivityLogType, set(), id="APMActivityLogType"),
    pytest.param(_enums.RetentionTypeLiteral, RetentionType, set(), id="RetentionType"),
    pytest.param(
        _enums.ScheduleFrequencyLiteral, ScheduleFrequency, {"after_backup"}, id="ScheduleFrequency-of-a-plan",
    ),
    pytest.param(
        _enums.BackupCopyFrequencyLiteral, ScheduleFrequency, {"manual", "hourly"}, id="ScheduleFrequency-of-a-copy",
    ),
    pytest.param(_enums.MachineOsTypeLiteral, MachineOsType, set(), id="MachineOsType"),
    pytest.param(_enums.MachineTaskScopeLiteral, MachineTaskScope, set(), id="MachineTaskScope"),
    pytest.param(_enums.DbActionOnErrorLiteral, DbActionOnError, set(), id="DbActionOnError"),
    pytest.param(_enums.MssqlLogSettingLiteral, MssqlLogSetting, set(), id="MssqlLogSetting"),
    pytest.param(_enums.OracleLogSettingLiteral, OracleLogSetting, set(), id="OracleLogSetting"),
    pytest.param(_enums.RemoteStorageTypeLiteral, RemoteStorageType, set(), id="RemoteStorageType"),
]

# Literals whose values are not the values of an SDK enum.
_NOT_SDK_VALUES = {"WeekDayLiteral"}


@pytest.mark.parametrize(("literal", "enum_cls", "excluded"), _PARITY_CASES)
def test_literal_matches_sdk_enum_values(literal: Any, enum_cls: type[Enum], excluded: set[str]) -> None:
    literal_values = set(get_args(literal))
    enum_values = {member.value for member in enum_cls}
    assert literal_values == enum_values - excluded


def test_weekday_literal_has_the_names_of_the_sdk_weekdays() -> None:
    """WeekDay's values are numbers; to_dict() writes its members' names."""
    assert list(get_args(_enums.WeekDayLiteral)) == [day.name.lower() for day in WeekDay]


def test_every_literal_is_compared_with_its_sdk_enum() -> None:
    compared = [case.values[0] for case in _PARITY_CASES]
    missing = {
        name for name, literal in vars(_enums).items()
        if name.endswith("Literal") and name != "Literal" and literal not in compared
    }
    assert missing == _NOT_SDK_VALUES


def _enum_values(schema: Any) -> Iterator[frozenset[str]]:
    """The value set of every enumerated member of a JSON schema."""
    if isinstance(schema, dict):
        if isinstance(schema.get("enum"), list):
            yield frozenset(schema["enum"])
        for part in schema.values():
            yield from _enum_values(part)
    elif isinstance(schema, list):
        for part in schema:
            yield from _enum_values(part)


@pytest.mark.asyncio
async def test_every_enumerated_tool_parameter_uses_a_shared_literal(admin_server: FastMCP) -> None:
    shared = {
        frozenset(get_args(literal)) for name, literal in vars(_enums).items() if name.endswith("Literal")
    }
    tools = await admin_server.list_tools()
    found = {(tool.name, values) for tool in tools for values in _enum_values(tool.parameters)}

    assert found
    assert [(name, sorted(values)) for name, values in found if values not in shared] == []
