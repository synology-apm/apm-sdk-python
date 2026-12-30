"""M365 mailbox export commands — shared export infrastructure and app factory.

Consumed by m365.py: import _TENANT_ID_OPTION, _make_export_app.
"""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import NamedTuple, cast

import typer

from synology_apm.cli import _prompt
from synology_apm.cli._async import run_async
from synology_apm.cli._columns import M365_EXPORT_COLUMNS, m365_export_activity_to_csv_row
from synology_apm.cli._console import esc, make_console, printable
from synology_apm.cli._context import AppContext, app_context
from synology_apm.cli._display import fmt_datetime, fmt_export_status, print_list_footer
from synology_apm.cli._helpers import abort_on_interrupt, apm_session, confirm_overwrite, poll_until
from synology_apm.cli._options import (
    LIMIT_OPTION,
    LIST_OUTPUT_OPTION,
    NAMESPACE_OPTION,
    OFFSET_OPTION,
    OWNER_WORKLOAD_ID_OPTION,
    PAGE_ALL_OPTION,
    QUIET_OPTION,
    RETIRED_OPTION,
    YES_OPTION,
)
from synology_apm.cli._paging import find_item
from synology_apm.cli._render import build_table
from synology_apm.cli._serializers import m365_export_activity_to_dict
from synology_apm.cli._spinner import api_spinner
from synology_apm.cli._validate import (
    WorkloadRef,
    print_resolved_saas_tenant,
    print_resolved_version,
    require_input,
    validate_resolve_args,
)
from synology_apm.cli.errors import EXIT_CANCEL, EXIT_ERROR, abortable, err_console, fail
from synology_apm.cli.output import ListOutputFormat, console, dispatch_paginated_list
from synology_apm.sdk import (
    APMClient,
    APMError,
    ExchangeExportCollection,
    GroupExportCollection,
    M365ExportActivity,
    M365ExportStartResult,
    M365ExportStatus,
    M365GroupInfo,
    M365UserInfo,
    M365Workload,
    M365WorkloadType,
)


class ExportDownloadTarget(NamedTuple):
    """A resolved export download URL and local destination path; unpacks as `(url, dest_path)`."""

    url: str
    dest_path: str


_TENANT_ID_OPTION = typer.Option(
    None, "--tenant-id", "-t",
    help="Tenant ID (from synology-apm-cli saas list; omit to auto-use the first M365 tenant)",
)


def _auto_download_filename(wl_name: str, archive_mailbox: bool, *, suffix: str = "") -> str:
    """Generate a safe PST filename: {wl_name}_{today}_{suffix}.pst

    suffix overrides the default "mailbox" / "archive_mailbox" label.
    """
    label = suffix if suffix else ("archive_mailbox" if archive_mailbox else "mailbox")
    return f"{_safe_export_name(wl_name)}_{date.today().strftime('%Y%m%d')}_{label}.pst"


def _auto_download_filename_by_id(wl_name: str, activity_id: str) -> str:
    """Generate a safe PST filename from workload name and activity ID (--id path)."""
    return f"{_safe_export_name(wl_name)}_{activity_id[:8]}.pst"


def _safe_export_name(wl_name: str) -> str:
    """Filesystem-safe stem derived from the workload display name."""
    return re.sub(r"[^\w.-]", "_", wl_name).strip("_") or "export"


_EXPORT_DOWNLOADABLE: frozenset[M365ExportStatus] = frozenset({
    M365ExportStatus.READY_TO_DOWNLOAD,
    M365ExportStatus.WARNING,
})
_EXPORT_TERMINAL: frozenset[M365ExportStatus] = frozenset({
    M365ExportStatus.READY_TO_DOWNLOAD,
    M365ExportStatus.WARNING,
    M365ExportStatus.DOWNLOADED,
    M365ExportStatus.FAILED,
    M365ExportStatus.CANCELED,
    M365ExportStatus.EXPIRED,
})


