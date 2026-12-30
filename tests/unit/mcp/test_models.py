"""Tests for _models.py: the schemas of the write objects, and what the models accept."""
from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterator
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastmcp import FastMCP
from pydantic import BaseModel, Field

from synology_apm.mcp._models import (
    CollabServiceInput,
    DbConfigInput,
    FileServerConfigInput,
    GWSAutoBackupRuleInput,
    GWSPlanInput,
    M365AutoBackupRuleInput,
    M365CollabSettingsInput,
    M365PlanInput,
    MachinePlanInput,
    PcConfigInput,
    PsConfigInput,
    RemoteStorageInput,
    RetirementPlanInput,
    Section,
    SharedDriveSettingInput,
    TieringPlanInput,
    Value,
    VmConfigInput,
    changes_of,
)
from synology_apm.sdk import (
    M365AutoBackupRuleListResult,
    MachineDbConfig,
    MachinePcConfig,
    MachinePsConfig,
    MachineVmConfig,
    ProtectionPlan,
    RetirementPlan,
    TieringPlan,
    WorkloadCategory,
)
from tests.compat.mcp_tools import normalize_schema
from tests.compat.representatives import representative_models
from tests.unit.mcp.conftest import client_error

# (create tool, update tool, their object parameter)
_WRITE_TOOLS = [
    ("create_machine_protection_plan", "update_machine_protection_plan", "plan"),
    ("create_m365_protection_plan", "update_m365_protection_plan", "plan"),
    ("create_gws_protection_plan", "update_gws_protection_plan", "plan"),
    ("create_retirement_plan", "update_retirement_plan", "plan"),
    ("create_tiering_plan", "update_tiering_plan", "plan"),
    ("add_remote_storage", "update_remote_storage", "storage"),
    ("create_m365_auto_backup_rule", "update_m365_auto_backup_rule", "rule"),
    ("create_gws_auto_backup_rule", "update_gws_auto_backup_rule", "rule"),
    ("add_machine_file_server", "update_machine_file_server", "fs_config"),
]
# (update tool, its object parameter) for settings that are never created
_SETTINGS_TOOLS = [
    ("update_m365_collab_settings", "collab_settings"),
    ("update_gws_collab_settings", "shared_drive_setting"),
]
# The objects inside a write object that an update replaces whole, by their path.
_VALUES = {("plan", "destination"), ("plan", "backup_copy_policy", "destination")}
# What a write tool may take beside its object: what the object belongs to, and how the call behaves.
_BESIDE_THE_OBJECT = {
    "plan_id", "storage_id", "rule_uid", "tenant_id", "domain", "namespace", "workload",
    "trigger_backup", "discard_unreadable_backup_copy",
}
# The one write tool whose settings are parameters.
_FLAT_WRITE_TOOL = "update_gws_protected_account_types"
# Settings of one run, not of a resource: they are not a model.
_NOT_A_MODEL = ("start_machine_sandbox", "settings")

Path = tuple[str, ...]


async def _write_object(server: FastMCP, tool_name: str, parameter: str) -> dict[str, Any]:
    tool = await server.get_tool(tool_name)
    assert tool is not None
    schema: dict[str, Any] = normalize_schema(tool.parameters)["properties"][parameter]
    return schema


def _objects(schema: Any, path: Path) -> Iterator[tuple[Path, dict[str, Any]]]:
    """Every object with named properties in a schema, with its path."""
    if isinstance(schema, list):
        for part in schema:
            yield from _objects(part, path)
    elif isinstance(schema, dict):
        if "properties" in schema:
            yield path, schema
            for name, part in schema["properties"].items():
                yield from _objects(part, (*path, name))
        for keyword in ("anyOf", "oneOf", "items"):
            yield from _objects(schema.get(keyword), path)


async def _parameters(server: FastMCP) -> dict[str, dict[str, Any]]:
    """The parameters of every tool, by name, each with its schema."""
    return {tool.name: normalize_schema(tool.parameters)["properties"] for tool in await server.list_tools()}


