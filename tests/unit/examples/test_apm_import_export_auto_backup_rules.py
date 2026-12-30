"""Unit tests for the auto-backup rules of examples/apm_import_export.py.

What Microsoft 365 and Google Workspace have in common runs for both; the settings that only one of
them has are tested on their own.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from _apm_import_export.auto_backup_rules import AutoBackupRules
from _apm_import_export.gws_rules import GWSAutoBackupRules
from _apm_import_export.kind import ExportContext, ImportContext
from _apm_import_export.m365_rules import M365AutoBackupRules

from synology_apm.sdk import (
    APMError,
    GWSAutoBackupRule,
    GWSAutoBackupRuleListResult,
    GWSSharedDriveSetting,
    M365AutoBackupRule,
    M365AutoBackupRuleListResult,
    M365CollabServiceSetting,
    WorkloadCategory,
)
from tests.unit.examples._fixtures import make_backup_server, make_fake_apm, make_protection_plan
from tests.unit.examples._import_export_kinds import make_import_context, plan_import, run_import_of

_PLAN_UUID = "123e4567-e89b-12d3-a456-426614174002"
_RULE_UUID = "123e4567-e89b-12d3-a456-426614174011"
_GROUP_UUID = "123e4567-e89b-12d3-a456-426614174012"
_TENANT = "123e4567-e89b-12d3-a456-426614174060"
_DOMAIN = "gwsdemo.example.com"
_NAMESPACE = "ns-apm-server-01"

_REFS = {"backup_server_ref": "server-1", "plan_ref": "plan-2"}
_NO_M365_SERVICE = M365CollabServiceSetting(plan_id="", namespace="")
_M365_SERVICE = M365CollabServiceSetting(plan_id=_PLAN_UUID, namespace=_NAMESPACE)
_SHARED_DRIVE = GWSSharedDriveSetting(plan_id=_PLAN_UUID, namespace=_NAMESPACE, backup_user_id="")


def _m365_current(*rules: M365AutoBackupRule, **services: M365CollabServiceSetting) -> M365AutoBackupRuleListResult:
    names = ("group_exchange", "mysite", "sharepoint", "teams")
    return M365AutoBackupRuleListResult(
        rules=rules, **{name: services.get(name, _NO_M365_SERVICE) for name in names},
    )


def _gws_current(
    *rules: GWSAutoBackupRule, shared_drive: GWSSharedDriveSetting | None = None,
    unlicensed: bool = False, archived: bool = False,
) -> GWSAutoBackupRuleListResult:
    return GWSAutoBackupRuleListResult(
        rules=rules, shared_drive_setting=shared_drive,
        include_unlicensed_accounts=unlicensed, include_archived_accounts=archived,
    )


@dataclass(frozen=True)
class Case:
    """The names and values that the common tests need for one of the two."""
    kind: type[AutoBackupRules]
    prefix: str
    scope_word: str
    scope: str
    groups: Sequence[str]
    nothing_set: Any
    rule: Any            # a rule of the target, for the plan and backup server of _REFS
    rule_set: Any
    service: str         # a collaboration service
    service_type: str
    service_setting: Any
    service_set: Any

    @property
    def rule_type(self) -> str:
        return f"{self.prefix}_user_rule"

    def rules_of(self, apm: MagicMock) -> Any:
        return getattr(apm, self.prefix).auto_backup_rules

    def target(self, current: Any = None) -> MagicMock:
        """A target whose scope has the given rules and settings."""
        apm = make_fake_apm()
        rules = self.rules_of(apm)
        rules.list = AsyncMock(return_value=self.nothing_set if current is None else current)
        for method in ("create", "update", "update_collab_settings", "update_protected_account_types"):
            setattr(rules, method, AsyncMock())
        return apm

    def context(self, *blocks: Any, **options: Any) -> ImportContext:
        """An import of blocks, which are for the scope of this case unless they say otherwise."""
        ref_field = f"{self.scope_word}_ref"
        scope_field = "tenant_id" if self.prefix == "m365" else "domain"
        data = {
            "protection_plans": [{"ref_key": "plan-2", "name_or_id": "Cloud Backup"}],
            "saas_tenants" if self.prefix == "m365" else "gws_domains": [
                {"ref_key": "scope-1", scope_field: self.scope},
            ],
            f"{self.prefix}_auto_backup_rules": [
                {ref_field: "scope-1", **block} if isinstance(block, dict) else block for block in blocks
            ],
        }
        plan = make_protection_plan(
            plan_id=_PLAN_UUID, name="Cloud Backup", category=WorkloadCategory(self.prefix)
        )
        defaults: dict[str, Any] = {
            "servers_by_ref": {"server-1": make_backup_server(namespace=_NAMESPACE)}, "plans": [plan],
        }
        return make_import_context(data, **{**defaults, **options})


_M365_RULE = M365AutoBackupRule(
    uid=_RULE_UUID, namespace=_NAMESPACE, tenant_id=_TENANT, plan_id=_PLAN_UUID,
    exchange_group_ids=(_GROUP_UUID,), onedrive_group_ids=(), chat_group_ids=(),
)
_GWS_RULE = GWSAutoBackupRule(
    uid=_RULE_UUID, namespace=_NAMESPACE, domain=_DOMAIN, plan_id=_PLAN_UUID,
    mail_group_ids=(_GROUP_UUID,), calendar_group_ids=(), contact_group_ids=(), drive_group_ids=(),
)
_M365 = Case(
    M365AutoBackupRules, "m365", "tenant", _TENANT, ("exchange", "onedrive", "chat"),
    _m365_current(), _M365_RULE, _m365_current(_M365_RULE),
    "sharepoint", "m365_collab_services", _M365_SERVICE, _m365_current(sharepoint=_M365_SERVICE),
)
_GWS = Case(
    GWSAutoBackupRules, "gws", "domain", _DOMAIN, ("mail", "calendar", "contact", "drive"),
    _gws_current(), _GWS_RULE, _gws_current(_GWS_RULE),
    "shared_drive", "gws_shared_drive", _SHARED_DRIVE, _gws_current(shared_drive=_SHARED_DRIVE),
)

both = pytest.mark.parametrize("case", [_M365, _GWS], ids=["m365", "gws"])


# ── User rules ────────────────────────────────────────────────────────────────


@both
async def test_new_rule_is_created(case: Case) -> None:
    apm = case.target()
    first_group = case.groups[0]
    block = {"user_rules": [{**_REFS, f"{first_group}_groups": [_GROUP_UUID]}]}

    assert await run_import_of(case.kind(), case.context(block, apm=apm)) == [("create", "ok", "")]

    scope_field = "tenant_id" if case is _M365 else "domain"
    case.rules_of(apm).create.assert_awaited_once_with(
        **{scope_field: case.scope}, namespace=_NAMESPACE, plan_id=_PLAN_UUID,
        **{f"{group}_group_ids": [_GROUP_UUID] if group == first_group else [] for group in case.groups},
    )


@both
async def test_existing_rule_is_overwritten(case: Case) -> None:
    apm = case.target(case.rule_set)

    results = await run_import_of(
        case.kind(), case.context({"user_rules": [_REFS]}, apm=apm, on_conflict="overwrite"),
    )

    assert results == [("overwrite", "ok", "")]
    case.rules_of(apm).update.assert_awaited_once_with(
        case.rule, plan_id=_PLAN_UUID, **{f"{group}_group_ids": [] for group in case.groups},
    )


@both
async def test_existing_rule_is_skipped(case: Case) -> None:
    apm = case.target(case.rule_set)

    assert await run_import_of(case.kind(), case.context({"user_rules": [_REFS]}, apm=apm)) == [
        ("skip", "skipped", "")
    ]
    case.rules_of(apm).update.assert_not_awaited()


@both
@pytest.mark.parametrize(
    ("rule", "options", "message"),
    [
        ({"backup_server_ref": ""}, {}, "backup_server_ref is required"),
        ({"plan_ref": ""}, {}, "plan_ref is required"),
        ({"plan_ref": "plan-99"}, {}, "plan_ref 'plan-99' not found in protection_plans section"),
        ({"backup_server_ref": "server-99"}, {}, "backup_server_ref 'server-99' not found ({scope})"),
        ({}, {"plans": []}, "plan 'Cloud Backup' ({scope}) not found on this server"),
    ],
    ids=["no-server-ref", "no-plan-ref", "unknown-plan-ref", "unknown-server-ref", "plan-not-on-target"],
)
async def test_unresolved_rule_is_an_error(
    case: Case, rule: dict[str, Any], options: dict[str, Any], message: str
) -> None:
    message = message.format(scope=f"{case.scope_word} {case.scope!r}")
    kind = case.kind()
    ctx = case.context({"user_rules": [{**_REFS, **rule}]}, apm=case.target(), **options)

    assert await run_import_of(kind, ctx) == [("error", "failed", message)]
    server_ref = rule.get("backup_server_ref", "server-1")
    assert kind.errors() == [f"  [{case.rule_type}] {case.scope!r} ({server_ref}): {message}"]


# ── Collaboration services ────────────────────────────────────────────────────


@both
@pytest.mark.parametrize(
    ("is_set", "on_conflict", "action"),
    [(True, "skip", "skip"), (True, "overwrite", "overwrite"), (False, "skip", "overwrite")],
    ids=["set-skip", "set-overwrite", "nothing-set"],
)
async def test_services_are_applied_unless_the_target_has_some(
    case: Case, is_set: bool, on_conflict: str, action: str
) -> None:
    """on_conflict=skip only protects settings that are there."""
    apm = case.target(case.service_set if is_set else case.nothing_set)
    kind = case.kind()
    ctx = case.context({"collab_services": {case.service: _REFS}}, apm=apm, on_conflict=on_conflict)

    assert await plan_import(kind, ctx) == [action]
    await kind.apply(ctx)

    write = case.rules_of(apm).update_collab_settings
    if action == "skip":
        write.assert_not_awaited()
        return
    scope_field = "tenant_id" if case is _M365 else "domain"
    services = dict.fromkeys(("group_exchange", "mysite", "teams")) if case is _M365 else {}
    write.assert_awaited_once_with(
        **{scope_field: case.scope}, **services, **{case.service: case.service_setting},
    )


@both
async def test_unresolved_service_is_an_error(case: Case) -> None:
    apm = case.target()
    message = f"backup_server_ref 'server-99' not found ({case.scope_word} {case.scope!r} {case.service})"
    kind = case.kind()
    ctx = case.context(
        {"collab_services": {case.service: {**_REFS, "backup_server_ref": "server-99"}}}, apm=apm,
    )

    assert await run_import_of(kind, ctx) == [("error", "failed", message)]
    assert kind.errors() == [f"  [{case.prefix}_collab] {case.scope!r}: {message}"]
    case.rules_of(apm).update_collab_settings.assert_not_awaited()


async def test_m365_services_fail_together() -> None:
    """One call sets all services, so none is applied if one does not resolve."""
    services = {
        "group_exchange": {**_REFS, "backup_server_ref": "server-99"},
        "mysite": {**_REFS, "plan_ref": "plan-99"},
        "sharepoint": _REFS,
    }
    kind = M365AutoBackupRules()

    assert await plan_import(kind, _M365.context({"collab_services": services}, apm=_M365.target())) == ["error"]
    assert kind.errors() == [
        f"  [m365_collab] {_TENANT!r}: "
        f"backup_server_ref 'server-99' not found (tenant {_TENANT!r} group_exchange); "
        "plan_ref 'plan-99' not found in protection_plans section "
        "(succeeded but not applied: sharepoint)"
    ]


async def test_m365_empty_services_leave_the_tenant_alone() -> None:
    kind = M365AutoBackupRules()

    assert await plan_import(kind, _M365.context({"collab_services": {}}, apm=_M365.target())) == []
    assert not kind.has_entries


@pytest.mark.parametrize("services", [{}, None, {"shared_drive": None}], ids=["empty", "null", "null-service"])
async def test_gws_empty_services_disable_the_shared_drive(services: Any) -> None:
    apm = _GWS.target(_GWS.service_set)
    ctx = _GWS.context({"collab_services": services}, apm=apm, on_conflict="overwrite")

    assert await run_import_of(GWSAutoBackupRules(), ctx) == [("overwrite", "ok", "")]
    apm.gws.auto_backup_rules.update_collab_settings.assert_awaited_once_with(domain=_DOMAIN, shared_drive=None)


# ── Protected account types (Google Workspace) ────────────────────────────────


@pytest.mark.parametrize(
    ("given", "on_conflict", "action", "written"),
    [
        ({"include_unlicensed_accounts": False, "include_archived_accounts": True}, "skip", "skip", None),
        ({"include_unlicensed_accounts": False}, "skip", "skip", None),
        ({"include_unlicensed_accounts": False}, "overwrite", "overwrite", (False, True)),
        ({"include_unlicensed_accounts": True}, "skip", "overwrite", (True, True)),
        ({"include_archived_accounts": False}, "skip", "overwrite", (False, False)),
    ],
    ids=["same", "same-one-given", "same-overwrite", "other-unlicensed", "other-archived"],
)
async def test_account_types_are_applied_if_they_differ(
    given: dict[str, bool], on_conflict: str, action: str, written: tuple[bool, bool] | None
) -> None:
    """A field that is not given keeps the value of the domain."""
    apm = _GWS.target(_gws_current(unlicensed=False, archived=True))
    ctx = _GWS.context({"protected_account_types": given}, apm=apm, on_conflict=on_conflict)
    kind = GWSAutoBackupRules()

    assert await plan_import(kind, ctx) == [action]
    await kind.apply(ctx)

    write = apm.gws.auto_backup_rules.update_protected_account_types
    if written is None:
        write.assert_not_awaited()
    else:
        write.assert_awaited_once_with(
            domain=_DOMAIN, include_unlicensed_accounts=written[0], include_archived_accounts=written[1],
        )
    apm.gws.auto_backup_rules.update_collab_settings.assert_not_awaited()


@pytest.mark.parametrize("given", ["yes", {"include_guests": True}], ids=["not-a-mapping", "unknown-field"])
async def test_account_types_without_a_known_field_change_nothing(given: Any) -> None:
    ctx = _GWS.context({"protected_account_types": given}, apm=_GWS.target())

    assert await run_import_of(GWSAutoBackupRules(), ctx) == []


async def test_gws_settings_are_independent() -> None:
    """Neither an error nor a skip of one setting keeps the other from being applied."""
    account_types = {"include_unlicensed_accounts": True}
    apm = _GWS.target(_GWS.service_set)

    unresolved = _GWS.context(
        {"collab_services": {"shared_drive": {"plan_ref": "plan-2"}}, "protected_account_types": account_types},
        apm=apm,
    )
    assert await run_import_of(GWSAutoBackupRules(), unresolved) == [
        ("error", "failed", "backup_server_ref is required"), ("overwrite", "ok", ""),
    ]
    kept = _GWS.context(
        {"collab_services": {"shared_drive": _REFS}, "protected_account_types": account_types}, apm=apm,
    )
    assert await run_import_of(GWSAutoBackupRules(), kept) == [("skip", "skipped", ""), ("overwrite", "ok", "")]


# ── Failures and interruption ─────────────────────────────────────────────────


def _everything(case: Case) -> dict[str, Any]:
    block: dict[str, Any] = {"user_rules": [_REFS], "collab_services": {case.service: _REFS}}
    if case is _GWS:
        block["protected_account_types"] = {"include_unlicensed_accounts": True}
    return block


@both
async def test_unreadable_scope_fails_all_its_entries(case: Case, capsys: pytest.CaptureFixture[str]) -> None:
    apm = case.target()
    case.rules_of(apm).list = AsyncMock(side_effect=APMError("scope offline"))
    kind = case.kind()
    ctx = case.context(_everything(case), apm=apm, on_conflict="overwrite")

    actions = await plan_import(kind, ctx)
    assert set(actions) == {"unknown"}
    assert (
        f"could not fetch existing rules for {case.scope_word} {case.scope!r}: scope offline"
        in capsys.readouterr().err
    )
    await kind.apply(ctx)
    assert [(r.action, r.result, r.message) for r in kind.results] == [
        ("error", "failed", "failed to fetch current rules: scope offline")
    ] * len(actions)


@both
async def test_unresolved_entry_of_an_unreadable_scope_is_an_error(case: Case) -> None:
    """The reason that the document gives is the more useful one."""
    apm = case.target()
    case.rules_of(apm).list = AsyncMock(side_effect=APMError("scope offline"))
    broken = {"plan_ref": "plan-2"}
    ctx = case.context({"user_rules": [broken], "collab_services": {case.service: broken}}, apm=apm)

    assert await plan_import(case.kind(), ctx) == ["error", "error"]


@both
async def test_refused_writes_fail_their_entries(case: Case) -> None:
    apm = case.target()
    rules = case.rules_of(apm)
    for method in ("create", "update_collab_settings", "update_protected_account_types"):
        getattr(rules, method).side_effect = APMError(f"{method} refused")
    ctx = case.context(_everything(case), apm=apm)

    expected = [
        ("create", "failed", "create refused"), ("overwrite", "failed", "update_collab_settings refused"),
    ]
    if case is _GWS:
        expected.append(("overwrite", "failed", "update_protected_account_types refused"))
    assert await run_import_of(case.kind(), ctx) == expected


@both
async def test_refused_update_fails_the_rule(case: Case) -> None:
    apm = case.target(case.rule_set)
    case.rules_of(apm).update.side_effect = APMError("plan locked")
    ctx = case.context({"user_rules": [_REFS]}, apm=apm, on_conflict="overwrite")

    assert await run_import_of(case.kind(), ctx) == [("overwrite", "failed", "plan locked")]


@both
async def test_interruption_skips_what_is_left(case: Case) -> None:
    apm = case.target()
    ctx = case.context(_everything(case), apm=apm)
    ctx.interrupted.set()

    kind = case.kind()

    await run_import_of(kind, ctx)

    expected = [
        (f"{case.scope}:server-1", case.rule_type, "skip", "skipped", ""),
        (case.scope, case.service_type, "skip", "skipped", ""),
    ]
    if case is _GWS:
        expected.append((case.scope, "gws_protected_account_types", "skip", "skipped", ""))
    assert [(r.name, r.type, r.action, r.result, r.message) for r in kind.results] == expected
    case.rules_of(apm).create.assert_not_awaited()
    case.rules_of(apm).update_collab_settings.assert_not_awaited()


# ── Finding the scope ─────────────────────────────────────────────────────────


@both
async def test_unknown_scope_ref_is_left_out(case: Case, capsys: pytest.CaptureFixture[str]) -> None:
    kind = case.kind()
    ctx = case.context({f"{case.scope_word}_ref": "scope-99", "user_rules": [_REFS]}, apm=case.target())

    assert await plan_import(kind, ctx) == []
    section = "saas_tenants" if case is _M365 else "gws_domains"
    assert f"{case.scope_word}_ref 'scope-99' not found in {section} section — skipping." in capsys.readouterr().err


@both
async def test_scope_may_be_given_without_a_ref(case: Case) -> None:
    kind = case.kind()
    scope_field = "tenant_id" if case is _M365 else "domain"
    block = {f"{case.scope_word}_ref": "", scope_field: case.scope, "user_rules": [_REFS]}

    assert await plan_import(kind, case.context(block, apm=case.target())) == ["create"]
    assert kind.planned_rows() == [(f"{case.scope}:server-1", case.rule_type, "create")]


@both
async def test_malformed_blocks_and_rules_are_ignored(case: Case) -> None:
    kind = case.kind()
    no_scope = {f"{case.scope_word}_ref": "", "user_rules": [_REFS]}
    ctx = case.context("not-a-mapping", no_scope, {"user_rules": ["not-a-mapping"]}, apm=case.target())

    assert await plan_import(kind, ctx) == []
    assert not kind.has_entries


# ── Exporting ─────────────────────────────────────────────────────────────────


def _export_context() -> ExportContext:
    return ExportContext(
        make_fake_apm(), MagicMock(), namespace_refs={_NAMESPACE: "server-1"}, plan_refs={_PLAN_UUID: "plan-2"},
    )


@both
def test_scope_without_anything_is_not_exported(case: Case) -> None:
    assert case.kind().serialize_scope(_export_context(), "scope-1", case.nothing_set) is None


def test_m365_scope_is_exported_with_its_enabled_services() -> None:
    current = _m365_current(_M365_RULE, sharepoint=_M365_SERVICE)

    assert M365AutoBackupRules().serialize_scope(_export_context(), "tenant-1", current) == {
        "tenant_ref": "tenant-1",
        "user_rules": [{**_REFS, "exchange_groups": [_GROUP_UUID], "onedrive_groups": [], "chat_groups": []}],
        "collab_services": {"sharepoint": _REFS},
    }


def test_gws_scope_is_exported_with_its_account_types() -> None:
    current = _gws_current(_GWS_RULE, shared_drive=_SHARED_DRIVE, unlicensed=True)

    assert GWSAutoBackupRules().serialize_scope(_export_context(), "domain-1", current) == {
        "domain_ref": "domain-1",
        "user_rules": [{
            **_REFS, "mail_groups": [_GROUP_UUID], "calendar_groups": [], "contact_groups": [], "drive_groups": [],
        }],
        "collab_services": {"shared_drive": _REFS},
        "protected_account_types": {"include_unlicensed_accounts": True, "include_archived_accounts": False},
    }


@both
def test_rule_is_exported_with_the_groups_of_each_service(case: Case) -> None:
    ids = {group: f"123e4567-e89b-12d3-a456-4266141740{i}" for i, group in enumerate(case.groups, 12)}
    rule = replace(case.rule, **{f"{group}_group_ids": (group_id,) for group, group_id in ids.items()})
    current = replace(case.nothing_set, rules=(rule,))

    block = case.kind().serialize_scope(_export_context(), "scope-1", current)

    assert block is not None
    assert block["user_rules"] == [{**_REFS, **{f"{group}_groups": [group_id] for group, group_id in ids.items()}}]


def test_gws_account_types_are_exported_even_if_neither_is_protected() -> None:
    block = GWSAutoBackupRules().serialize_scope(_export_context(), "domain-1", _GWS.rule_set)

    assert block is not None
    assert block["protected_account_types"] == {
        "include_unlicensed_accounts": False, "include_archived_accounts": False,
    }


def test_gws_account_types_alone_are_exported() -> None:
    block = GWSAutoBackupRules().serialize_scope(_export_context(), "domain-1", _gws_current(archived=True))

    assert block is not None
    assert (block["user_rules"], block["collab_services"]) == ([], {})
    assert block["protected_account_types"]["include_archived_accounts"] is True


def test_reference_to_something_not_exported_keeps_its_id() -> None:
    ctx = ExportContext(make_fake_apm(), MagicMock())

    block = M365AutoBackupRules().serialize_scope(ctx, "tenant-1", _m365_current(_M365_RULE))

    assert block is not None
    rule = block["user_rules"][0]
    assert (rule["backup_server_ref"], rule["plan_ref"]) == (_NAMESPACE, _PLAN_UUID)
