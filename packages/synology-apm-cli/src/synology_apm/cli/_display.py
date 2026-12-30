"""CLI display helpers — formatters, table renderers, and shared display tables."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from rich.console import Console

from synology_apm.cli._console import Markup, esc, pad
from synology_apm.cli._labels import (
    _ACTIVITY_LOG_TYPE_DISPLAY,
    _BACKUP_ACTIVITY_STATUS_DISPLAY,
    _COPY_REASON_MESSAGES,
    _EXPORT_STATUS_DISPLAY,
    _FILE_SERVER_TYPE_DISPLAY,
    _HYPERVISOR_TYPE_DISPLAY,
    _LOG_LEVEL_DISPLAY,
    _PLAN_CATEGORY_DISPLAY,
    _REMOTE_STORAGE_STATUS_DISPLAY,
    _REMOTE_STORAGE_TYPE_DISPLAY,
    _RESTORE_ACTIVITY_STATUS_DISPLAY,
    _RESTORE_TYPE_DISPLAY,
    _SANDBOX_ADAPTER_MODEL_DISPLAY,
    _SANDBOX_DISK_CONTROLLER_DISPLAY,
    _SANDBOX_MACHINE_TYPE_DISPLAY,
    _SANDBOX_VIDEO_CARD_DISPLAY,
    _SCHEDULE_FREQUENCY_LABELS,
    _SERVER_LOG_LEVEL_DISPLAY,
    _SERVER_STATUS_DISPLAY,
    _VERIFY_STATUS_DISPLAY,
    _VERSION_COPY_STATUS_DISPLAY,
    _VERSION_STATUS_DISPLAY,
    _WEEKDAY_LABELS,
    _WORKLOAD_STATUS_DISPLAY,
    _WORKLOAD_TYPE_DISPLAY,
    BACKUP_SCOPE_LABELS,
)
from synology_apm.cli._render import Column, Field, build_table, field_rows, print_fields, print_rows
from synology_apm.cli.output import to_local_iso
from synology_apm.sdk import (
    Activity,
    ActivityLogEntry,
    APMActivityLogType,
    BackupActivity,
    BackupActivityStatus,
    CopyReason,
    GWSWorkload,
    GWSWorkloadType,
    HypervisorType,
    LocationInfo,
    LogLevel,
    M365ExportStatus,
    M365Workload,
    MachineBackupWindow,
    MachineWorkload,
    MachineWorkloadType,
    PlanBackupCopyStatus,
    ProtectionPlanPolicy,
    ProtectionRetentionPolicy,
    ProtectionSchedule,
    RemoteStorageStatus,
    RemoteStorageType,
    RestoreActivity,
    RestoreActivityStatus,
    RestoreType,
    RetentionType,
    RetirementRetentionPolicy,
    SandboxAdapterModel,
    SandboxDiskController,
    SandboxMachineType,
    SandboxVideoCard,
    ScheduleFrequency,
    ServerStatus,
    TieringStatus,
    VerifyStatus,
    VersionCopyStatus,
    VersionLocation,
    VersionStatus,
    WeekDay,
    Workload,
    WorkloadCategory,
    WorkloadStatus,
    WorkloadVersion,
)

_COPY_PROGRESS_STATUSES: frozenset[VersionCopyStatus] = frozenset({
    VersionCopyStatus.WAITING, VersionCopyStatus.SCHEDULED,
    VersionCopyStatus.IN_PROGRESS, VersionCopyStatus.RETRY, VersionCopyStatus.FAILED,
})


def fmt_server_log_level(level: LogLevel) -> Markup:
    """Word-style severity label for the server log list tables."""
    return _SERVER_LOG_LEVEL_DISPLAY.get(level, level.value)


def fmt_activity_log_type(log_type: APMActivityLogType | None) -> Markup:
    """Display label for an activity log type; '-' when absent."""
    if log_type is None:
        return "-"
    return _ACTIVITY_LOG_TYPE_DISPLAY.get(log_type, "-")


def fmt_schedule_frequency(freq: ScheduleFrequency) -> Markup:
    """Convert a ScheduleFrequency to a short human-readable schedule label."""
    return _SCHEDULE_FREQUENCY_LABELS.get(freq, str(freq.value))


def fmt_schedule_label(policy: ProtectionPlanPolicy) -> Markup | None:
    """Short schedule-type label for a plan policy; None when no schedule is set."""
    if policy.schedule is None:
        return None
    return _SCHEDULE_FREQUENCY_LABELS.get(policy.schedule.frequency, str(policy.schedule.frequency.value))


def fmt_restore_type(restore_type: RestoreType | None) -> Markup:
    """Format a RestoreType as a short human-readable string, or '-' when absent."""
    if restore_type is None:
        return "-"
    return _RESTORE_TYPE_DISPLAY.get(restore_type, restore_type.value)


def fmt_sandbox_video_card(v: SandboxVideoCard) -> Markup:
    """Convert a SandboxVideoCard to its display label."""
    return _SANDBOX_VIDEO_CARD_DISPLAY.get(v, v.value)


def fmt_sandbox_machine_type(v: SandboxMachineType) -> Markup:
    """Convert a SandboxMachineType to its display label."""
    return _SANDBOX_MACHINE_TYPE_DISPLAY.get(v, v.value)


def fmt_sandbox_adapter_model(v: SandboxAdapterModel) -> Markup:
    """Convert a SandboxAdapterModel to its display label."""
    return _SANDBOX_ADAPTER_MODEL_DISPLAY.get(v, v.value)


def fmt_sandbox_disk_controller(v: SandboxDiskController) -> Markup:
    """Convert a SandboxDiskController to its display label."""
    return _SANDBOX_DISK_CONTROLLER_DISPLAY.get(v, v.value)


def fmt_on_off(enabled: bool) -> Markup:
    """Convert an on/off setting to its display label (also its CLI flag value)."""
    return "on" if enabled else "off"


def fmt_sriov_support(supported: bool) -> Markup:
    """Convert a network's SR-IOV support to its display label."""
    return "supported" if supported else "-"


