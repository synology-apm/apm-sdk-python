"""Command body shared by `activity backup cancel` and `activity restore cancel`."""
from __future__ import annotations

import typer

from synology_apm.cli import _prompt
from synology_apm.cli._console import esc
from synology_apm.cli._context import AppContext
from synology_apm.cli._display import fmt_count, fmt_datetime
from synology_apm.cli._paging import find_item
from synology_apm.cli.errors import EXIT_ERROR, err_console
from synology_apm.cli.output import console
from synology_apm.sdk import BackupActivityCollection, RestoreActivityCollection


async def _cancel_activity(
    options: AppContext,
    collection: BackupActivityCollection | RestoreActivityCollection,
    activity_id: str,
    noun: str,
    *,
    yes: bool,
    quiet: bool,
) -> None:
    """Shared body of `activity backup cancel` / `activity restore cancel`.

    Locates the activity by ID among the ongoing activities, confirms (unless
    --yes), cancels it, and prints the success line (unless --quiet).
    """
    target = await find_item(
        lambda offset, limit: collection.list(limit=limit, offset=offset), lambda a: a.activity_id == activity_id,
    )

    if not target:
        err_console.print("[red]✗[/red] Running activity not found, or it has already completed.")
        raise typer.Exit(code=EXIT_ERROR)

    if not yes:
        err_console.print(f"[yellow]⚠[/yellow] Confirm cancel {esc(noun)} activity?")
        err_console.print(f"  Activity:  {esc(activity_id)}")
        err_console.print(f"  Workload:  {esc(target.workload_name)}")
        err_console.print(f"  Started:   {fmt_datetime(target.started_at)}")
        if target.items_processed is not None:
            err_console.print(f"  Progress:  {fmt_count(target.items_processed, 'item')}")
        else:
            err_console.print(f"  Progress:  {target.progress}%")
        _prompt.confirm_action(options, "\n  Confirm?")

    await collection.cancel(target)  # type: ignore[arg-type]
    if not quiet:
        console.print(f"[green]✓[/green] {esc(noun.capitalize())} cancelled.")