async def _find_export_to_cancel(
    col: ExchangeExportCollection | GroupExportCollection, start_result: M365ExportStartResult,
) -> M365ExportActivity | None:
    """Look up the activity of an export that no poll has found; report why it cannot be canceled if there is none.

    Raises typer.Abort on Ctrl+C.
    """
    try:
        activity = await abort_on_interrupt(col.get_activity_by_result(start_result))
    except APMError as exc:
        reason = esc(exc.message)
    else:
        if activity is not None:
            return activity
        reason = esc("it is not listed yet.")
    err_console.print(f"[red]✗[/red] The export could not be canceled: {reason}", soft_wrap=True)
    return None


async def _wait_until_downloadable(
    options: AppContext,
    col: ExchangeExportCollection | GroupExportCollection,
    start_result: M365ExportStartResult,
    identifier: str,
    cmd_prefix: str,
) -> M365ExportActivity:
    """Poll until the export is downloadable and return its activity; handle Ctrl+C and failed end states."""
    result = await poll_until(
        lambda: col.get_activity_by_result(start_result), lambda a: a.status in _EXPORT_TERMINAL, interval=5,
    )
    last_activity = result.last

    if result.outcome == "interrupted":
        console.print()
        with abortable():
            cancel = _prompt.confirm_or_no(options, "Cancel export task on APM? [y/N] ")
        status_hint = f"  Run [bold]{esc(cmd_prefix)} list {esc(identifier)}[/bold] to check status."
        if cancel:
            try:
                if last_activity is None:
                    last_activity = await _find_export_to_cancel(col, start_result)
                if last_activity is not None:
                    if last_activity.status in _EXPORT_TERMINAL:
                        console.print(f"  Export task has already finished on APM.\n{status_hint}")
                    else:
                        await abort_on_interrupt(col.cancel(last_activity))
                        console.print("[green]✓[/green] Export task canceled.")
                    raise typer.Exit(EXIT_CANCEL)
            except typer.Abort:
                console.print()
        activity_line = f"  Activity ID: {esc(last_activity.activity_id)}\n" if last_activity else ""
        console.print(f"  Export task still running on APM.\n{activity_line}{status_hint}")
        raise typer.Exit(EXIT_CANCEL)

    assert last_activity is not None
    if last_activity.status not in _EXPORT_DOWNLOADABLE:
        fail(f"Export ended with status: {fmt_export_status(last_activity.status)}")
    return last_activity


async def _start_export_and_resolve_url(
    options: AppContext,
    apm: APMClient,
    col: ExchangeExportCollection | GroupExportCollection,
    wl: M365Workload,
    *,
    is_group: bool,
    mailbox_label: str,
    cmd_prefix: str,
    version_id: str | None,
    archive_mailbox: bool,
    export_name: str | None,
    filename: str | None,
    no_wait: bool,
    yes: bool,
    quiet: bool = False,
) -> ExportDownloadTarget:
    """Auto-start mode: start a new export, wait until downloadable, return (url, dest_path)."""
    # --archive-mailbox is hidden (not real) for group exports; force it off here too, since
    # hidden only affects --help text, not whether the flag can still be passed.
    effective_archive = False if is_group else archive_mailbox
    effective_mailbox_label = mailbox_label if not effective_archive else "archive mailbox"

    with api_spinner("Fetching version..."):
        if version_id is not None:
            version = await apm.m365.workloads.get_version(wl, version_id)
        else:
            version = await apm.m365.workloads.get_latest_version(wl)
    print_resolved_version(version_id, version)

    dest_path = filename if filename is not None else _auto_download_filename(
        wl.name, effective_archive,
        suffix="group_mailbox" if is_group else "",
    )
    effective_export_name = export_name or Path(dest_path).name

    confirm_overwrite(options, dest_path, yes)

    with api_spinner("Starting export..."):
        if is_group:
            start_result = await apm.m365.group_export.start(
                wl, version, export_name=effective_export_name,
            )
        else:
            start_result = await apm.m365.exchange_export.start(
                wl, version,
                archive_mailbox=effective_archive,
                export_name=effective_export_name,
            )

    identifier = cast(M365GroupInfo, wl.info).mail if is_group else cast(M365UserInfo, wl.info).user_principal_name

    if not start_result.ready_to_download:
        if no_wait:
            activity = await col.get_activity_by_result(start_result)
            if activity is not None:
                activity_hint = f"  Activity ID: {esc(activity.activity_id)}"
            else:
                activity_hint = (
                    f"  Run [bold]{esc(cmd_prefix)} list {esc(identifier)}[/bold]"
                    f" to get the Activity ID"
                )
            if not quiet:
                console.print(
                    f"[green]✓[/green] Export started for [bold]{esc(wl.name)}[/bold]"
                    f" ({esc(effective_mailbox_label)})\n"
                    f"{activity_hint}\n"
                    f"  Re-run with [bold]--id <activity-id>[/bold] to download."
                )
            raise typer.Exit(0)

        if not quiet:
            console.print(
                f"Export started for [bold]{esc(wl.name)}[/bold] ({esc(effective_mailbox_label)})\n"
                f"Waiting for APM to finish exporting...  [dim](Ctrl+C to interrupt)[/dim]"
            )
        ready_activity = await _wait_until_downloadable(options, col, start_result, identifier, cmd_prefix)
        url = await col.get_download_url_by_activity(ready_activity)
        return ExportDownloadTarget(url, dest_path)

    url = await col.get_download_url_by_ready_result(start_result)
    return ExportDownloadTarget(url, dest_path)


