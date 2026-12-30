"""The columns of every listing, and the functions that make its CSV rows from them.

The order of the entries is that of the table's columns and of the CSV keys. Where the two differ,
the table has a `Column` without ``csv``, and the CSV output one with None as its header.
"""
from __future__ import annotations

from synology_apm.cli._console import Markup, esc
from synology_apm.cli._display import (
    fmt_activity_log_type,
    fmt_backup_activity_status,
    fmt_backup_copy,
    fmt_backup_server,
    fmt_bytes,
    fmt_category,
    fmt_copy_status,
    fmt_count,
    fmt_datetime,
    fmt_datetime_iso,
    fmt_duration,
    fmt_encryption_enabled,
    fmt_export_status,
    fmt_gws_info,
    fmt_hypervisor_type,
    fmt_location_info,
    fmt_location_name,
    fmt_m365_info,
    fmt_machine_workload_type,
    fmt_remote_storage_status,
    fmt_remote_storage_type,
    fmt_remote_storage_usage,
    fmt_restore_activity_status,
    fmt_restore_type,
    fmt_retention,
    fmt_schedule_frequency,
    fmt_schedule_label,
    fmt_server_log_level,
    fmt_server_status,
    fmt_storage_usage,
    fmt_verify_status,
    fmt_version_copy_status,
    fmt_version_status,
    fmt_workload_status,
)
from synology_apm.cli._render import Column, csv_row_function
from synology_apm.cli._validate import saas_application_id
from synology_apm.sdk import (
    Activity,
    APMActivityLog,
    BackupActivity,
    BackupServer,
    BackupServerRole,
    ConnectionLog,
    DriveLog,
    GWSDomainInfo,
    GWSWorkload,
    Hypervisor,
    M365ExportActivity,
    M365TenantInfo,
    M365Workload,
    MachineWorkload,
    ProtectionPlan,
    ProtectionPlanPolicy,
    ProtectionRetentionPolicy,
    RemoteStorage,
    RestoreActivity,
    RetirementPlan,
    RetirementRetentionPolicy,
    SystemLog,
    TieringPlan,
    TieringStatus,
    VersionCopyStatus,
    Workload,
    WorkloadVersion,
)

# ── Workloads ─────────────────────────────────────────────────────────────

_WORKLOAD_NAME: Column[Workload] = Column(
    "Name", lambda wl: wl.name, {"min_width": 16}, csv=("name", lambda wl: wl.name),
)
_WORKLOAD_STATUS: Column[Workload] = Column(
    "Status", markup=fmt_workload_status, options={"min_width": 12}, csv=("status", lambda wl: wl.status.value),
)
_WORKLOAD_BACKUP: tuple[Column[Workload], ...] = (
    Column(
        "Last Backup", lambda wl: fmt_datetime(wl.last_backup_at), {"min_width": 19},
        csv=("last_backup_at", lambda wl: fmt_datetime_iso(wl.last_backup_at)),
    ),
    Column(
        "Protected Size", lambda wl: fmt_bytes(wl.protected_data_bytes), {"min_width": 14},
        csv=("protected_data_bytes", lambda wl: wl.protected_data_bytes),
    ),
    Column(
        "Copy Size", lambda wl: fmt_bytes(wl.backup_copy_data_bytes or None), {"min_width": 9},
        csv=("backup_copy_data_bytes", lambda wl: wl.backup_copy_data_bytes),
    ),
    Column("Protection Plan", lambda wl: wl.plan.name, {"min_width": 14}, csv=("plan_name", lambda wl: wl.plan.name)),
    Column(None, csv=("plan_id", lambda wl: wl.plan.plan_id)),
)
_WORKLOAD_COPY: tuple[Column[Workload], ...] = (
    Column(
        "Copy Destination", fmt_backup_copy, {"min_width": 16},
        csv=(
            "copy_destination_name",
            lambda wl: wl.backup_copy_destination.name if wl.backup_copy_destination else None,
        ),
    ),
    Column(None, csv=(
        "copy_destination_vault", lambda wl: wl.backup_copy_destination.vault if wl.backup_copy_destination else None,
    )),
)
_WORKLOAD_IDS: tuple[Column[Workload], ...] = (
    Column(
        "Workload ID", lambda wl: wl.workload_id, {"min_width": 36}, verbose_only=True,
        csv=("workload_id", lambda wl: wl.workload_id),
    ),
    Column(
        "Namespace", lambda wl: wl.namespace, {"min_width": 36}, verbose_only=True,
        csv=("namespace", lambda wl: wl.namespace),
    ),
    Column("Plan ID", lambda wl: wl.plan.plan_id, {"min_width": 36}, verbose_only=True),
)