@pytest.mark.asyncio
async def test_every_object_says_which_fields_are_sent(admin_server: FastMCP) -> None:
    objects = [
        ((tool, *path), schema)
        for tool, parameters in (await _parameters(admin_server)).items() for name, parameter in parameters.items()
        for path, schema in _objects(parameter, (name,))
    ]

    assert {tool for (tool, *_), _ in objects} > {tool for pair in _WRITE_TOOLS for tool in pair[:2]}
    for path, schema in objects:
        if path[:2] != _NOT_A_MODEL:
            assert schema["additionalProperties"] is False, path
        for name, field in schema["properties"].items():
            place, description = (*path, name), field.get("description", "")
            assert field.get("readOnly", False) == description.startswith("Read-only."), place
            assert field.get("writeOnly", False) == description.startswith("Write-only."), place
            if any(part in name for part in ("key", "secret", "password")):
                assert field.get("writeOnly"), place
            assert not name.endswith("_json"), place


@pytest.mark.asyncio
async def test_every_write_tool_takes_one_object(admin_server: FastMCP) -> None:
    objects = {tool: parameter for *pair, parameter in _WRITE_TOOLS for tool in pair} | dict(_SETTINGS_TOOLS)
    parameters = await _parameters(admin_server)

    assert not [name for names in parameters.values() for name in names if name.endswith("_json")]
    written = {tool for tool in parameters if tool.startswith(("add_", "create_", "update_"))}
    assert written == {*objects, _FLAT_WRITE_TOOL}
    for tool, parameter in objects.items():
        assert next(_objects(parameters[tool][parameter], ()), None), tool
        assert set(parameters[tool]) - {parameter} <= _BESIDE_THE_OBJECT, tool


def _update_form(schema: dict[str, Any], path: Path) -> dict[str, Any]:
    """The schema an update object must have, given the create object's."""
    if path in _VALUES:
        return schema
    result = {keyword: value for keyword, value in schema.items() if keyword != "required"}
    if "anyOf" in schema:
        result["anyOf"] = [_update_form(option, path) for option in schema["anyOf"]]
    if "properties" in schema:
        result["properties"] = {
            name: field if field.get("readOnly") else {
                keyword: value for keyword, value in _update_form(field, (*path, name)).items() if keyword != "default"
            }
            for name, field in schema["properties"].items()
        }
    return result


@pytest.mark.asyncio
@pytest.mark.parametrize(("create", "update", "parameter"), _WRITE_TOOLS)
async def test_the_update_object_is_the_create_object_without_required_and_defaults(
    admin_server: FastMCP, create: str, update: str, parameter: str
) -> None:
    created = await _write_object(admin_server, create, parameter)
    updated = await _write_object(admin_server, update, parameter)

    assert created["required"]
    assert updated == _update_form(created, (parameter,))


@pytest.mark.asyncio
@pytest.mark.parametrize(("tool_name", "parameter"), _SETTINGS_TOOLS)
async def test_a_settings_object_requires_nothing_and_shows_no_default(
    admin_server: FastMCP, tool_name: str, parameter: str
) -> None:
    for path, schema in _objects(await _write_object(admin_server, tool_name, parameter), (parameter,)):
        assert "required" not in schema, path
        fields = {name: field for name, field in schema["properties"].items() if not field.get("readOnly")}
        assert not [name for name, field in fields.items() if "default" in field], path


def _enumerations(schema: Any) -> Iterator[list[str]]:
    if isinstance(schema, dict):
        if isinstance(schema.get("enum"), list):
            yield schema["enum"]
        for part in schema.values():
            yield from _enumerations(part)
    elif isinstance(schema, list):
        for part in schema:
            yield from _enumerations(part)


@pytest.mark.asyncio
async def test_weekdays_are_full_names_everywhere(admin_server: FastMCP) -> None:
    weekdays = [
        values for tool in await admin_server.list_tools() for values in _enumerations(tool.parameters)
        if any(value.startswith("mon") for value in values)
    ]

    assert weekdays
    names = ["sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"]
    assert all(values == names for values in weekdays)


@pytest.mark.parametrize(("model", "config"), [
    (VmConfigInput, MachineVmConfig()), (PcConfigInput, MachinePcConfig()), (PsConfigInput, MachinePsConfig()),
    (DbConfigInput, MachineDbConfig()),
], ids=["vm", "pc", "ps", "db"])
def test_config_defaults_are_the_sdks(
    model: type[BaseModel], config: MachineVmConfig | MachinePcConfig | MachinePsConfig | MachineDbConfig
) -> None:
    assert model().model_dump() == config.to_dict()


