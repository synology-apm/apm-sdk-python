"""One run of the import: a loop over the resource kinds, in the order they depend on each other."""
from __future__ import annotations

import asyncio
import itertools
import sys
from collections import Counter
from collections.abc import Collection, Sequence

import yaml
from _common import (
    collect_backup_servers,
    make_client,
    paginate,
    prompt_yes_no,
    register_interrupt,
    unregister_interrupt,
)

from synology_apm.sdk import MachineWorkloadType

from .credentials import FILE_SERVER_CREDENTIALS, STORAGE_CREDENTIALS, find_credentials
from .document import load_document
from .kind import ImportContext, ImportKind, TargetIndex
from .matching import build_ref_map
from .protection_plans import plan_names_by_ref
from .registry import IMPORT_KINDS, IMPORT_TYPES, STAGES, in_display_order
from .reporting import print_table, result_cell


async def run_import(
    input_path: str,
    on_conflict: str,
    dry_run: bool,
    yes: bool,
    concurrency: int = 5,
    fs_credentials_path: str | None = None,
    storage_credentials_path: str | None = None,
    import_types: Collection[str] = IMPORT_TYPES,
    profile: str | None = None,
) -> int | None:
    try:
        data = load_document(input_path)
    except (OSError, ValueError, yaml.YAMLError) as e:
        print(f"Error loading {input_path}: {e}", file=sys.stderr)
        return 1
    credentials = find_credentials(input_path, {
        FILE_SERVER_CREDENTIALS: fs_credentials_path,
        STORAGE_CREDENTIALS: storage_credentials_path,
    })
    if credentials is None:
        return 1

    ctx = ImportContext(data, on_conflict, concurrency, credentials)
    for kind_class in IMPORT_KINDS:
        kind_class.read_references(ctx)
    stages = [
        [kind() for kind in stage if issubclass(kind, ImportKind) and kind.option in import_types]
        for stage in STAGES
    ]
    kinds = [kind for stage in stages for kind in stage]
    for kind in kinds:
        if not kind.needs_target:
            kind.read(ctx)

    async with make_client(profile=profile) as apm:
        ctx.apm = apm
        if not await _connect(ctx, kinds):
            return 1
        for kind in kinds:
            if kind.needs_target:
                kind.read(ctx)
        for kind in kinds:
            kind.drop_duplicates()
        exit_code = await _plan(ctx, stages, dry_run)
        if exit_code is not None:
            return exit_code

        server = apm.my_server
        print(f"\nTarget: {server.name} ({server.hostname}) — {server.system_version}", file=sys.stderr)
        if not yes and not await prompt_yes_no("Proceed? [y/N] "):
            print("Aborted.", file=sys.stderr)
            return 0
        await _apply(ctx, stages)
    return _report_results(stages)


async def _connect(ctx: ImportContext, kinds: Sequence[ImportKind]) -> bool:
    """Fetch what the target has and resolve the document's references to it.

    Returns False if a backup server that the kinds may need does not resolve.
    """
    apm = ctx.apm
    print("Fetching index...", file=sys.stderr)
    servers, (storages, _), (machine, _), (m365, _), (gws, _), (file_servers, _) = await asyncio.gather(
        collect_backup_servers(apm),
        apm.remote_storages.list(),
        paginate(lambda limit, offset: apm.machine.plans.list(limit=limit, offset=offset)),
        paginate(lambda limit, offset: apm.m365.plans.list(limit=limit, offset=offset)),
        paginate(lambda limit, offset: apm.gws.plans.list(limit=limit, offset=offset)),
        paginate(lambda limit, offset: apm.machine.workloads.list(
            workload_types=[MachineWorkloadType.FS], limit=limit, offset=offset
        )),
    )
    ctx.index = TargetIndex(servers, storages, machine + m365 + gws, file_servers)
    ctx.plan_ids = {
        plan_type: {plan.name: plan.plan_id for plan in plans}
        for plan_type, plans in (("machine", machine), ("m365", m365), ("gws", gws))
    }
    ctx.servers_by_ref, server_errors = build_ref_map(
        "backup server", ctx.section("backup_servers"), servers,
        id_of=lambda server: server.backup_server_id, name_of=lambda server: server.name,
    )
    ctx.storages_by_ref, ctx.storage_ref_errors = build_ref_map(
        "remote storage", ctx.section("remote_storages"), storages,
        id_of=lambda storage: storage.storage_id, name_of=lambda storage: storage.name,
    )
    if server_errors and any(kind.uses_backup_servers for kind in kinds):
        _print_errors(f"{len(server_errors)} reference resolution error(s):", server_errors)
        print("Aborting import due to unresolved references.", file=sys.stderr)
        return False
    ctx.plan_names_by_ref = plan_names_by_ref(ctx.section("protection_plans"), ctx.index.plans)
    return True