def _backup_server(min_width: int) -> Column[Workload]:
    return Column(
        "Backup Server", fmt_backup_server, {"min_width": min_width},
        csv=("backup_server_name", lambda wl: wl.backup_server.name if wl.backup_server else None),
    )


MACHINE_WORKLOAD_COLUMNS: tuple[Column[MachineWorkload], ...] = (
    _WORKLOAD_NAME,
    Column(
        "Type", fmt_machine_workload_type, {"min_width": 15}, csv=("workload_type", lambda wl: wl.workload_type.value),
    ),
    _WORKLOAD_STATUS,
    Column(
        "Verification", markup=lambda wl: fmt_verify_status(wl.verify_status), options={"min_width": 12},
        csv=("verify_status", lambda wl: wl.verify_status.value if wl.verify_status else None),
    ),
    *_WORKLOAD_BACKUP,
    _backup_server(14),
    *_WORKLOAD_COPY,
    Column(
        "IP Address", lambda wl: wl.ip_address, {"min_width": 14}, verbose_only=True,
        csv=("ip_address", lambda wl: wl.ip_address),
    ),
    *_WORKLOAD_IDS,
)
workload_to_csv_row = csv_row_function(MACHINE_WORKLOAD_COLUMNS)


def m365_workload_columns(info_header: str) -> tuple[Column[M365Workload], ...]:
    """The columns of one M365 service, whose info column has a header of its own."""
    return (
        _WORKLOAD_NAME,
        Column(
            esc(info_header), fmt_m365_info, {"min_width": 20},
            csv=("info_label", lambda wl: wl.info.label if wl.info else None),
        ),
        _WORKLOAD_STATUS,
        *_WORKLOAD_BACKUP,
        _backup_server(12),
        *_WORKLOAD_COPY,
        *_WORKLOAD_IDS,
    )


m365_workload_to_csv_row = csv_row_function(m365_workload_columns("Info"))


def gws_workload_columns(info_header: str) -> tuple[Column[GWSWorkload], ...]:
    """The columns of one GWS service, whose info column has a header of its own."""
    return (
        _WORKLOAD_NAME,
        Column(
            esc(info_header), fmt_gws_info, {"min_width": 20},
            csv=("info_label", lambda wl: wl.info.label if wl.info else None),
        ),
        _WORKLOAD_STATUS,
        *_WORKLOAD_BACKUP,
        _backup_server(12),
        *_WORKLOAD_COPY,
        Column(None, csv=("backup_user", lambda wl: wl.backup_user)),
        *_WORKLOAD_IDS,
    )


gws_workload_to_csv_row = csv_row_function(gws_workload_columns("Info"))


# ── Versions ──────────────────────────────────────────────────────────────

VERSION_COLUMNS: tuple[Column[WorkloadVersion], ...] = (
    Column(None, csv=("version_id", lambda v: v.version_id)),
    Column(
        "Created", lambda v: fmt_datetime(v.created_at), {"min_width": 19},
        csv=("created_at", lambda v: fmt_datetime_iso(v.created_at)),
    ),
    Column(
        "Status", markup=lambda v: fmt_version_status(v.status), options={"min_width": 12},
        csv=("status", lambda v: v.status.value),
    ),
    Column(
        "Locked", markup=lambda v: "🔒" if v.locked else "", options={"min_width": 6},
        csv=("locked", lambda v: v.locked),
    ),
    Column("Verification", markup=lambda v: fmt_verify_status(v.verify_status), options={"min_width": 12}),
    Column(
        "Changed Size", lambda v: fmt_bytes(v.changed_size_bytes), {"min_width": 12},
        csv=("changed_size_bytes", lambda v: v.changed_size_bytes),
    ),
    Column(None, csv=("verify_status", lambda v: v.verify_status.value if v.verify_status else None)),
    Column(
        "Copy Status", markup=lambda v: fmt_version_copy_status(v.copy_status), options={"min_width": 16},
        csv=("copy_status", lambda v: v.copy_status.value if v.copy_status else None),
    ),
    Column(
        "Locations", lambda v: ", ".join(fmt_location_name(loc) for loc in v.locations), {"min_width": 16},
        csv=("location_count", lambda v: len(v.locations)),
    ),
    Column("Version ID", lambda v: v.version_id, {"min_width": 36}),
)
version_to_csv_row = csv_row_function(VERSION_COLUMNS)

