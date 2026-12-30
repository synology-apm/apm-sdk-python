"""Auto-backup rules and the settings beside them, for Microsoft 365 and Google Workspace alike.

A ``Suite`` describes what differs between the two. Both have scopes (tenants or domains), which the
document lists in a reference table, and for each scope:

- user rules, each of which has one backup server, one plan, and groups whose members are protected;
- settings of the whole scope, each of which is applied or skipped on its own.
"""
from __future__ import annotations

import asyncio
import sys
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, ClassVar

from synology_apm.sdk import APMClient, APMError

from .document import Section, write_commented_entries, write_ref_table
from .kind import ExportContext, ImportContext, ImportKind
from .matching import build_id_ref_map, dedupe_by_key
from .reporting import ItemResult

# (namespace, plan_id) → {"backup_server_ref": ..., "plan_ref": ...}
MakeReference = Callable[[str, str], dict[str, str]]
# (what has the two refs, its name in messages) → (namespace, plan_id); raises ValueError
Resolve = Callable[[Mapping[str, Any], str], tuple[str, str]]


class Setting(ABC):
    """A setting of a whole scope. *current* is what the collection's list() returns for the scope."""

    type: str       # in tables and messages
    block_key: str  # where a scope's block of the document has it

    @abstractmethod
    def is_configured(self, current: Any) -> bool: ...

    @abstractmethod
    def serialize(self, current: Any, make_reference: MakeReference) -> dict[str, Any]: ...

    @abstractmethod
    def is_specified(self, block: dict[str, Any]) -> bool:
        """Whether the block has anything about this setting; otherwise it is left as it is."""

    @abstractmethod
    def read(self, block: dict[str, Any], resolve: Resolve) -> Any:
        """The value to set, or None if there is nothing to set.

        Raises ValueError when it refers to something that the target does not have.
        """

    @abstractmethod
    def is_kept(self, current: Any, value: Any) -> bool:
        """Whether on_conflict=skip leaves the scope's current setting as it is."""

    @abstractmethod
    async def write(self, collection: Any, scope: dict[str, str], current: Any, value: Any) -> None: ...


@dataclass(frozen=True)
class CollabServices(Setting):
    """The backup server and plan of each collaboration service; a service without them is disabled."""

    type: str
    services: Mapping[str, str]  # name of each service → the attribute of *current* that has its setting
    make_setting: Callable[..., Any]
    # The services of a block, or None if it does not specify them.
    services_of: Callable[[dict[str, Any]], Mapping[str, Any] | None]
    block_key: str = "collab_services"

    def _enabled(self, current: Any) -> dict[str, Any]:
        settings = {service: getattr(current, attribute) for service, attribute in self.services.items()}
        return {service: s for service, s in settings.items() if s is not None and s.enabled}

    def is_configured(self, current: Any) -> bool:
        return bool(self._enabled(current))

    def serialize(self, current: Any, make_reference: MakeReference) -> dict[str, Any]:
        return {service: make_reference(s.namespace, s.plan_id) for service, s in self._enabled(current).items()}

    def is_specified(self, block: dict[str, Any]) -> bool:
        return self.services_of(block) is not None

    def read(self, block: dict[str, Any], resolve: Resolve) -> Any:
        specified = self.services_of(block) or {}
        value: dict[str, Any] = {}
        errors: list[str] = []
        for service in self.services:
            value[service] = None
            if (raw := specified.get(service)) is None:
                continue
            try:
                namespace, plan_id = resolve(raw, service)
            except ValueError as e:
                errors.append(str(e))
            else:
                value[service] = self.make_setting(plan_id=plan_id, namespace=namespace)
        if errors:
            message = "; ".join(errors)
            if resolved := [service for service, setting in value.items() if setting is not None]:
                message += f" (succeeded but not applied: {', '.join(resolved)})"
            raise ValueError(message)
        return value

    def is_kept(self, current: Any, value: Any) -> bool:
        return self.is_configured(current)

    async def write(self, collection: Any, scope: dict[str, str], current: Any, value: Any) -> None:
        await collection.update_collab_settings(**scope, **value)