async def _find_export(
    col: ExchangeExportCollection | GroupExportCollection, wl: M365Workload, activity_id: str,
) -> M365ExportActivity | None:
    return await find_item(
        lambda offset, limit: col.list(wl, limit=limit, offset=offset), lambda a: a.activity_id == activity_id,
    )


async def _resolve_existing_export_url(
    options: AppContext,
    col: ExchangeExportCollection | GroupExportCollection,
    wl: M365Workload,
    *,
    activity_id: str,
    filename: str | None,
    yes: bool,
) -> ExportDownloadTarget:
    """Direct mode (--id): look up a previously started export, return (url, dest_path)."""
    dest_path = filename if filename is not None else _auto_download_filename_by_id(
        wl.name, activity_id
    )
    confirm_overwrite(options, dest_path, yes)

    activity = await _find_export(col, wl, activity_id)
    if activity is None:
        err_console.print(f"[red]✗[/red] Activity '{esc(activity_id)}' not found.")
        raise typer.Exit(EXIT_ERROR)
    url = await col.get_download_url_by_activity(activity)
    return ExportDownloadTarget(url, dest_path)


async def _download_with_progress(apm: APMClient, url: str, dest_path: str, *, quiet: bool = False) -> None:
    """Stream the export file to dest_path with a transient progress bar on stderr.

    The progress bar is skipped entirely when quiet=True.
    """
    if quiet:
        await apm.download_file(url, dest_path)
        return

    from rich.progress import (
        BarColumn,
        DownloadColumn,
        Progress,
        TextColumn,
        TimeRemainingColumn,
        TransferSpeedColumn,
    )

    with Progress(
        TextColumn("{task.description}", style="progress.description", markup=False),
        BarColumn(),
        DownloadColumn(),
        TransferSpeedColumn(),
        TimeRemainingColumn(),
        console=make_console(stderr=True),
        transient=True,
    ) as progress:
        task_id = progress.add_task(f"Downloading {printable(dest_path)}...", total=None)

        def on_progress(downloaded: int, total: int | None) -> None:
            progress.update(task_id, completed=downloaded, total=total)

        await apm.download_file(url, dest_path, on_progress=on_progress)