M365_EXPORT_COLUMNS: tuple[Column[M365ExportActivity], ...] = (
    Column("Item", lambda a: a.source_name, {"min_width": 24}, csv=("item", lambda a: a.source_name)),
    Column(
        "Version", lambda a: fmt_datetime(a.version_timestamp), {"min_width": 19},
        csv=("version_timestamp", lambda a: fmt_datetime_iso(a.version_timestamp)),
    ),
    Column(
        "Status", markup=lambda a: fmt_export_status(a.status), options={"min_width": 20},
        csv=("status", lambda a: a.status.value),
    ),
    Column(
        "Started", lambda a: fmt_datetime(a.started_at), {"min_width": 19},
        csv=("started_at", lambda a: fmt_datetime_iso(a.started_at)),
    ),
    Column(
        "Finished", lambda a: fmt_datetime(a.finished_at), {"min_width": 19},
        csv=("finished_at", lambda a: fmt_datetime_iso(a.finished_at)),
    ),
    Column("Activity ID", lambda a: a.activity_id, {"min_width": 36}, csv=("activity_id", lambda a: a.activity_id)),
)
m365_export_activity_to_csv_row = csv_row_function(M365_EXPORT_COLUMNS)

# ── Activities ────────────────────────────────────────────────────────────

_ACTIVITY_NAME: Column[Activity] = Column(
    "Workload", lambda a: a.workload_name, {"min_width": 20}, csv=("workload_name", lambda a: a.workload_name),
)
_ACTIVITY_TIMES: tuple[Column[Activity], ...] = (
    Column(
        "Started", lambda a: fmt_datetime(a.started_at), {"min_width": 19},
        csv=("started_at", lambda a: fmt_datetime_iso(a.started_at)),
    ),
    Column(
        "Duration", lambda a: fmt_duration(a.duration_seconds), {"width": 10},
        csv=("duration_seconds", lambda a: a.duration_seconds),
    ),
)
_ACTIVITY_DETAILS: tuple[Column[Activity], ...] = (
    Column("Activity ID", lambda a: a.activity_id, {"min_width": 36}, csv=("activity_id", lambda a: a.activity_id)),
    Column(
        "Transferred", lambda a: fmt_bytes(a.data_transferred_bytes), {"width": 12}, verbose_only=True,
        csv=("data_transferred_bytes", lambda a: a.data_transferred_bytes),
    ),
    Column(
        "Workload ID", lambda a: a.workload_id, {"min_width": 36}, verbose_only=True,
        csv=("workload_id", lambda a: a.workload_id),
    ),
    Column(
        "Workload Namespace", lambda a: a.workload_namespace, {"min_width": 20}, verbose_only=True,
        csv=("workload_namespace", lambda a: a.workload_namespace),
    ),
)

BACKUP_ACTIVITY_COLUMNS: tuple[Column[BackupActivity], ...] = (
    _ACTIVITY_NAME,
    Column(
        "Status", markup=fmt_backup_activity_status, options={"min_width": 20},
        csv=("status", lambda a: a.status.value),
    ),
    Column(
        "Verification", markup=lambda a: fmt_verify_status(a.verify_status), options={"min_width": 12},
        csv=("verify_status", lambda a: a.verify_status.value if a.verify_status else None),
    ),
    *_ACTIVITY_TIMES,
    *_ACTIVITY_DETAILS,
)
backup_activity_to_csv_row = csv_row_function(BACKUP_ACTIVITY_COLUMNS)

RESTORE_ACTIVITY_COLUMNS: tuple[Column[RestoreActivity], ...] = (
    _ACTIVITY_NAME,
    Column(
        "Restore Type", lambda a: fmt_restore_type(a.restore_type), {"min_width": 18},
        csv=("restore_type", lambda a: a.restore_type.value if a.restore_type else None),
    ),
    Column(
        "Status", markup=fmt_restore_activity_status, options={"min_width": 20},
        csv=("status", lambda a: a.status.value),
    ),
    *_ACTIVITY_TIMES,
    Column("Operator", lambda a: a.operator, {"min_width": 12}, csv=("operator", lambda a: a.operator)),
    *_ACTIVITY_DETAILS,
)
restore_activity_to_csv_row = csv_row_function(RESTORE_ACTIVITY_COLUMNS)


