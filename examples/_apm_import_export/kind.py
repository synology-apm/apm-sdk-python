"""The interfaces that the resource kinds implement, and the state one export or import shares.

The export and the import are loops over the kinds. For each kind they call, in this order:

- export: ``fetch()``, then ``export()``, which returns the kind's sections of the document;
- import (``ImportKind``): ``read()`` the entries from the document, ``drop_duplicates()``,
  ``plan()`` an action for each entry, ``apply()`` the actions, and ``finish()``.

``ItemKind`` implements the import for a kind whose entries are applied independently.
"""
from __future__ import annotations

import asyncio
import sys
from abc import ABC, abstractmethod
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from typing import Any, ClassVar, Generic, TypeVar

from synology_apm.sdk import APMClient, APMError, BackupServer, MachineWorkload, ProtectionPlan, RemoteStorage

from .credentials import CredentialFile, Credentials, Key
from .document import Section
from .reporting import ItemResult, status_line


@dataclass
class ExportContext:
    """What the kinds of one export share: the ref_key of each resource already exported."""
    apm: APMClient
    limit: asyncio.Semaphore
    server_refs: dict[str, str] = field(default_factory=dict)     # by name
    namespace_refs: dict[str, str] = field(default_factory=dict)  # of backup servers, by namespace
    storage_refs: dict[str, str] = field(default_factory=dict)    # by name
    # By plan_id, which gives every plan a ref of its own even when names collide.
    plan_refs: dict[str, str] = field(default_factory=dict)


@dataclass
class TargetIndex:
    """What the target APM has, fetched before anything is matched against it."""
    servers: list[BackupServer]
    storages: list[RemoteStorage]
    plans: list[ProtectionPlan]
    file_servers: list[MachineWorkload]


@dataclass
class ImportContext:
    """What the kinds of one import share."""
    data: dict[str, Any]
    on_conflict: str  # "skip" | "overwrite"
    concurrency: int
    credentials: dict[CredentialFile, Credentials]

    # {scope section: {ref_key: tenant ID or domain}}
    scope_ids: dict[str, dict[str, str]] = field(default_factory=dict)
    # ref_keys of storages that this import may still create: a plan that names one of them is
    # completed once the storages have been applied.
    pending_storage_refs: set[str] = field(default_factory=set)
    # ref_keys of storages that this import creates, updates or skips.
    handled_storage_refs: set[str] = field(default_factory=set)
    interrupted: asyncio.Event = field(default_factory=asyncio.Event)

    # Set once the import is connected to the target.
    apm: APMClient = field(init=False)
    index: TargetIndex = field(init=False)
    servers_by_ref: dict[str, BackupServer] = field(init=False)
    storages_by_ref: dict[str, RemoteStorage] = field(init=False)
    storage_ref_errors: list[str] = field(init=False)  # why ref_keys are missing from storages_by_ref
    plan_names_by_ref: dict[str, str] = field(init=False)
    # {plan type: {name: plan_id}}, including the plans created by this import.
    plan_ids: dict[str, dict[str, str]] = field(init=False)

    def __post_init__(self) -> None:
        # The three kinds of plan are applied together, under one limit.
        self.plan_limit = asyncio.Semaphore(self.concurrency)

    @property
    def existing_action(self) -> str:
        """The action for an entry that the target already has."""
        return "overwrite" if self.on_conflict == "overwrite" else "skip"

    def section(self, name: str) -> list[Any]:
        return self.data.get(name) or []


class Kind(ABC):
    """One kind of resource. An instance holds the state of one export or one import."""

    async def fetch(self, ctx: ExportContext) -> None:  # noqa: B027
        """Fetch what export() needs, at the same time as the other kinds do."""

    @abstractmethod
    async def export(self, ctx: ExportContext) -> list[Section]:
        """The sections of the document, once every kind before this one has been exported."""


class WithCredentials(ABC):
    """A kind whose entries need credentials, for which the export writes a template."""

    credential_file: ClassVar[CredentialFile]

    @abstractmethod
    def credential_keys(self) -> Iterable[Key]:
        """The rows of the template, once the kind has been exported."""