@dataclass(frozen=True)
class Suite:
    """What differs between Microsoft 365 and Google Workspace."""
    name: str                # in progress messages
    prefix: str              # of the types of its entries; also the type of its protection plans
    scope: str               # what a scope is called; also the prefix of its ref_keys
    scope_field: str         # identifies a scope, in the document and in the SDK
    scope_section: str
    scope_description: Sequence[str]
    scopes_counted_as: str
    rule_section: str
    rule_description: Sequence[str]
    groups: Sequence[str]    # services with groups: "x" is x_groups in the document, x_group_ids in the SDK
    settings: Sequence[Setting]
    list_scopes: Callable[[APMClient], Awaitable[Sequence[Any]]]
    scope_comment: Callable[[Any], str]
    collection: Callable[[APMClient], Any]

    @property
    def ref_field(self) -> str:
        return f"{self.scope}_ref"


@dataclass
class Item:
    """A user rule or a setting to import."""
    scope: str
    type: str
    name: str
    parse_error: str | None


@dataclass
class RuleItem(Item):
    server_ref: str
    plan_ref: str
    namespace: str
    plan_id: str
    groups: dict[str, list[str]]  # as create() and update() take them

    @property
    def key(self) -> tuple[str, str, str]:
        # The refs of the document, because rules that do not resolve have no namespace or plan_id.
        return (self.scope, self.server_ref, self.plan_ref)

    def existing(self, current: Any) -> Any:
        """The rule of the target with the same backup server and plan, or None."""
        return next(
            (r for r in current.rules if (r.namespace, r.plan_id) == (self.namespace, self.plan_id)), None,
        )


@dataclass
class SettingItem(Item):
    setting: Setting
    value: Any


@dataclass
class SettingsBlock:
    """The settings of one block of the document."""
    scope: str
    items: list[SettingItem] = field(default_factory=list)