_REPRESENTATIVES = representative_models()
# No SaaS plan has a backup window; one representative does.
_SCHEDULED_PLANS = {
    name: plan if plan.category is WorkloadCategory.MACHINE else dataclasses.replace(plan, backup_window=None)
    for name, plan in _REPRESENTATIVES["ProtectionPlan"].items()
    if isinstance(plan, ProtectionPlan) and plan.policy is not None and plan.policy.schedule is not None
}
_PLAN_INPUTS = {"machine": MachinePlanInput, "m365": M365PlanInput, "gws": GWSPlanInput}


@pytest.mark.parametrize(("model", "result"), [
    pytest.param(_PLAN_INPUTS[plan.category.value], plan, id=f"ProtectionPlan-{name}")
    for name, plan in _SCHEDULED_PLANS.items()
] + [
    pytest.param(RetirementPlanInput, plan, id=f"RetirementPlan-{name}")
    for name, plan in _REPRESENTATIVES["RetirementPlan"].items()
    if isinstance(plan, RetirementPlan) and plan.retention is not None
] + [
    pytest.param(TieringPlanInput, plan, id=f"TieringPlan-{name}")
    for name, plan in _REPRESENTATIVES["TieringPlan"].items()
    if isinstance(plan, TieringPlan) and plan.destination is not None
] + [
    pytest.param(RemoteStorageInput, storage, id=f"RemoteStorage-{name}")
    for name, storage in _REPRESENTATIVES["RemoteStorage"].items()
] + [
    pytest.param(model, value, id=f"{name}-{case}")
    for name, model in {
        "M365AutoBackupRule": M365AutoBackupRuleInput,
        "GWSAutoBackupRule": GWSAutoBackupRuleInput,
        "M365CollabServiceSetting": CollabServiceInput,
        "GWSSharedDriveSetting": SharedDriveSettingInput,
        "FileServerConfig": FileServerConfigInput,
    }.items()
    for case, value in _REPRESENTATIVES[name].items()
])
def test_a_get_result_can_be_sent_back(
    model: type[BaseModel], result: Any
) -> None:
    sent = result.to_dict()

    accepted = model.model_validate(sent).model_dump(mode="json")
    not_shown = {name: accepted.pop(name) for name in set(accepted) - set(sent)}
    assert accepted == sent
    assert all(model.model_fields[name].json_schema_extra == {"writeOnly": True} for name in not_shown)


def test_the_collaboration_settings_of_a_list_result_can_be_sent_back() -> None:
    for result in _REPRESENTATIVES["M365AutoBackupRuleListResult"].values():
        assert isinstance(result, M365AutoBackupRuleListResult)
        sent = result.to_dict()["collab_settings"]
        accepted = M365CollabSettingsInput.model_validate(sent)
        assert accepted.model_dump(mode="json", exclude_unset=True) == sent


class _Leaf(Section):
    count: int = Field(ge=1)


class _Reference(Value):
    identifier: str
    vault: str | None = None


class _Whole(Section):
    """A setting."""

    leaf: _Leaf | None = None
    reference: _Reference


class TestChangesOf:
    def test_sections_that_can_be_null_are_converted_and_values_are_not(self) -> None:
        changes = changes_of(_Whole)
        given: list[dict[str, Any]] = [
            {}, {"leaf": None}, {"leaf": {}}, {"leaf": {"count": 1}}, {"reference": {"identifier": "stor-001"}},
        ]

        assert [changes.model_validate(value).model_dump(exclude_unset=True) for value in given] == given
        assert changes.model_json_schema()["description"] == "A setting."

    @pytest.mark.parametrize("value", [
        {"leaf": {"count": 0}}, {"leaf": {"size": 1}}, {"other": 1}, {"reference": {}}, {"reference": None},
    ], ids=["bound", "unknown-nested", "unknown", "incomplete-value", "null"])
    def test_what_the_create_model_rejects_in_a_given_field_is_rejected(self, value: dict[str, Any]) -> None:
        with pytest.raises(ValueError, match="validation error"):
            changes_of(_Whole).model_validate(value)


class TestClockTime:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("value", ["22", "22:05:30", "", "24:00", "7:05"])
    async def test_anything_but_hh_mm_is_rejected(
        self, mock_apm: MagicMock, client_server: Callable[[str], FastMCP], value: str
    ) -> None:
        error = await client_error(
            client_server("admin"), "update_tiering_plan", {"plan_id": "tier-001", "plan": {"daily_check_time": value}},
        )

        assert (error["error"], error["argument"]) == ("invalid_argument", "plan.daily_check_time")
        assert mock_apm.mock_calls == []