class ImportKind(Kind):
    """A kind that can be imported, too."""

    option: ClassVar[str]  # its value of the import's --type
    uses_backup_servers: ClassVar[bool] = False  # entries name backup servers, which must all resolve
    needs_target: ClassVar[bool] = True  # read() uses what the target has
    # What the line that counts the errors calls the entries; kinds with the same noun share the line.
    # None lists them without such a line.
    error_noun: ClassVar[str | None] = None

    def __init__(self) -> None:
        super().__init__()
        self.results: list[ItemResult] = []

    @classmethod
    def read_references(cls, ctx: ImportContext) -> None:
        """Read the kind's own reference tables; called whether or not the kind is imported."""

    @abstractmethod
    def read(self, ctx: ImportContext) -> None:
        """Read the kind's entries. One that cannot be imported is kept, with the reason."""

    def drop_duplicates(self) -> None:
        """Keep the first of entries for the same resource, and warn about the others."""

    @property
    @abstractmethod
    def has_entries(self) -> bool: ...

    @abstractmethod
    async def plan(self, ctx: ImportContext) -> None:
        """Choose what to do with each entry, without changing anything on the target."""

    @abstractmethod
    def errors(self) -> list[str]:
        """One line for each entry that cannot be imported."""

    @abstractmethod
    def planned_rows(self) -> list[tuple[str, str, str]]:
        """(name, type, action) of each entry."""

    def planned_actions(self) -> Collection[str]:
        """The actions to count; entries for the same resource count once."""
        return [action for _, _, action in self.planned_rows()]

    @abstractmethod
    async def apply(self, ctx: ImportContext) -> None:
        """Do what was planned and record the results, at the same time as the kinds of its stage."""

    async def finish(self, ctx: ImportContext) -> None:
        """Report the results, once every kind of the stage has been applied."""
        for result in self.results:
            print(status_line(result), file=sys.stderr)


@dataclass
class Entry:
    """One entry of the document, read for import."""
    raw: dict[str, Any]
    parse_error: str | None  # why it cannot be imported


EntryT = TypeVar("EntryT", bound=Entry)


class ItemKind(ImportKind, Generic[EntryT]):
    """A kind whose entries are applied one by one, each with an action of its own."""

    def __init__(self) -> None:
        super().__init__()
        self.entries: list[EntryT] = []
        self.actions: dict[str, str] = {}  # by key()

    @abstractmethod
    def key(self, entry: EntryT) -> str:
        """What identifies the resource on the target."""

    @abstractmethod
    def name_of(self, entry: EntryT) -> str: ...

    @abstractmethod
    def type_of(self, entry: EntryT) -> str: ...

    @abstractmethod
    def shown_as(self, entry: EntryT) -> str:
        """How the status line names the entry."""

    @abstractmethod
    def error_line(self, entry: EntryT) -> str: ...

    @abstractmethod
    async def perform(self, ctx: ImportContext, entry: EntryT, action: str) -> str:
        """Create or overwrite the resource; return a warning, or an empty string."""

    @abstractmethod
    def explain(self, error: APMError) -> str:
        """The message of an entry that the target refused."""

    def build_requests(self, ctx: ImportContext) -> None:
        """Build what perform() sends; an entry for which that fails gets the action "error"."""

    def limit(self, ctx: ImportContext) -> asyncio.Semaphore:
        return asyncio.Semaphore(ctx.concurrency)

    @property
    def has_entries(self) -> bool:
        return bool(self.entries)

    def errors(self) -> list[str]:
        return [self.error_line(entry) for entry in self.entries if entry.parse_error]

    def planned_rows(self) -> list[tuple[str, str, str]]:
        return [(self.name_of(entry), self.type_of(entry), self.actions[self.key(entry)]) for entry in self.entries]

    def planned_actions(self) -> Collection[str]:
        return self.actions.values()

    async def apply(self, ctx: ImportContext) -> None:
        self.build_requests(ctx)
        limit = self.limit(ctx)
        self.results = list(await asyncio.gather(*(self._apply_one(ctx, limit, entry) for entry in self.entries)))

    async def _apply_one(self, ctx: ImportContext, limit: asyncio.Semaphore, entry: EntryT) -> ItemResult:
        async with limit:
            action = self.actions[self.key(entry)]

            def outcome(result: str, message: str = "") -> ItemResult:
                return ItemResult(
                    self.name_of(entry), self.type_of(entry), self.shown_as(entry), action, result, message,
                )

            if ctx.interrupted.is_set() or action == "skip":
                return outcome("skipped")
            if action == "error":
                return outcome("failed", entry.parse_error or "parse error")
            try:
                return outcome("ok", await self.perform(ctx, entry, action))
            except APMError as e:
                return outcome("failed", self.explain(e))
            except ValueError as e:
                # The SDK refuses a request that does not fit the resource, such as a storage of
                # another type than the entry says. One bad entry must not abort the others.
                return outcome("failed", str(e))