# ── Plans ─────────────────────────────────────────────────────────────────

def _tiering_status(status: TieringStatus | None) -> Markup:
    if status is None or status.status == VersionCopyStatus.NOT_ENABLED:
        return "-"
    return fmt_copy_status(status)


def _policy(plan: ProtectionPlan) -> ProtectionPlanPolicy:
    # always populated for plans fetched via the plans/machine.plans/m365.plans collection
    assert plan.policy is not None
    return plan.policy


def _workload_count(plan: ProtectionPlan) -> int:
    # populated like the policy
    assert plan.workload_count is not None
    return plan.workload_count


def _copy_retention(plan: ProtectionPlan) -> ProtectionRetentionPolicy | None:
    return plan.backup_copy_policy.retention if plan.backup_copy_policy else None


def _copy_retention_label(plan: ProtectionPlan) -> Markup:
    retention = _copy_retention(plan)
    return fmt_retention(retention) if retention else "-"


def _copy_schedule_label(plan: ProtectionPlan) -> Markup | None:
    return fmt_schedule_frequency(plan.backup_copy_policy.schedule.frequency) if plan.backup_copy_policy else None


PROTECTION_PLAN_COLUMNS: tuple[Column[ProtectionPlan], ...] = (
    Column(None, csv=("plan_id", lambda p: p.plan_id)),
    Column("Name", lambda p: p.name, {"min_width": 20}, csv=("name", lambda p: p.name)),
    Column("Type", lambda p: fmt_category(p.category), {"width": 8}, csv=("category", lambda p: p.category.value)),
    Column(
        "Description", lambda p: p.description, {"min_width": 20}, verbose_only=True,
        csv=("description", lambda p: p.description),
    ),
    Column(
        "Immutable", lambda p: "Yes" if p.is_immutable else "No", {"width": 9},
        csv=("is_immutable", lambda p: p.is_immutable),
    ),
    Column(
        "Retention", markup=lambda p: fmt_retention(_policy(p).retention), options={"min_width": 15},
        csv=("retention_type", lambda p: _policy(p).retention.retention_type.value),
    ),
    Column(None, csv=("retention_days", lambda p: _policy(p).retention.days)),
    Column(None, csv=("retention_versions", lambda p: _policy(p).retention.versions)),
    Column(
        "Schedule", lambda p: fmt_schedule_label(_policy(p)), {"min_width": 14},
        csv=("schedule_label", lambda p: fmt_schedule_label(_policy(p))),
    ),
    Column(
        "Copy Destination",
        lambda p: fmt_location_info(p.backup_copy_policy.destination) if p.backup_copy_policy else None,
        {"min_width": 16},
        csv=(
            "copy_destination_name", lambda p: p.backup_copy_policy.destination.name if p.backup_copy_policy else None,
        ),
    ),
    Column(None, csv=(
        "copy_destination_vault", lambda p: p.backup_copy_policy.destination.vault if p.backup_copy_policy else None,
    )),
    Column(
        "Copy Retention", markup=_copy_retention_label, options={"min_width": 15},
        csv=("copy_retention_type", lambda p: r.retention_type.value if (r := _copy_retention(p)) else None),
    ),
    Column(None, csv=("copy_retention_days", lambda p: r.days if (r := _copy_retention(p)) else None)),
    Column(None, csv=("copy_retention_versions", lambda p: r.versions if (r := _copy_retention(p)) else None)),
    Column("Copy Schedule", _copy_schedule_label, {"min_width": 12}, csv=("copy_schedule_label", _copy_schedule_label)),
    Column(
        "Copy Status", markup=lambda p: fmt_copy_status(p.backup_copy_status), options={"min_width": 16},
        csv=("copy_status", lambda p: p.backup_copy_status.status.value if p.backup_copy_status else None),
    ),
    Column(None, csv=("workload_count", _workload_count)),
    Column(
        "✓", lambda p: str(p.successful_workload_count), {"width": 4},
        csv=("successful_workload_count", lambda p: p.successful_workload_count),
    ),
    Column(
        "✗", lambda p: str(p.unsuccessful_workload_count), {"width": 4},
        csv=("unsuccessful_workload_count", lambda p: p.unsuccessful_workload_count),
    ),
    Column("Plan ID", lambda p: p.plan_id, {"min_width": 36}, verbose_only=True),
)
protection_plan_to_csv_row = csv_row_function(PROTECTION_PLAN_COLUMNS)


