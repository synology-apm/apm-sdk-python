"""What the three kinds of plan share: matching a plan by name or UUID, creating and overwriting it."""
from __future__ import annotations

import asyncio
import sys
from abc import abstractmethod
from dataclasses import dataclass, replace
from datetime import datetime, time
from typing import Any, ClassVar

from synology_apm.sdk import APMClient, APMError, PlanNameConflictError, ResourceNotFoundError

from .kind import Entry, ImportContext, ItemKind
from .matching import is_uuid


def format_time(t: time | None) -> str | None:
    return t.strftime("%H:%M") if t is not None else None


def parse_time(s: str | None) -> time | None:
    if not s:
        return None
    return datetime.strptime(str(s), "%H:%M").time()


class StorageNotFoundError(ValueError):
    """A plan refers to a remote storage that the target does not have."""

    def __init__(self, message: str, ref: str) -> None:
        super().__init__(message)
        self.ref = ref


@dataclass
class PlanEntry(Entry):
    name: str       # name_or_id
    plan_type: str  # "machine" | "m365" | "gws"; empty for the kinds that have no types
    # What create() or update() of the plan's collection takes. Without a parse_error, None means
    # that the plan waits for a storage which this import creates.
    request: Any
    resolved_name: str | None = None  # the plan's name when name_or_id is a UUID


class PlanKind(ItemKind[PlanEntry]):
    error_noun = "plan"
    section: ClassVar[str]
    uuid_noun: ClassVar[str]  # what the message about an unknown UUID calls the plan

    def __init__(self) -> None:
        super().__init__()
        self.existing_ids: dict[str, str | None] = {}  # by key()

    @abstractmethod
    def parse_request(self, ctx: ImportContext, raw: dict[str, Any]) -> Any:
        """Build the plan's request; raises KeyError or ValueError when the entry does not allow it."""

    @abstractmethod
    def collection(self, apm: APMClient, entry: PlanEntry) -> Any:
        """The SDK collection that has this plan."""

    def entry_name(self, raw: dict[str, Any]) -> str:
        return str(raw.get("name_or_id") or raw.get("name", ""))

    def entry_type(self, raw: dict[str, Any]) -> str:
        return ""

    def created(self, ctx: ImportContext, entry: PlanEntry, plan: Any) -> None:
        """Called with each plan that has been created."""

    async def find_existing(self, ctx: ImportContext, entry: PlanEntry) -> str | None:
        """The plan_id of the target's plan with this name or UUID, whose name is noted for a UUID."""
        collection = self.collection(ctx.apm, entry)
        try:
            if is_uuid(entry.name):
                plan = await collection.get(entry.name)
                entry.resolved_name = plan.name
            else:
                plan = await collection.get_by_name(entry.name)
        except ResourceNotFoundError:
            return None
        plan_id: str = plan.plan_id
        return plan_id

    def key(self, entry: PlanEntry) -> str:
        return entry.name

    def name_of(self, entry: PlanEntry) -> str:
        return entry.name

    def type_of(self, entry: PlanEntry) -> str:
        return entry.plan_type or str(self.option)

    def shown_as(self, entry: PlanEntry) -> str:
        return repr(entry.name)

    def error_line(self, entry: PlanEntry) -> str:
        return f"  [{self.option}] {entry.name!r}: {entry.parse_error}"

    def read(self, ctx: ImportContext) -> None:
        for raw in ctx.section(self.section):
            entry = PlanEntry(raw, None, self.entry_name(raw), self.entry_type(raw), request=None)
            try:
                entry.request = self.parse_request(ctx, raw)
            except StorageNotFoundError as e:
                # A plan that needs a storage which is still to be created is completed later.
                if e.ref not in ctx.pending_storage_refs:
                    entry.parse_error = str(e)
            except (KeyError, ValueError) as e:
                entry.parse_error = str(e)
            self.entries.append(entry)

    async def plan(self, ctx: ImportContext) -> None:
        await asyncio.gather(*(self._match(ctx, entry) for entry in self.entries))
        for entry in self.entries:
            key = self.key(entry)
            if entry.parse_error is not None:
                self.actions[key] = "error"
            elif self.existing_ids.get(key) is not None:
                self.actions[key] = ctx.existing_action
            else:
                self.actions[key] = "create"

    async def _match(self, ctx: ImportContext, entry: PlanEntry) -> None:
        try:
            existing_id = await self.find_existing(ctx, entry)
        except APMError as e:
            entry.parse_error = entry.parse_error or f"conflict check failed: {e}"
            print(f"  Warning: could not check {entry.name!r}: {e}", file=sys.stderr)
            return
        self.existing_ids[self.key(entry)] = existing_id
        if existing_id is None and is_uuid(entry.name) and entry.parse_error is None:
            entry.parse_error = f"{self.uuid_noun} UUID {entry.name!r} not found on this server"

    def limit(self, ctx: ImportContext) -> asyncio.Semaphore:
        return ctx.plan_limit

    def build_requests(self, ctx: ImportContext) -> None:
        """Complete the plans that waited for a storage."""
        for entry in self.entries:
            if entry.parse_error is None and entry.request is None:
                try:
                    entry.request = self.parse_request(ctx, entry.raw)
                except (KeyError, ValueError) as e:
                    entry.parse_error = str(e)
            if entry.parse_error is not None and self.actions[self.key(entry)] != "skip":
                self.actions[self.key(entry)] = "error"

    async def perform(self, ctx: ImportContext, entry: PlanEntry, action: str) -> str:
        request = entry.request
        if entry.resolved_name is not None:
            # Overwriting with the UUID as the name would rename the plan.
            request = replace(request, name=entry.resolved_name)
        collection = self.collection(ctx.apm, entry)
        if action == "create":
            self.created(ctx, entry, await collection.create(request))
        else:
            await collection.update(self.existing_ids[self.key(entry)], request)
        return ""

    def explain(self, error: APMError) -> str:
        return f"name conflict: {error}" if isinstance(error, PlanNameConflictError) else str(error)