def _print_errors(heading: str, errors: Sequence[str]) -> None:
    print(f"\n{heading}", file=sys.stderr)
    for error in errors:
        print(f"  {error}", file=sys.stderr)


async def _plan(ctx: ImportContext, stages: Sequence[Sequence[ImportKind]], dry_run: bool) -> int | None:
    """Choose and show an action for every entry.

    Returns the exit code if the run ends here, or None if there is something to apply.
    """
    storages, plans, *rules = stages
    for kind in storages:
        await kind.plan(ctx)
    # Storages that this import takes care of need not be there yet.
    unresolved = [
        error for error in ctx.storage_ref_errors
        if not any(f"ref_key={ref!r}" in error for ref in ctx.handled_storage_refs)
    ]
    if unresolved:
        _print_errors(f"{len(unresolved)} unresolved remote storage reference(s):", unresolved)
        if storages:
            print("Aborting import due to unresolved references.", file=sys.stderr)
            return 1
    kinds = in_display_order(stages)
    if not any(kind.has_entries for kind in kinds):
        print("No matching entries found in YAML file for the selected type(s).", file=sys.stderr)
        return 0

    print("Checking for existing plans...", file=sys.stderr)
    await asyncio.gather(*(kind.plan(ctx) for kind in plans))
    _report_entry_errors(kinds)
    for stage in rules:
        for kind in stage:
            await kind.plan(ctx)

    print(file=sys.stderr)
    print_table([row for kind in kinds for row in kind.planned_rows()], ("Name", "Type", "Action"))
    counts = Counter(action for kind in kinds for action in kind.planned_actions())
    # What is there now could not be fetched for "unknown", so applying it is likely to fail too.
    n_error = counts["error"] + counts["unknown"]
    print(
        f"\n{counts['create']} to create, {counts['overwrite']} to overwrite, "
        f"{counts['skip']} to skip, {n_error} {'error' if n_error == 1 else 'errors'}.",
        file=sys.stderr,
    )
    if dry_run:
        return 0
    if not counts["create"] + counts["overwrite"]:
        print("Nothing to do.", file=sys.stderr)
        return 1 if n_error else 0
    return None


def _report_entry_errors(kinds: Sequence[ImportKind]) -> None:
    """List the entries that cannot be imported, with a blank line before each group."""
    for _, group in itertools.groupby(kinds, lambda kind: kind.error_noun or kind.option):
        members = list(group)
        errors = [error for kind in members for error in kind.errors()]
        if not errors:
            continue
        print(file=sys.stderr)
        if (noun := members[0].error_noun) is not None:
            print(f"{len(errors)} {noun} parse error{'s' if len(errors) != 1 else ''}:", file=sys.stderr)
        for error in errors:
            print(error, file=sys.stderr)


async def _apply(ctx: ImportContext, stages: Sequence[Sequence[ImportKind]]) -> None:
    loop = asyncio.get_running_loop()
    register_interrupt(loop, ctx.interrupted)
    try:
        for stage in stages:
            await asyncio.gather(*(kind.apply(ctx) for kind in stage))
            for kind in stage:
                await kind.finish(ctx)
    finally:
        unregister_interrupt(loop)


def _report_results(stages: Sequence[Sequence[ImportKind]]) -> int:
    results = [result for kind in in_display_order(stages) for result in kind.results]
    print(file=sys.stderr)
    print_table([(r.name, r.type, r.action, result_cell(r)) for r in results], ("Name", "Type", "Action", "Result"))
    counts = Counter(result.result for result in results)
    print(f"\n  {counts['ok']} succeeded, {counts['failed']} failed.", file=sys.stderr)
    return 1 if counts["failed"] else 0