def retirement_retention(plan: RetirementPlan) -> RetirementRetentionPolicy:
    """The retention of a plan fetched via the retirement_plans collection."""
    # always populated for those plans
    assert plan.retention is not None
    assert plan.workload_count is not None
    return plan.retention


RETIREMENT_PLAN_COLUMNS: tuple[Column[RetirementPlan], ...] = (
    Column(None, csv=("plan_id", lambda p: p.plan_id)),
    Column("Name", lambda p: p.name, {"min_width": 20}, csv=("name", lambda p: p.name)),
    Column("Description", lambda p: p.description, {"min_width": 16}, csv=("description", lambda p: p.description)),
    Column(
        "Version Retention (Days)",
        lambda p: str(days) if (days := retirement_retention(p).days) is not None else None,
        {"min_width": 10},
        csv=("retention_days", lambda p: retirement_retention(p).days),
    ),
    Column(
        "Keep Latest Version", lambda p: "Yes" if retirement_retention(p).keep_latest_version else "No",
        {"min_width": 8},
        csv=("retention_keep_latest", lambda p: retirement_retention(p).keep_latest_version),
    ),
    Column(
        "Included Workloads", lambda p: str(p.workload_count), {"width": 10},
        csv=("workload_count", lambda p: p.workload_count),
    ),
    Column("Plan ID", lambda p: p.plan_id, {"min_width": 36}, verbose_only=True),
)
retirement_plan_to_csv_row = csv_row_function(RETIREMENT_PLAN_COLUMNS)


def _daily_check_time(plan: TieringPlan) -> Markup:
    return f"{plan.daily_check_time.hour:02d}:{plan.daily_check_time.minute:02d}"


TIERING_PLAN_COLUMNS: tuple[Column[TieringPlan], ...] = (
    Column(None, csv=("plan_id", lambda p: p.plan_id)),
    Column("Name", lambda p: p.name, {"min_width": 20}, csv=("name", lambda p: p.name)),
    Column("Description", lambda p: p.description, {"min_width": 16}, csv=("description", lambda p: p.description)),
    Column(
        "Tier After", markup=lambda p: fmt_count(p.tiering_after_days, "day"), options={"width": 12},
        csv=("tiering_after_days", lambda p: p.tiering_after_days),
    ),
    Column(None, csv=("daily_check_time", _daily_check_time)),
    Column(
        "Destination", lambda p: fmt_location_info(p.destination) if p.destination else None, {"min_width": 16},
        csv=("destination_name", lambda p: p.destination.name if p.destination else None),
    ),
    Column(None, csv=("destination_vault", lambda p: p.destination.vault if p.destination else None)),
    Column("Daily Check Time", _daily_check_time, {"width": 17}),
    Column(
        "Included Servers", lambda p: str(p.server_count), {"width": 10},
        csv=("server_count", lambda p: p.server_count),
    ),
    Column(
        "Tiering Status", markup=lambda p: _tiering_status(p.tiering_status), options={"min_width": 16},
        csv=("tiering_status", lambda p: p.tiering_status.status.value if p.tiering_status else None),
    ),
    Column("Plan ID", lambda p: p.plan_id, {"min_width": 36}, verbose_only=True),
)
tiering_plan_to_csv_row = csv_row_function(TIERING_PLAN_COLUMNS)


# ── Infrastructure ────────────────────────────────────────────────────────

def _server_name(server: BackupServer) -> Markup:
    if server.role == BackupServerRole.PRIMARY:
        return f"{esc(server.name)} [green dim](Primary)[/green dim]"
    if server.role == BackupServerRole.SECONDARY:
        return f"{esc(server.name)} [cyan dim](Secondary)[/cyan dim]"
    return esc(server.name) or "-"