def fmt_memory_mb(mb: int) -> Markup:
    """Format a memory size given in MB."""
    return f"{mb} MB"


def fmt_machine_workload_type(wl: MachineWorkload) -> Markup:
    """Display label of a machine workload's type, with the file server type for FS."""
    base = _WORKLOAD_TYPE_DISPLAY.get(wl.workload_type, wl.workload_type.value)
    if wl.workload_type == MachineWorkloadType.FS and wl.fs_config is not None:
        return f"{base} / {_FILE_SERVER_TYPE_DISPLAY.get(wl.fs_config.server_type, 'Unknown')}"
    return base


def fmt_category(cat: WorkloadCategory) -> Markup:
    """Convert a WorkloadCategory to its display label."""
    return _PLAN_CATEGORY_DISPLAY.get(cat, cat.value)


def fmt_count(n: int, noun: Markup) -> Markup:
    """Format a count with its noun agreeing in number (e.g. '1 version', '2 versions'); the plural adds "s"."""
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def fmt_bytes(n: int | None) -> Markup:
    """Convert bytes to a human-readable string (e.g. '1.2 GB'). Returns '-' when n is None."""
    if n is None:
        return "-"
    if n == 0:
        return "0 B"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024.0:
            return f"{n:.1f} {unit}"
        n /= 1024.0  # type: ignore[assignment]
    return f"{n:.1f} PB"


def fmt_datetime(dt: datetime | None) -> Markup:
    """Format a datetime as a local time string; returns '-' when None."""
    if dt is None:
        return "-"
    local = dt.astimezone()
    return local.strftime("%Y-%m-%d %H:%M:%S")