class AutoBackupRules(ImportKind):
    uses_backup_servers = True
    suite: ClassVar[Suite]

    def __init__(self) -> None:
        super().__init__()
        self._rules: list[RuleItem] = []
        self._blocks: list[SettingsBlock] = []
        self._rows: list[tuple[str, str, str]] = []

    # Export

    async def export(self, ctx: ExportContext) -> list[Section]:
        suite = self.suite
        print(f"Fetching {suite.name} auto-backup rules...", file=sys.stderr)
        scopes = await suite.list_scopes(ctx.apm)
        currents = await asyncio.gather(*(self._fetch_scope(ctx, scope) for scope in scopes))

        refs = [f"{suite.scope}-{i}" for i in range(1, len(scopes) + 1)]
        scope_entries = [
            {
                "ref_key": ref,
                suite.scope_field: getattr(scope, suite.scope_field),
                "_comment": suite.scope_comment(scope),
            }
            for ref, scope in zip(refs, scopes, strict=True)
        ]
        blocks = [
            block for ref, current in zip(refs, currents, strict=True)
            if current is not None and (block := self.serialize_scope(ctx, ref, current)) is not None
        ]
        print(f"  {len(scopes)} {suite.scopes_counted_as}, {len(blocks)} with auto-backup rules.", file=sys.stderr)
        return [
            Section(
                name=suite.scope_section,
                description=suite.scope_description,
                entries=scope_entries,
                counted_as=suite.scopes_counted_as,
                write=write_ref_table,
            ),
            Section(
                name=suite.rule_section,
                description=suite.rule_description,
                entries=blocks,
                counted_as=f"{suite.name} auto-backup {suite.scope}(s)",
                write=write_commented_entries,
            ),
        ]

    async def _fetch_scope(self, ctx: ExportContext, scope: Any) -> Any:
        try:
            async with ctx.limit:
                return await self._list(ctx.apm, getattr(scope, self.suite.scope_field))
        except APMError as e:
            print(f"  Warning: failed to fetch auto-backup rules for {scope.name!r}: {e}", file=sys.stderr)
            return None

    def _list(self, apm: APMClient, scope: str) -> Any:
        return self.suite.collection(apm).list(**{self.suite.scope_field: scope})

    def serialize_scope(self, ctx: ExportContext, ref: str, current: Any) -> dict[str, Any] | None:
        """One scope's block of the document, or None if nothing is configured there."""
        suite = self.suite
        if not current.rules and not any(setting.is_configured(current) for setting in suite.settings):
            return None

        def make_reference(namespace: str, plan_id: str) -> dict[str, str]:
            return {
                "backup_server_ref": ctx.namespace_refs.get(namespace, namespace),
                "plan_ref": ctx.plan_refs.get(plan_id, plan_id),
            }

        return {
            suite.ref_field: ref,
            "user_rules": [
                {
                    **make_reference(rule.namespace, rule.plan_id),
                    **{f"{group}_groups": list(getattr(rule, f"{group}_group_ids")) for group in suite.groups},
                }
                for rule in current.rules
            ],
            **{setting.block_key: setting.serialize(current, make_reference) for setting in suite.settings},
        }

    # Import

    @classmethod
    def read_references(cls, ctx: ImportContext) -> None:
        section = cls.suite.scope_section
        ctx.scope_ids[section], errors = build_id_ref_map(section, cls.suite.scope_field, ctx.section(section))
        for error in errors:
            print(f"  Warning: {section}: {error}", file=sys.stderr)

    @property
    def _items(self) -> list[Item]:
        return [*self._rules, *(item for block in self._blocks for item in block.items)]

    @property
    def _scopes(self) -> list[str]:
        return list(dict.fromkeys([rule.scope for rule in self._rules] + [block.scope for block in self._blocks]))

    @property
    def has_entries(self) -> bool:
        return bool(self._rules or self._blocks)

    def read(self, ctx: ImportContext) -> None:
        self._rules, self._blocks = [], []
        for block in ctx.section(self.suite.rule_section):
            if isinstance(block, dict) and (scope := self._scope_of(ctx, block)):
                self._read_block(ctx, scope, block)

    def _scope_of(self, ctx: ImportContext, block: dict[str, Any]) -> str:
        suite = self.suite
        ref = str(block.get(suite.ref_field, ""))
        if not ref:
            return str(block.get(suite.scope_field, ""))
        scope = ctx.scope_ids[suite.scope_section].get(ref, "")
        if not scope:
            print(
                f"  Warning: {suite.ref_field} {ref!r} not found in {suite.scope_section} section — skipping.",
                file=sys.stderr,
            )
        return scope

    def _read_block(self, ctx: ImportContext, scope: str, block: dict[str, Any]) -> None:
        suite = self.suite
        label = f"{suite.scope} {scope!r}"
        for raw in block.get("user_rules") or []:
            if not isinstance(raw, dict):
                continue
            namespace = plan_id = ""
            parse_error: str | None = None
            try:
                namespace, plan_id = self._resolve(ctx, raw, label)
            except ValueError as e:
                parse_error = str(e)
            server_ref = raw.get("backup_server_ref") or ""
            self._rules.append(RuleItem(
                scope=scope,
                type=f"{suite.prefix}_user_rule",
                name=f"{scope}:{server_ref}",
                parse_error=parse_error,
                server_ref=server_ref,
                plan_ref=raw.get("plan_ref") or "",
                namespace=namespace,
                plan_id=plan_id,
                groups={f"{group}_group_ids": list(raw.get(f"{group}_groups") or []) for group in suite.groups},
            ))

        specified = [setting for setting in suite.settings if setting.is_specified(block)]
        if not specified:
            return
        settings = SettingsBlock(scope)
        for setting in specified:
            value = None
            parse_error = None
            try:
                value = setting.read(block, lambda raw, name: self._resolve(ctx, raw, f"{label} {name}"))
            except ValueError as e:
                parse_error = str(e)
            if value is not None or parse_error is not None:
                settings.items.append(SettingItem(scope, setting.type, scope, parse_error, setting, value))
        self._blocks.append(settings)

    def _resolve(self, ctx: ImportContext, raw: Mapping[str, Any], label: str) -> tuple[str, str]:
        """The namespace and plan_id that a backup_server_ref and a plan_ref stand for."""
        server_ref = raw.get("backup_server_ref") or ""
        plan_ref = raw.get("plan_ref") or ""
        if not server_ref:
            raise ValueError("backup_server_ref is required")
        if not plan_ref:
            raise ValueError("plan_ref is required")
        server = ctx.servers_by_ref.get(server_ref)
        if server is None:
            raise ValueError(f"backup_server_ref {server_ref!r} not found ({label})")
        plan_name = ctx.plan_names_by_ref.get(plan_ref, "")
        if not plan_name:
            raise ValueError(f"plan_ref {plan_ref!r} not found in protection_plans section")
        plan_id = ctx.plan_ids[self.suite.prefix].get(plan_name)
        if plan_id is None:
            raise ValueError(f"plan {plan_name!r} ({label}) not found on this server")
        return server.namespace, plan_id

    def drop_duplicates(self) -> None:
        suite = self.suite
        self._rules = dedupe_by_key(
            self._rules,
            lambda rule: rule.key,
            lambda rule: (
                f"\nWARNING: duplicate {rule.type} entry for {suite.scope} {rule.scope!r} "
                f"(backup_server_ref={rule.server_ref!r}, plan_ref={rule.plan_ref!r}) — extra copy skipped."
            ),
        )
        self._blocks = dedupe_by_key(
            self._blocks,
            lambda block: block.scope,
            lambda block: (
                f"\nWARNING: duplicate {suite.prefix} collab_services entry for {suite.scope} {block.scope!r}"
                " — extra copy skipped."
            ),
        )

    def errors(self) -> list[str]:
        prefix = self.suite.prefix
        return [
            f"  [{rule.type}] {rule.scope!r} ({rule.server_ref}): {rule.parse_error}"
            for rule in self._rules if rule.parse_error
        ] + [
            f"  [{prefix}_collab] {item.scope!r}: {item.parse_error}"
            for block in self._blocks for item in block.items if item.parse_error
        ]

    async def plan(self, ctx: ImportContext) -> None:
        if not self.has_entries:
            return
        print(f"Checking existing {self.suite.name} auto-backup rules...", file=sys.stderr)
        limit = asyncio.Semaphore(ctx.concurrency)

        async def fetch_current(scope: str) -> Any:
            try:
                async with limit:
                    return await self._list(ctx.apm, scope)
            except APMError as e:
                print(
                    f"  Warning: could not fetch existing rules for {self.suite.scope} {scope!r}: {e}",
                    file=sys.stderr,
                )
                return None

        scopes = self._scopes
        currents = dict(zip(scopes, await asyncio.gather(*map(fetch_current, scopes)), strict=True))
        self._rows = [
            (item.name, item.type, self._action(ctx, item, currents[item.scope])) for item in self._items
        ]

    def _action(self, ctx: ImportContext, item: Item, current: Any) -> str:
        """The action for an item, or "unknown" if what the scope has now could not be fetched."""
        if item.parse_error:
            return "error"
        if current is None:
            return "unknown"
        if isinstance(item, SettingItem):
            # Skipping protects what the scope has set; where it has nothing, the setting is applied.
            return ctx.existing_action if item.setting.is_kept(current, item.value) else "overwrite"
        assert isinstance(item, RuleItem)
        return "create" if item.existing(current) is None else ctx.existing_action

    def planned_rows(self) -> list[tuple[str, str, str]]:
        return self._rows

    async def apply(self, ctx: ImportContext) -> None:
        if not self.has_entries:
            return
        # Read the entries again, because the plans they name may exist only now.
        self.read(ctx)
        self._rules = dedupe_by_key(self._rules, lambda rule: rule.key)
        self._blocks = dedupe_by_key(self._blocks, lambda block: block.scope)
        limit = asyncio.Semaphore(ctx.concurrency)
        per_scope = await asyncio.gather(*(self._apply_scope(ctx, limit, scope) for scope in self._scopes))
        self.results = [result for results in per_scope for result in results]

    async def _apply_scope(self, ctx: ImportContext, limit: asyncio.Semaphore, scope: str) -> list[ItemResult]:
        """Apply the items of one scope one after the other, against what it has now."""
        items = [item for item in self._items if item.scope == scope]
        try:
            async with limit:
                current = await self._list(ctx.apm, scope)
        except APMError as e:
            return [self._outcome(item, "error", "failed", f"failed to fetch current rules: {e}") for item in items]
        return [await self._apply_one(ctx, limit, item, current) for item in items]

    async def _apply_one(
        self, ctx: ImportContext, limit: asyncio.Semaphore, item: Item, current: Any,
    ) -> ItemResult:
        action = "skip" if ctx.interrupted.is_set() else self._action(ctx, item, current)
        if action == "skip":
            return self._outcome(item, action, "skipped")
        if action == "error":
            return self._outcome(item, action, "failed", item.parse_error or "")
        try:
            async with limit:
                await self._write(ctx.apm, item, current)
        except APMError as e:
            return self._outcome(item, action, "failed", str(e))
        return self._outcome(item, action, "ok")

    async def _write(self, apm: APMClient, item: Item, current: Any) -> None:
        collection = self.suite.collection(apm)
        scope = {self.suite.scope_field: item.scope}
        if isinstance(item, SettingItem):
            await item.setting.write(collection, scope, current, item.value)
            return
        assert isinstance(item, RuleItem)
        existing = item.existing(current)
        if existing is None:
            await collection.create(**scope, namespace=item.namespace, plan_id=item.plan_id, **item.groups)
        else:
            await collection.update(existing, plan_id=item.plan_id, **item.groups)

    def _outcome(self, item: Item, action: str, result: str, message: str = "") -> ItemResult:
        shown_as = f"{self.suite.name} {item.type} {item.name!r}"
        return ItemResult(item.name, item.type, shown_as, action, result, message)