def _make_export_app(type_name: str, search_arg_help: str) -> typer.Typer:
    """Build the 'synology-apm-cli m365 (exchange|group) export' sub-app (list / cancel / download).

    download auto-starts a new export when --id is omitted, or downloads an
    existing export when --id is provided.
    """
    is_group = type_name == "group"
    mailbox_label = "group mailbox" if is_group else "mailbox"
    cmd_prefix = f"synology-apm-cli m365 {type_name} export"
    export_app = typer.Typer(
        help="Export Group mailbox to PST." if is_group else "Export Exchange mailbox to PST.",
        no_args_is_help=True,
    )

    wl_type = M365WorkloadType.GROUP if is_group else M365WorkloadType.EXCHANGE

    async def _get_workload(
        apm: APMClient, ref: WorkloadRef, tenant_id: str | None, is_retired: bool
    ) -> M365Workload:
        """Resolve the workload via get() (--workload-id/--namespace) or get_by_name() (name)."""
        wl = await ref.resolve_m365(apm, tenant_id, wl_type, is_retired=is_retired)
        print_resolved_saas_tenant(tenant_id, wl.tenant_id)
        return wl

    # ── export list ───────────────────────────────────────────────────────

    @export_app.command("list")
    @run_async
    async def _export_list(
        ctx: typer.Context,
        name: str | None = typer.Argument(None, help=search_arg_help),
        workload_id: str | None = OWNER_WORKLOAD_ID_OPTION,
        namespace: str | None = NAMESPACE_OPTION,
        tenant_id: str | None = _TENANT_ID_OPTION,
        retired: bool = RETIRED_OPTION,
        limit: int = LIMIT_OPTION,
        offset: int = OFFSET_OPTION,
        page_all: bool = PAGE_ALL_OPTION,
        output: ListOutputFormat = LIST_OUTPUT_OPTION,
    ) -> None:
        """List export tasks for a workload."""
        ref = validate_resolve_args(ctx, name, workload_id, namespace, id_flag="--workload-id")
        async with apm_session(ctx) as apm:
            wl = await _get_workload(apm, ref, tenant_id, is_retired=retired)
            col = apm.m365.group_export if is_group else apm.m365.exchange_export
            result = await dispatch_paginated_list(
                lambda off, lim: col.list(wl, limit=lim, offset=off),
                limit=limit, offset=offset, page_all=page_all, output=output,
                to_dict=m365_export_activity_to_dict, to_csv_row=m365_export_activity_to_csv_row,
            )

        if result is None:
            return

        activities, total = result

        if not activities:
            console.print("[dim]No export tasks found.[/dim]")
            return

        console.print(build_table(M365_EXPORT_COLUMNS, activities))
        print_list_footer(console, len(activities), total, offset)

    # ── export cancel ─────────────────────────────────────────────────────

    _cancel_help = (
        "Cancel an in-progress export task.\n\n"
        "\b\n"
        "Search mode:\n"
        f'  {cmd_prefix} cancel "alice@contoso.com" --id <activity-id>\n\n'
        "\b\n"
        "Direct mode:\n"
        f"  {cmd_prefix} cancel --workload-id <wl-id> --namespace <ns> --id <activity-id>"
    )

    @export_app.command("cancel", help=_cancel_help)
    @run_async
    async def _export_cancel(
        ctx: typer.Context,
        name: str | None = typer.Argument(None, help=search_arg_help),
        activity_id: str | None = typer.Option(None, "--id", help="Activity ID (from export list)"),
        workload_id: str | None = OWNER_WORKLOAD_ID_OPTION,
        namespace: str | None = NAMESPACE_OPTION,
        tenant_id: str | None = _TENANT_ID_OPTION,
        retired: bool = RETIRED_OPTION,
        yes: bool = YES_OPTION,
        quiet: bool = QUIET_OPTION,
    ) -> None:
        ref = validate_resolve_args(ctx, name, workload_id, namespace, id_flag="--workload-id")
        activity_id = require_input(ctx, activity_id, "--id")
        async with apm_session(ctx, abortable=True) as apm:
            wl = await _get_workload(apm, ref, tenant_id, is_retired=retired)
            col = apm.m365.group_export if is_group else apm.m365.exchange_export
            activity = await _find_export(col, wl, activity_id)
            if activity is None:
                err_console.print(f"[red]✗[/red] Activity '{esc(activity_id)}' not found.")
                raise typer.Exit(EXIT_ERROR)

            # Mirrors _cancel_activity()'s confirm-unless-yes prompt in _actions.py — kept
            # separate rather than shared because the confirm detail fields differ (Source, not
            # Workload/Progress); keep both in sync if the confirm UX changes.
            if not yes:
                err_console.print("[yellow]⚠[/yellow] Confirm cancel export task?")
                err_console.print(f"  Activity: {esc(activity_id)}")
                err_console.print(f"  Source:   {esc(activity.source_name)}")
                err_console.print(f"  Started:  {fmt_datetime(activity.started_at)}")
                _prompt.confirm_action(app_context(ctx), "\n  Confirm?")

            await col.cancel(activity)

        if not quiet:
            console.print(f"[green]✓[/green] Export task {esc(activity_id)} canceled.")

    # ── export download ───────────────────────────────────────────────────

    _download_help = (
        "Start an export and download the PST file, or download an existing export.\n\n"
        "\b\n"
        "Auto-start mode (no --id): starts a new export then downloads when ready.\n"
        f'  {cmd_prefix} download "alice@contoso.com"\n'
        f'  {cmd_prefix} download "alice@contoso.com" --version-id <vid>\n'
        f'  {cmd_prefix} download "alice@contoso.com" --no-wait\n\n'
        "\b\n"
        "Direct download mode (--id): downloads a previously started export.\n"
        f'  {cmd_prefix} download "alice@contoso.com" --id <activity-id>\n'
        f"  {cmd_prefix} download --workload-id <wl-id> --namespace <ns> --id <activity-id>"
    )

    @export_app.command("download", help=_download_help)
    @run_async
    async def _export_download(
        ctx: typer.Context,
        name: str | None = typer.Argument(None, help=search_arg_help),
        activity_id: str | None = typer.Option(None, "--id", help="Activity ID (from export list)"),
        filename: str | None = typer.Option(
            None, "--filename", "-f",
            help="Output file path (e.g. mailbox.pst); auto-generated from the workload name if omitted",
        ),
        version_id: str | None = typer.Option(
            None, "--version-id", help="Version ID for auto-start (omit for latest version)"
        ),
        archive_mailbox: bool = typer.Option(
            False, "--archive-mailbox",
            help="Export archive mailbox instead of primary (auto-start only; Exchange only)",
            hidden=is_group,
        ),
        export_name: str | None = typer.Option(
            None, "--export-name",
            help='PST filename (auto-generated if omitted; auto-start only)',
        ),
        no_wait: bool = typer.Option(
            False, "--no-wait",
            help="Auto-start only: exit immediately if export is not ready; use --id <activity-id> to download later",
        ),
        workload_id: str | None = OWNER_WORKLOAD_ID_OPTION,
        namespace: str | None = NAMESPACE_OPTION,
        tenant_id: str | None = _TENANT_ID_OPTION,
        retired: bool = RETIRED_OPTION,
        yes: bool = typer.Option(False, "--yes", "-y", help="Skip overwrite confirmation prompt"),
        quiet: bool = QUIET_OPTION,
    ) -> None:
        ref = validate_resolve_args(ctx, name, workload_id, namespace, id_flag="--workload-id")

        dest_path: str | None = None
        try:
            async with apm_session(ctx) as apm:
                wl = await _get_workload(apm, ref, tenant_id, is_retired=retired)

                col = apm.m365.group_export if is_group else apm.m365.exchange_export

                if activity_id is None:
                    url, dest_path = await _start_export_and_resolve_url(
                        app_context(ctx), apm, col, wl,
                        is_group=is_group,
                        mailbox_label=mailbox_label,
                        cmd_prefix=cmd_prefix,
                        version_id=version_id,
                        archive_mailbox=archive_mailbox,
                        export_name=export_name,
                        filename=filename,
                        no_wait=no_wait,
                        yes=yes,
                        quiet=quiet,
                    )
                else:
                    url, dest_path = await _resolve_existing_export_url(
                        app_context(ctx), col, wl, activity_id=activity_id, filename=filename, yes=yes,
                    )

                await _download_with_progress(apm, url, dest_path, quiet=quiet)

        except OSError as exc:
            # The SDK stages the download in a .part file and only moves it into
            # place on success, so an existing file at dest_path is untouched on
            # failure. Do not unlink dest_path here — that would delete the user's
            # previous good download.
            err_console.print(f"[red]✗[/red] Download failed: {esc(str(exc))}")
            raise typer.Exit(EXIT_ERROR) from exc

        assert dest_path is not None
        if not quiet:
            console.print(f"[green]✓[/green] Saved to [bold]{esc(dest_path)}[/bold]")

    return export_app