def _server_usage(server: BackupServer) -> Markup:
    return fmt_storage_usage(
        fmt_bytes(server.storage_used_bytes), fmt_bytes(server.storage_total_bytes),
        server.storage_usage_pct if server.storage_total_bytes is not None else None,
    )


BACKUP_SERVER_COLUMNS: tuple[Column[BackupServer], ...] = (
    Column("Name", markup=_server_name, options={"min_width": 20}, csv=("name", lambda s: s.name)),
    Column("Serial Number", lambda s: s.serial, {"min_width": 12}, csv=("serial", lambda s: s.serial)),
    Column("IP Address", lambda s: s.hostname, {"min_width": 14}, csv=("hostname", lambda s: s.hostname)),
    Column("Model", lambda s: s.model, {"min_width": 8}, csv=("model", lambda s: s.model)),
    Column(
        "System Version", lambda s: "Updating..." if s.is_updating else s.system_version, {"min_width": 16},
        csv=("system_version", lambda s: s.system_version),
    ),
    Column(
        "Status", markup=lambda s: fmt_server_status(s.status), options={"min_width": 14, "no_wrap": True},
        csv=("status", lambda s: s.status.value),
    ),
    Column(
        "Usage", markup=_server_usage, options={"min_width": 26},
        csv=("storage_used_bytes", lambda s: s.storage_used_bytes),
    ),
    Column(None, csv=("storage_total_bytes", lambda s: s.storage_total_bytes)),
    Column(
        "Tiering Plan", lambda s: s.tiering_plan_name, {"min_width": 16},
        csv=("tiering_plan_name", lambda s: s.tiering_plan_name),
    ),
    Column(
        "Tiering Status", markup=lambda s: _tiering_status(s.tiering_status), options={"min_width": 16},
        csv=("tiering_status", lambda s: s.tiering_status.status.value if s.tiering_status else None),
    ),
    Column(
        "Description", lambda s: s.description, {"min_width": 16}, verbose_only=True,
        csv=("description", lambda s: s.description),
    ),
    Column(
        "Server ID", lambda s: s.backup_server_id, {"min_width": 36}, verbose_only=True,
        csv=("backup_server_id", lambda s: s.backup_server_id),
    ),
    Column(
        "Namespace", lambda s: s.namespace, {"min_width": 36}, verbose_only=True,
        csv=("namespace", lambda s: s.namespace),
    ),
)
server_to_csv_row = csv_row_function(BACKUP_SERVER_COLUMNS)

# The CSV output of this listing has the keys of RemoteStorage.to_dict().
REMOTE_STORAGE_COLUMNS: tuple[Column[RemoteStorage], ...] = (
    Column("Name", lambda s: s.name, {"min_width": 12}),
    Column("Endpoint", lambda s: s.endpoint, {"min_width": 16}),
    Column("Type", lambda s: fmt_remote_storage_type(s.storage_type, s.device_model), {"min_width": 20}),
    Column(
        "Client-Side Encryption", markup=lambda s: fmt_encryption_enabled(s.encryption_enabled),
        options={"min_width": 22, "no_wrap": True},
    ),
    Column(
        "Status", markup=lambda s: fmt_remote_storage_status(s.status), options={"min_width": 22, "no_wrap": True},
    ),
    Column("Usage", lambda s: fmt_remote_storage_usage(s.used_bytes, s.remaining_bytes), {"min_width": 16}),
    Column("Remote Storage ID", lambda s: s.storage_id, {"min_width": 36}, verbose_only=True),
)

HYPERVISOR_COLUMNS: tuple[Column[Hypervisor], ...] = (
    Column("Hostname", lambda h: h.hostname, {"min_width": 16}, csv=("hostname", lambda h: h.hostname)),
    Column("Address", lambda h: h.address, {"min_width": 14}, csv=("address", lambda h: h.address)),
    Column(
        "Type", markup=lambda h: fmt_hypervisor_type(h.host_type), options={"min_width": 28},
        csv=("host_type", lambda h: h.host_type.value),
    ),
    Column("Account", lambda h: h.account, {"min_width": 10}, csv=("account", lambda h: h.account)),
    Column("Description", lambda h: h.description, {"min_width": 12}, csv=("description", lambda h: h.description)),
    Column(
        "Hypervisor ID", lambda h: h.hypervisor_id, {"min_width": 36}, verbose_only=True,
        csv=("hypervisor_id", lambda h: h.hypervisor_id),
    ),
)
hypervisor_to_csv_row = csv_row_function(HYPERVISOR_COLUMNS)