def fmt_datetime_iso(dt: datetime | None) -> str | None:
    """Format a datetime as a local-timezone ISO 8601 string; returns None when None."""
    return to_local_iso(dt)


def fmt_duration(seconds: int | None) -> Markup:
    """Format seconds as H:MM:SS; returns '-' when None or negative."""
    if seconds is None or seconds < 0:
        return "-"
    h, r = divmod(seconds, 3600)
    m, s = divmod(r, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def fmt_version_status(status: VersionStatus) -> Markup:
    """Convert a VersionStatus to a color-coded display string."""
    return _VERSION_STATUS_DISPLAY.get(status, str(status.value))


def fmt_backup_activity_status(act: BackupActivity) -> Markup:
    """Convert a BackupActivity's status to a color-coded display string."""
    if act.status == BackupActivityStatus.BACKING_UP:
        if act.items_processed is not None:
            return f"[blue]⠸ Backing up ({fmt_count(act.items_processed, 'item')})[/blue]"
        return f"[blue]⠸ Backing up ({act.progress}%)[/blue]"
    return _BACKUP_ACTIVITY_STATUS_DISPLAY.get(act.status, str(act.status.value))


def fmt_restore_activity_status(act: RestoreActivity) -> Markup:
    """Convert a RestoreActivity's status to a color-coded display string."""
    if act.status == RestoreActivityStatus.RESTORING:
        if act.items_processed is not None:
            return f"[blue]⠸ Restoring ({fmt_count(act.items_processed, 'item')})[/blue]"
        return f"[blue]⠸ Restoring ({act.progress}%)[/blue]"
    return _RESTORE_ACTIVITY_STATUS_DISPLAY.get(act.status, str(act.status.value))


def fmt_verify_status(vs: VerifyStatus | None) -> Markup:
    """Convert a VerifyStatus to a color-coded display string; returns '-' when None."""
    if vs is None:
        return "-"
    return _VERIFY_STATUS_DISPLAY.get(vs, str(vs.value))


def fmt_version_copy_status(status: VersionCopyStatus | None) -> Markup:
    """Convert a VersionCopyStatus to a color-coded display string; returns '-' when None."""
    if status is None:
        return "-"
    return _VERSION_COPY_STATUS_DISPLAY.get(status, str(status.value))


def fmt_copy_reason(reason: CopyReason | None) -> Markup | None:
    """Return a human-readable detail string for a CopyReason; returns None when no message applies.

    Shared helper for version copy status, plan backup copy status, and tiering status detail.
    Returns None for None and NO_VERSIONS_TO_COPY (handled separately by the caller).
    """
    if reason is None or reason == CopyReason.NO_VERSIONS_TO_COPY:
        return None
    return _COPY_REASON_MESSAGES.get(reason)


def fmt_copy_status(info: TieringStatus | PlanBackupCopyStatus | None) -> Markup:
    """Format a TieringStatus or PlanBackupCopyStatus for display; handles NO_VERSIONS_TO_COPY override."""
    if info is None:
        return "-"
    if info.status == VersionCopyStatus.COMPLETED and info.reason == CopyReason.NO_VERSIONS_TO_COPY:
        return "No versions to copy"
    return fmt_version_copy_status(info.status)


def fmt_retention(retention: ProtectionRetentionPolicy) -> Markup:
    """Format a ProtectionRetentionPolicy as a short human-readable string (e.g. '30 days', '10 versions')."""
    r = retention
    if r.retention_type == RetentionType.KEEP_ALL:
        return "Keep all"
    if r.retention_type == RetentionType.KEEP_DAYS and r.days:
        return fmt_count(r.days, "day")
    if r.retention_type == RetentionType.KEEP_VERSIONS and r.versions:
        return fmt_count(r.versions, "version")
    if r.retention_type == RetentionType.KEEP_ADVANCED:
        return "Advanced rules"
    return "-"


def fmt_retirement_retention(r: RetirementRetentionPolicy) -> Markup:
    """Format a RetirementRetentionPolicy as a short human-readable string."""
    if r.days is not None and r.keep_latest_version:
        return f"{fmt_count(r.days, 'day')} + latest"
    if r.days is not None:
        return fmt_count(r.days, "day")
    if r.keep_latest_version:
        return "Latest version"
    return "Keep all"


def fmt_location_info(info: LocationInfo) -> str:
    """Format a LocationInfo as a display string: name or name (vault)."""
    return f"{info.name} ({info.vault})" if info.vault else info.name


def fmt_location_name(loc: VersionLocation) -> str:
    """Format a VersionLocation as a display string: name or name (vault)."""
    return fmt_location_info(loc.location_info)


def fmt_backup_server(wl: Workload) -> str:
    """Return the backup_server display name for a Workload; returns '-' when unknown."""
    loc = wl.backup_server
    return loc.name if loc else "-"


def fmt_backup_copy(wl: Workload) -> str:
    """Return the backup_copy_destination display string for a Workload; returns '-' when not configured."""
    loc = wl.backup_copy_destination
    if not loc:
        return "-"
    return f"{loc.name} ({loc.vault})" if loc.vault else loc.name


def fmt_m365_info(wl: M365Workload) -> str:
    """Return the value that identifies an M365 workload (e.g. its UPN); '-' when unknown."""
    return wl.info.label if wl.info else "-"


def fmt_gws_info(wl: GWSWorkload) -> str:
    """Return the value that identifies a GWS workload; '-' when unknown.

    The backup user for a Shared Drive, the info label (email) for every other sub-type.
    """
    if wl.workload_type == GWSWorkloadType.SHARED_DRIVE:
        return wl.backup_user or "-"
    return wl.info.label if wl.info else "-"


def fmt_workload_status(wl: Workload) -> Markup:
    """Convert a Workload's current backup status to a color-coded display string."""
    if wl.status == WorkloadStatus.BACKING_UP:
        if wl.items_backed_up is not None:
            return f"[blue]⠸ Backing up ({fmt_count(wl.items_backed_up, 'item')})[/blue]"
        if wl.backup_progress is not None:
            return f"[blue]⠸ Backing up ({wl.backup_progress}%)[/blue]"
    return _WORKLOAD_STATUS_DISPLAY.get(wl.status, str(wl.status.value))


def print_list_footer(console: Console, n: int, total: int | None, offset: int = 0) -> None:
    """Display a pagination summary after a table.

    total of None (or negative) means the API does not report a total count; in that
    case only the shown count is printed (offset range and "of N" are omitted).
    """
    if total is None or total < 0:
        console.print(f"[dim]Showing {n}[/dim]")
        return
    if offset > 0:
        console.print(f"[dim]Showing {offset + 1}–{offset + n} of {total}[/dim]")
    else:
        console.print(f"[dim]Showing {n} of {total}[/dim]")


_LOG_ENTRY_COLUMNS: tuple[Column[ActivityLogEntry], ...] = (
    Column("Time", lambda e: fmt_datetime(e.timestamp), {"min_width": 19}),
    Column("Level", markup=lambda e: _LOG_LEVEL_DISPLAY.get(e.level, e.level.value), options={"width": 8}),
    Column("Message", lambda e: e.message),
)


def render_log_table(console: Console, log_entries: tuple[ActivityLogEntry, ...] | None) -> None:
    """Render activity log entries as a Rich table; no-op when log_entries is empty or None."""
    if not log_entries:
        return
    console.print()
    console.print("[bold]── Logs[/bold]")
    console.print(build_table(_LOG_ENTRY_COLUMNS, log_entries))


_ACTIVITY_LABEL_WIDTH = 24


def _destination_hypervisor(act: RestoreActivity) -> Markup:
    hypervisor = act.destination_inventory
    assert hypervisor is not None  # the line is shown only then
    return esc(f"{hypervisor.hostname} ({hypervisor.address})" if hypervisor.address else hypervisor.hostname)


_ACTIVITY_STATUS: Field[BackupActivity] = Field("Status", markup=fmt_backup_activity_status)
_ACTIVITY_WORKLOAD: Field[Activity] = Field("Workload", markup=lambda a: esc(a.workload_name))
_ACTIVITY_PLAN: tuple[Field[BackupActivity], ...] = (
    Field("Plan", lambda a: a.plan_name),
    Field(
        "Backup Scope",
        lambda a: BACKUP_SCOPE_LABELS.get(a.backup_scope, a.backup_scope.value) if a.backup_scope else None,
        shown=lambda a: a.backup_scope is not None,
    ),
)
_ACTIVITY_TIMES: tuple[Field[Activity], ...] = (
    Field("Start", lambda a: fmt_datetime(a.started_at)),
    Field("End", lambda a: fmt_datetime(a.finished_at)),
    Field("Duration", lambda a: fmt_duration(a.duration_seconds)),
)
_ACTIVITY_TRANSFERRED: Field[Activity] = Field("Transferred", lambda a: fmt_bytes(a.data_transferred_bytes))
_ACTIVITY_PROCESSED: Field[Activity] = Field(
    "Processed items",
    markup=lambda a: (
        f"{a.processed_success_count} succeeded, "
        f"{fmt_count(a.processed_warning_count or 0, 'warning')}, "
        f"{fmt_count(a.processed_error_count or 0, 'error')}"
    ),
    shown=lambda a: a.processed_success_count is not None,
)
_BACKUP_ACTIVITY_DATA: tuple[Field[BackupActivity], ...] = (
    Field("Data Change", lambda a: fmt_bytes(a.data_change_bytes)),
    _ACTIVITY_TRANSFERRED,
    Field("Actual Capacity Used", lambda a: fmt_bytes(a.data_deduped_bytes)),
    _ACTIVITY_PROCESSED,
)
_RESTORE_ACTIVITY_FIELDS: tuple[Field[RestoreActivity], ...] = (
    Field("Status", markup=fmt_restore_activity_status),
    _ACTIVITY_WORKLOAD,
    Field("Restore Type", lambda a: fmt_restore_type(a.restore_type), shown=lambda a: a.restore_type is not None),
    Field("Version", lambda a: fmt_datetime(a.version_timestamp), shown=lambda a: a.version_timestamp is not None),
    Field(
        "Restore from", markup=lambda a: esc(fmt_location_info(a.restore_from_info)) if a.restore_from_info else "",
        shown=lambda a: a.restore_from_info is not None,
    ),
    Field("Destination", lambda a: a.restore_destination, shown=lambda a: bool(a.restore_destination)),
    Field("Destination path", lambda a: a.destination_path, shown=lambda a: bool(a.destination_path)),
    Field(
        "Destination hypervisor", markup=_destination_hypervisor, shown=lambda a: a.destination_inventory is not None,
    ),
    Field("Operator", lambda a: a.operator, shown=lambda a: bool(a.operator)),
)


def print_activity_detail(console: Console, act: BackupActivity, *, show_workload: bool = False) -> None:
    """Render a backup activity's Status/Plan/timing/data/log body.

    Shared by print_version_detail() (as the "Activity Detail" section of `machine
    version get` / `m365 version get` / `gws version get`) and `activity backup get`, which
    prints its own header before calling this and passes show_workload=True for its extra
    Workload: line (print_version_detail's own header already names the workload, so it
    omits that line).
    """
    workload = (_ACTIVITY_WORKLOAD,) if show_workload else ()
    print_fields(
        console, act, (_ACTIVITY_STATUS, *workload, *_ACTIVITY_PLAN), _ACTIVITY_TIMES, _BACKUP_ACTIVITY_DATA,
        width=_ACTIVITY_LABEL_WIDTH,
    )
    render_log_table(console, act.log_entries)


def print_restore_activity_detail(console: Console, act: RestoreActivity) -> None:
    """Render the body of the detail view of a restore activity."""
    print_fields(
        console, act, _RESTORE_ACTIVITY_FIELDS, _ACTIVITY_TIMES, (_ACTIVITY_TRANSFERRED, _ACTIVITY_PROCESSED),
        width=_ACTIVITY_LABEL_WIDTH,
    )
    render_log_table(console, act.log_entries)


def _version_row(label: Markup, value: Markup) -> Markup:
    """Format one `Label: value` line of the version detail view.

    An empty label continues the value of the line above. Both are Rich markup.
    """
    return pad(label, _ACTIVITY_LABEL_WIDTH) + value


def print_version_detail(console: Console, v: WorkloadVersion, act: BackupActivity) -> None:
    """Render the version + activity detail view for TABLE output mode."""
    console.print("[bold]── Version[/bold]")
    console.print(_version_row("Version ID:", esc(v.version_id)))
    console.print(_version_row("Workload ID:", esc(v.workload_id)))
    console.print(_version_row("Namespace:", esc(v.namespace)))
    if v.locked:
        console.print(_version_row("Locked:", "🔒"))
    if v.locations:
        loc_lines = [esc(fmt_location_name(loc)) for loc in v.locations]
        console.print(_version_row("Locations:", loc_lines[0]))
        for line in loc_lines[1:]:
            console.print(_version_row("", line))
    if v.copy_status is not None:
        console.print(_version_row("Copy Status:", fmt_version_copy_status(v.copy_status)))
        reason_str = fmt_copy_reason(v.copy_reason)
        if reason_str:
            console.print(_version_row("", reason_str))
    console.print()
    console.print(f"[bold]── Activity Detail — {esc(act.workload_name)}[/bold]")
    print_activity_detail(console, act)


# ── M365 export status ────────────────────────────────────────────────────────


def fmt_export_status(status: M365ExportStatus) -> Markup:
    """Return a Rich-formatted label for an M365ExportStatus value."""
    return _EXPORT_STATUS_DISPLAY.get(status, "[bright_black]Unknown[/bright_black]")


# ── Infrastructure formatters ─────────────────────────────────────────────────


def fmt_server_status(status: ServerStatus) -> Markup:
    """Rich-formatted label for a backup server status."""
    return _SERVER_STATUS_DISPLAY.get(status, f"[dim]{status.value}[/dim]")


def fmt_usage_pct(pct: float, *, fixed_width: bool = True) -> Markup:
    """Color-coded percentage label; yellow >= 80%, red >= 90%."""
    s = f"{pct:>3.0f}%" if fixed_width else f"{pct:.0f}%"
    if pct >= 90:
        return f"[red]{s}[/red]"
    if pct >= 80:
        return f"[yellow]{s}[/yellow]"
    return s


def fmt_storage_usage(used: Markup, total: Markup, pct: float | None) -> Markup:
    """Format combined storage usage cell: 'Z% (X / Y)' with color-coded percentage."""
    if pct is None:
        return "-"
    return f"{fmt_usage_pct(pct)} ({used} / {total})"


def fmt_management_url(address: str, port: str) -> str:
    """Build the base management URL. Omits port when empty or when it is the standard HTTPS port 443."""
    if not address:
        return ""
    if port and port != "443":
        return f"https://{address}:{port}"
    return f"https://{address}"


def fmt_remote_storage_status(status: RemoteStorageStatus) -> Markup:
    """Rich-formatted label for a remote storage status."""
    return _REMOTE_STORAGE_STATUS_DISPLAY.get(status, f"[dim]{status.value}[/dim]")


def fmt_encryption_enabled(enabled: bool) -> Markup:
    """Rich-formatted label for the remote storage encryption flag."""
    return "[green]✓ Enabled[/green]" if enabled else "[dim]✗ Disabled[/dim]"


def fmt_remote_storage_type(storage_type: RemoteStorageType, device_model: str) -> str:
    """Display label for a remote storage type; APV includes the device model."""
    label = _REMOTE_STORAGE_TYPE_DISPLAY.get(storage_type, "Unknown")
    if storage_type == RemoteStorageType.ACTIVE_PROTECT_VAULT and device_model:
        return f"{label} ({device_model})"
    return label


def fmt_hypervisor_type(host_type: HypervisorType) -> Markup:
    """Display label for a hypervisor host type."""
    return _HYPERVISOR_TYPE_DISPLAY.get(host_type, f"[dim]{host_type.value}[/dim]")


def fmt_remote_storage_usage(used_bytes: int | None, remaining_bytes: int | None) -> Markup:
    """Format the Remote Storage usage column.

    Both used and remaining available → "442.8 KB (341.8 GB left)"
    Only used available               → "442.8 KB"
    used unavailable                  → "-"
    """
    if used_bytes is None:
        return "-"
    used = fmt_bytes(used_bytes)
    if remaining_bytes is not None:
        return f"{used} ({fmt_bytes(remaining_bytes)} left)"
    return used


# ── Plan schedule / retention detail formatters ───────────────────────────────

_WEEKDAY_DISPLAY_ORDER = [
    WeekDay.MONDAY, WeekDay.TUESDAY, WeekDay.WEDNESDAY, WeekDay.THURSDAY,
    WeekDay.FRIDAY, WeekDay.SATURDAY, WeekDay.SUNDAY,
]


def fmt_schedule_str(sch: ProtectionSchedule) -> Markup:
    """Render a ProtectionSchedule to a human-readable string."""
    if sch.frequency == ScheduleFrequency.AFTER_BACKUP:
        return "After Backup"
    if sch.frequency == ScheduleFrequency.MANUAL:
        return "Manual"
    t = sch.start_time
    if sch.frequency == ScheduleFrequency.HOURLY:
        return f"Hourly at :{t.minute:02d}" if t else "Hourly"
    if sch.frequency == ScheduleFrequency.DAILY:
        return f"Daily, {t.hour:02d}:{t.minute:02d}" if t else "Daily"
    days = ", ".join(
        _WEEKDAY_LABELS[d] for d in sorted(sch.weekdays, key=lambda w: w.value)
    ) if sch.weekdays else "-"
    return f"Weekly on {days}, {t.hour:02d}:{t.minute:02d}" if t else f"Weekly on {days}"


def fmt_hour_ranges(hours: frozenset[int]) -> Markup:
    """Collapse a set of allowed hours into 'HH:00–HH:00' range strings."""
    if len(hours) == 24:
        return "unrestricted"
    sorted_hours = sorted(hours)
    ranges: list[str] = []
    start = end = sorted_hours[0]
    for h in sorted_hours[1:]:
        if h == end + 1:
            end = h
        else:
            ranges.append(f"{start:02d}:00–{end + 1:02d}:00")
            start = end = h
    ranges.append(f"{start:02d}:00–{end + 1:02d}:00")
    return ", ".join(ranges)


def fmt_advanced_rules(retention: ProtectionRetentionPolicy) -> list[Markup]:
    """Return individual rule lines for KEEP_ADVANCED retention in detail view."""
    r = retention
    lines: list[str] = []
    if r.days:
        lines.append(f"Keep all versions for {fmt_count(r.days, 'day')}")
    if r.gfs:
        if r.gfs.daily_versions:
            lines.append(f"Keep the latest version of the day for {fmt_count(r.gfs.daily_versions, 'day')}")
        if r.gfs.weekly_versions:
            lines.append(f"Keep the latest version of the week for {fmt_count(r.gfs.weekly_versions, 'week')}")
        if r.gfs.monthly_versions:
            lines.append(f"Keep the latest version of the month for {fmt_count(r.gfs.monthly_versions, 'month')}")
        if r.gfs.yearly_versions:
            lines.append(f"Keep the latest version of the year for {fmt_count(r.gfs.yearly_versions, 'year')}")
    if r.versions:
        lines.append(f"Number of latest versions to keep: {r.versions}")
    return lines


def print_retention_detail(console: Console, label: Markup, retention: ProtectionRetentionPolicy) -> None:
    """Print a retention field in the get detail view, with multi-line output for KEEP_ADVANCED."""
    if retention.retention_type == RetentionType.KEEP_ADVANCED:
        console.print(f"  {label}")
        for rule in fmt_advanced_rules(retention):
            console.print(f"    {rule}")
    else:
        console.print(f"  {label} {fmt_retention(retention)}")


def print_backup_window(console: Console, window: MachineBackupWindow) -> None:
    """Print the plan backup window section: per-weekday allowed hour ranges."""
    if not window.enabled:
        console.print("  Backup Window:    No restriction")
        return
    console.print("  Backup Window:")
    for day in _WEEKDAY_DISPLAY_ORDER:
        hours = window.allowed_hours.get(day, frozenset())
        value = fmt_hour_ranges(hours) if hours else "blocked"
        console.print(f"    {_WEEKDAY_LABELS[day]}  {value}")


_WORKLOAD_LABEL_WIDTH = 16
_WORKLOAD_ID_FIELDS: tuple[Field[Workload], ...] = (
    Field("ID", markup=lambda wl: esc(wl.workload_id)),
    Field("Namespace", markup=lambda wl: esc(wl.namespace)),
)
_WORKLOAD_STATUS_FIELDS: tuple[Field[Workload], ...] = (
    Field("Status", markup=fmt_workload_status, shown=lambda wl: not wl.is_retired),
)
_WORKLOAD_BACKUP_FIELDS: tuple[Field[Workload], ...] = (
    Field("Plan", markup=lambda wl: esc(wl.plan.name)),
    Field("Plan ID", markup=lambda wl: esc(wl.plan.plan_id)),
    Field("Last Backup", lambda wl: fmt_datetime(wl.last_backup_at)),
    Field("Protected Size", lambda wl: fmt_bytes(wl.protected_data_bytes)),
    Field(
        "Copy Size", lambda wl: fmt_bytes(wl.backup_copy_data_bytes), shown=lambda wl: bool(wl.backup_copy_data_bytes),
    ),
    Field("Backup Server", markup=lambda wl: esc(fmt_backup_server(wl))),
    Field("Copy Dest", markup=lambda wl: esc(fmt_backup_copy(wl))),
)


def print_workload_detail(
    console: Console,
    wl: Workload,
    *,
    type_label: Markup,
    info_rows: Sequence[tuple[Markup, Markup]] = (),
    status_rows: Sequence[tuple[Markup, Markup]] = (),
) -> None:
    """Render the workload detail view shared by the machine, m365, and gws get commands.

    Every row is Rich markup.

    Args:
        type_label:  Value of the ``Type:`` row (e.g. "Machine / PC/Mac").
        info_rows:   Extra (label, value) rows appended to the Workload Information block.
        status_rows: Extra (label, value) rows inserted after the Status row in the
                     Backup Status block.
    """
    console.print(f"Workload: [bold]{esc(wl.name)}[/bold]")
    console.print("[bold]── Workload Information[/bold]")
    print_rows(
        console, [*field_rows(_WORKLOAD_ID_FIELDS, wl), ("Type", type_label), *info_rows],
        width=_WORKLOAD_LABEL_WIDTH, indent=2,
    )
    console.print()
    console.print("[bold]── Backup Status[/bold]")
    print_rows(
        console,
        [*field_rows(_WORKLOAD_STATUS_FIELDS, wl), *status_rows, *field_rows(_WORKLOAD_BACKUP_FIELDS, wl)],
        width=_WORKLOAD_LABEL_WIDTH, indent=2,
    )