# ── SaaS applications ─────────────────────────────────────────────────────

# Both categories have the same columns; one that does not apply to the category is empty.
SAAS_APPLICATION_COLUMNS: tuple[Column[M365TenantInfo | GWSDomainInfo], ...] = (
    Column(None, csv=("name", lambda a: a.name)),
    Column(
        "Category", lambda a: a.category.value.upper(), {"width": 10}, csv=("category", lambda a: a.category.value),
    ),
    Column("Name", lambda a: a.name, {"min_width": 20}),
    Column(None, csv=("protected_data_bytes", lambda a: a.protected_data_bytes)),
    Column(None, csv=("tenant_id", lambda a: a.tenant_id if isinstance(a, M365TenantInfo) else None)),
    Column("Tenant / Domain", lambda a: a.domain, {"min_width": 26}, csv=("domain", lambda a: a.domain)),
    Column("Protected Size", lambda a: fmt_bytes(a.protected_data_bytes), {"width": 14}),
    Column("ID", saas_application_id, {"min_width": 36}),
    Column(
        "Domain Admin", lambda a: a.domain_admin if isinstance(a, GWSDomainInfo) else None, {"min_width": 26},
        verbose_only=True, csv=("domain_admin", lambda a: a.domain_admin if isinstance(a, GWSDomainInfo) else None),
    ),
)
saas_application_to_csv_row = csv_row_function(SAAS_APPLICATION_COLUMNS)


# ── Server logs ───────────────────────────────────────────────────────────

_Log = APMActivityLog | DriveLog | ConnectionLog | SystemLog

_LOG_LEVEL: Column[_Log] = Column(
    "Level", markup=lambda e: fmt_server_log_level(e.level), options={"width": 11, "no_wrap": True},
    csv=("level", lambda e: e.level.value),
)
_LOG_TIME: Column[_Log] = Column(
    "Time", lambda e: fmt_datetime(e.timestamp), {"width": 19, "no_wrap": True},
    csv=("timestamp", lambda e: fmt_datetime_iso(e.timestamp)),
)
_LOG_USER: Column[APMActivityLog | ConnectionLog | SystemLog] = Column(
    "User", lambda e: e.username, {"min_width": 8, "no_wrap": True}, csv=("username", lambda e: e.username),
)
_LOG_EVENT: Column[_Log] = Column(
    "Event", lambda e: e.description, {"ratio": 1}, csv=("description", lambda e: e.description),
)

ACTIVITY_LOG_COLUMNS: tuple[Column[APMActivityLog], ...] = (
    _LOG_LEVEL,
    Column(
        "Type", lambda e: fmt_activity_log_type(e.log_type), {"width": 17, "no_wrap": True},
        csv=("type", lambda e: e.log_type.value if e.log_type else None),
    ),
    _LOG_TIME,
    _LOG_USER,
    _LOG_EVENT,
)
activity_log_to_csv_row = csv_row_function(ACTIVITY_LOG_COLUMNS)

DRIVE_LOG_COLUMNS: tuple[Column[DriveLog], ...] = (
    _LOG_LEVEL,
    _LOG_TIME,
    Column("Model", lambda e: e.model, {"min_width": 10, "no_wrap": True}, csv=("model", lambda e: e.model)),
    Column("Serial Number", lambda e: e.serial, {"min_width": 12, "no_wrap": True}, csv=("serial", lambda e: e.serial)),
    Column(
        "Server Name", lambda e: e.server_name, {"min_width": 10, "no_wrap": True},
        csv=("server_name", lambda e: e.server_name),
    ),
    Column("Location", lambda e: e.location, {"min_width": 8, "no_wrap": True}, csv=("location", lambda e: e.location)),
    _LOG_EVENT,
)
drive_log_to_csv_row = csv_row_function(DRIVE_LOG_COLUMNS)

USER_EVENT_LOG_COLUMNS: tuple[Column[ConnectionLog | SystemLog], ...] = (_LOG_LEVEL, _LOG_TIME, _LOG_USER, _LOG_EVENT)
"""The columns of the connection log and of the system log."""
user_event_log_to_csv_row = csv_row_function(USER_EVENT_LOG_COLUMNS)
