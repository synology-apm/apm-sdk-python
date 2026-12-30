"""What the CLI shows for each member of an SDK enum: every enum → display-string table.

The strings are final and may hold Rich markup. A table has a string for every member of its enum;
``test_display.py`` finds the tables by itself and holds the exceptions with their reasons.
"""
from __future__ import annotations

from synology_apm.sdk import (
    APMActivityLogType,
    BackupActivityStatus,
    BackupScope,
    CopyReason,
    FileServerType,
    GWSWorkloadType,
    HypervisorType,
    LogLevel,
    M365ExportStatus,
    M365WorkloadType,
    MachineOsType,
    MachineTaskScope,
    MachineWorkloadType,
    RemoteStorageStatus,
    RemoteStorageType,
    RestoreActivityStatus,
    RestoreType,
    SandboxAdapterModel,
    SandboxDiskController,
    SandboxMachineType,
    SandboxVideoCard,
    ScheduleFrequency,
    ServerStatus,
    VerifyStatus,
    VersionCopyStatus,
    VersionStatus,
    WeekDay,
    WorkloadCategory,
    WorkloadStatType,
    WorkloadStatus,
)

BACKUP_SCOPE_LABELS: dict[BackupScope, str] = {
    BackupScope.ENTIRE_DEVICE_WITH_EXT_DRIVES: "Entire Device with External Drives",
    BackupScope.ENTIRE_DEVICE:                 "Entire Device",
    BackupScope.VOLUME:                        "Volume",
    BackupScope.FILE:                          "File / Folder",
}

_VERSION_STATUS_DISPLAY: dict[VersionStatus, str] = {
    VersionStatus.SUCCESS:       "[green]✓ Success[/green]",
    VersionStatus.FAILED:        "[red]✗ Failed[/red]",
    VersionStatus.PARTIAL:       "[yellow]⚠ Partial[/yellow]",
    VersionStatus.BACKING_UP:    "[blue]⠸ Backing up[/blue]",
    VersionStatus.CANCELED:      "[bright_black]⊘ Canceled[/bright_black]",
    VersionStatus.PAUSED:        "[bright_black]‖ Paused[/bright_black]",
    VersionStatus.DELETING:      "[bright_black]Deleting[/bright_black]",
    VersionStatus.DELETE_FAILED: "[red]Delete Failed[/red]",
    VersionStatus.NO_BACKUPS:    "-",
}

_VERIFY_STATUS_DISPLAY: dict[VerifyStatus, str] = {
    VerifyStatus.SUCCESS:       "[green]✓ Success[/green]",
    VerifyStatus.FAILED:        "[red]✗ Failed[/red]",
    VerifyStatus.PARTIAL:       "[yellow]⚠ Partial[/yellow]",
    VerifyStatus.CANCELED:      "[bright_black]⊘ Canceled[/bright_black]",
    VerifyStatus.VERIFYING:     "[blue]⠸ Verifying[/blue]",
    VerifyStatus.WAITING:       "[blue]⠸ Waiting[/blue]",
    VerifyStatus.NOT_SUPPORTED: "[bright_black]Unable to perform[/bright_black]",
    VerifyStatus.NOT_ENABLED:   "[bright_black]Not enabled[/bright_black]",
}

_VERSION_COPY_STATUS_DISPLAY: dict[VersionCopyStatus, str] = {
    VersionCopyStatus.COMPLETED:   "[green]Completed[/green]",
    VersionCopyStatus.NOT_ENABLED: "[bright_black]Not enabled[/bright_black]",
    VersionCopyStatus.WAITING:     "[blue]⠸ Waiting[/blue]",
    VersionCopyStatus.SCHEDULED:   "[blue]⠸ Waiting for schedule[/blue]",
    VersionCopyStatus.IN_PROGRESS: "[blue]⠸ Copying[/blue]",
    VersionCopyStatus.SKIPPED:     "[yellow]⊘ Skipped[/yellow]",
    VersionCopyStatus.RETRY:       "[yellow]⠸ Waiting for retry[/yellow]",
    VersionCopyStatus.FAILED:      "[red]✗ Unable to perform[/red]",
}

_WORKLOAD_STATUS_DISPLAY: dict[WorkloadStatus, str] = {
    WorkloadStatus.QUEUING:   "[blue]⠸ Waiting for Backup[/blue]",
    WorkloadStatus.BACKING_UP: "[blue]⠸ Backing up[/blue]",
    WorkloadStatus.SUCCESS:   "[green]✓ Success[/green]",
    WorkloadStatus.FAILED:    "[red]✗ Failed[/red]",
    WorkloadStatus.PARTIAL:   "[yellow]⚠ Partial[/yellow]",
    WorkloadStatus.CANCELED:  "[bright_black]⊘ Canceled[/bright_black]",
    WorkloadStatus.DELETING:  "[bright_black]⟳ Deleting[/bright_black]",
    WorkloadStatus.RETIRED:   "[bright_black]— Retired[/bright_black]",
    WorkloadStatus.NO_BACKUPS: "[bright_black]— No Backups[/bright_black]",
}

_BACKUP_ACTIVITY_STATUS_DISPLAY: dict[BackupActivityStatus, str] = {
    BackupActivityStatus.QUEUING:   "[blue]⠸ Waiting for Backup[/blue]",
    BackupActivityStatus.BACKING_UP: "[blue]⠸ Backing up[/blue]",  # base; enriched at runtime (kept for set-coverage)
    BackupActivityStatus.CANCELING: "[yellow]⊗ Canceling[/yellow]",
    BackupActivityStatus.SUCCESS:   "[green]✓ Success[/green]",
    BackupActivityStatus.FAILED:    "[red]✗ Failed[/red]",
    BackupActivityStatus.PARTIAL:   "[yellow]⚠ Partial[/yellow]",
    BackupActivityStatus.CANCELED:  "[bright_black]⊘ Canceled[/bright_black]",
}

_RESTORE_ACTIVITY_STATUS_DISPLAY: dict[RestoreActivityStatus, str] = {
    RestoreActivityStatus.PREPARING:           "[blue]⠸ Preparing[/blue]",
    # base; enriched at runtime (kept for set-coverage)
    RestoreActivityStatus.RESTORING:           "[blue]⠸ Restoring[/blue]",
    RestoreActivityStatus.CANCELING:           "[yellow]⊗ Canceling[/yellow]",
    RestoreActivityStatus.SANDBOX_READY:       "[blue]● Ready[/blue]",
    RestoreActivityStatus.READY_FOR_MIGRATE:   "[blue]⠸ Ready to migrate[/blue]",
    RestoreActivityStatus.MIGRATE_VM_MANUALLY: "[yellow]⚠ Manual migration required[/yellow]",
    RestoreActivityStatus.MIGRATING:           "[blue]⠸ Migrating[/blue]",
    RestoreActivityStatus.SUCCESS:             "[green]✓ Success[/green]",
    RestoreActivityStatus.FAILED:              "[red]✗ Failed[/red]",
    RestoreActivityStatus.PARTIAL:             "[yellow]⚠ Partial[/yellow]",
    RestoreActivityStatus.CANCELED:            "[bright_black]⊘ Canceled[/bright_black]",
}

_LOG_LEVEL_DISPLAY: dict[LogLevel, str] = {
    LogLevel.INFO:    "[bright_black]INFO   [/bright_black]",
    LogLevel.WARNING: "[yellow]WARNING[/yellow]",
    LogLevel.ERROR:   "[red]ERROR  [/red]",
}

# Word-style LogLevel labels for the `log <kind> list` tables — intentionally
# distinct from the padded _LOG_LEVEL_DISPLAY style used by render_log_table's
# activity-log entries; do not merge the two.
_SERVER_LOG_LEVEL_DISPLAY: dict[LogLevel, str] = {
    LogLevel.INFO:    "Information",
    LogLevel.WARNING: "[yellow]Warning[/yellow]",
    LogLevel.ERROR:   "[red]Error[/red]",
}

_ACTIVITY_LOG_TYPE_DISPLAY: dict[APMActivityLogType, str] = {
    APMActivityLogType.PROTECTION:  "Data protection",
    APMActivityLogType.SYSTEM:      "System management",
    APMActivityLogType.DATA_ACCESS: "Data access",
}

_COPY_REASON_MESSAGES: dict[CopyReason, str] = {
    CopyReason.DESTINATION_DISCONNECTED: "Destination is disconnected.",
    CopyReason.VERSION_INCOMPATIBLE:     "Backup server version is incompatible.",
    CopyReason.DESTINATION_UPDATING:     "Destination is updating.",
    CopyReason.AUTH_FAILED:              "Authentication error occurred.",
    CopyReason.STORAGE_FULL:             "Storage is full.",
    CopyReason.QUOTA_EXCEEDED:           "Server count exceeds the limit, or there are connection issues.",
    CopyReason.INFRASTRUCTURE_ERROR:     (
        "Issue detected. The system will retry every 24 hours. "
        "This error status may persist for a while, even after the issue is resolved."
    ),
    CopyReason.VAULT_SETUP_ISSUE:        (
        "Improper vault setup. This may be caused by a missing shared folder or incorrect vault settings."
    ),
    CopyReason.DATA_CORRUPTED:           "Data on the destination is corrupted.",
    CopyReason.DESTINATION_MISSING:      "Destination is missing.",
    CopyReason.VOLUME_READONLY:          "Destination volume is read-only.",
    CopyReason.CERT_AUTH_FAILED:         "Certificate authentication failed.",
    CopyReason.NO_DESTINATION:           "Destination is not set.",
    CopyReason.SKIPPED_DB_OUTDATED:      (
        "The backup copy destination is running an outdated APM version. "
        "Update the system before performing backup copies."
    ),
    CopyReason.SKIPPED_NAS_ENCRYPTED:    (
        "The backup location is encrypted, preventing the execution of backup copies."
    ),
    CopyReason.SKIPPED_NAS_TO_EXTERNAL:  (
        "Backup data on a Synology NAS cannot be copied to remote storage."
    ),
    CopyReason.SKIPPED_SOURCE_EQ_DEST:   (
        "The backup copy destination is the same as the assigned backup server, "
        "so no backup copies will be created."
    ),
}

_SERVER_STATUS_DISPLAY: dict[ServerStatus, str] = {
    ServerStatus.HEALTHY:      "[green]● Healthy[/green]",
    ServerStatus.WARNING:      "[yellow]⚠ Warning[/yellow]",
    ServerStatus.CRITICAL:     "[red]✗ Critical[/red]",
    ServerStatus.DISCONNECTED: "[dim]○ Disconnected[/dim]",
    ServerStatus.SYNCING:      "[cyan]⟳ Syncing...[/cyan]",
}

_REMOTE_STORAGE_STATUS_DISPLAY: dict[RemoteStorageStatus, str] = {
    RemoteStorageStatus.CONNECTED:         "[green]● Connected[/green]",
    RemoteStorageStatus.AUTH_FAILED:       "[red]✗ Authentication Failed[/red]",
    RemoteStorageStatus.DISCONNECTED:      "[dim]○ Disconnected[/dim]",
    RemoteStorageStatus.UNKNOWN:           "[dim]? Unknown[/dim]",
    RemoteStorageStatus.VAULT_NOT_MOUNTED: "[yellow]⚠ Vault Not Mounted[/yellow]",
    RemoteStorageStatus.DATA_CORRUPTED:    "[red]✗ Vault Missing[/red]",
    RemoteStorageStatus.UNMANAGED_CATALOG: "[yellow]⚠ Unmanaged Catalog[/yellow]",
}

_REMOTE_STORAGE_TYPE_DISPLAY: dict[RemoteStorageType, str] = {
    RemoteStorageType.ACTIVE_PROTECT_VAULT: "ActiveProtect Vault",
    RemoteStorageType.C2_OBJECT_STORAGE:    "Synology C2 Object Storage",
    RemoteStorageType.AMAZON_S3:            "Amazon S3",
    RemoteStorageType.AMAZON_S3_CHINA:      "Amazon S3 (China)",
    RemoteStorageType.WASABI:               "Wasabi Cloud Object Storage",
    RemoteStorageType.AZURE_BLOB:           "Azure Blob Storage",
    RemoteStorageType.AZURE_BLOB_CHINA:     "Azure Blob Storage (China)",
    RemoteStorageType.S3_COMPATIBLE:        "S3 Compatible",
    RemoteStorageType.UNKNOWN:              "Unknown",
}

_HYPERVISOR_TYPE_DISPLAY: dict[HypervisorType, str] = {
    HypervisorType.VSPHERE_ESXI:            "VMware vSphere (ESXi)",
    HypervisorType.VSPHERE_VCENTER:         "VMware vSphere (vCenter)",
    HypervisorType.HYPERV_STANDALONE:       "Microsoft Hyper-V (Standalone)",
    HypervisorType.HYPERV_SCVMM:           "Microsoft Hyper-V (SCVMM)",
    HypervisorType.HYPERV_FAILOVER_CLUSTER: "Microsoft Hyper-V (Failover Cluster)",
    HypervisorType.NUTANIX_PRISM_ELEMENT:   "Nutanix (Prism Element)",
    HypervisorType.NUTANIX_PRISM_CENTRAL:   "Nutanix (Prism Central)",
    HypervisorType.PROXMOX_NODE:            "Proxmox VE (Node)",
    HypervisorType.PROXMOX_CLUSTER:         "Proxmox VE (Cluster)",
    HypervisorType.AWS:                     "Amazon Web Services",
    HypervisorType.AZURE:                   "Microsoft Azure",
    HypervisorType.UNKNOWN:                 "Unknown",
}

_WORKLOAD_STAT_LABEL: dict[WorkloadStatType, str] = {
    WorkloadStatType.MACHINE_PC: "PC",
    WorkloadStatType.MACHINE_PS: "PS",
    WorkloadStatType.MACHINE_VM: "VM",
    WorkloadStatType.MACHINE_FS: "FS",
    WorkloadStatType.M365:       "M365",
    WorkloadStatType.GWS:        "GWS",
}

_WORKLOAD_TYPE_DISPLAY: dict[MachineWorkloadType, str] = {
    MachineWorkloadType.PC: "PC/Mac",
    MachineWorkloadType.PS: "Physical Server",
    MachineWorkloadType.FS: "File Server",
    MachineWorkloadType.VM: "Virtual Machine",
}

_OS_TYPE_DISPLAY: dict[MachineOsType, str] = {
    MachineOsType.WINDOWS: "Windows",
    MachineOsType.MAC:     "Mac",
    MachineOsType.LINUX:   "Linux",
    MachineOsType.NONE:    "-",
}

_SCOPE_DISPLAY: dict[MachineTaskScope, str] = {
    MachineTaskScope.ENTIRE_MACHINE: "Entire Machine",
    MachineTaskScope.SYSTEM_VOLUME:  "System Volume",
    MachineTaskScope.CUSTOM_VOLUME:  "Custom Volume",
}

_WEEKDAY_LABELS: dict[WeekDay, str] = {
    WeekDay.SUNDAY:    "Sun.",
    WeekDay.MONDAY:    "Mon.",
    WeekDay.TUESDAY:   "Tue.",
    WeekDay.WEDNESDAY: "Wed.",
    WeekDay.THURSDAY:  "Thu.",
    WeekDay.FRIDAY:    "Fri.",
    WeekDay.SATURDAY:  "Sat.",
}

_SCHEDULE_FREQUENCY_LABELS: dict[ScheduleFrequency, str] = {
    ScheduleFrequency.MANUAL:       "Manual Backup",
    ScheduleFrequency.HOURLY:       "Hourly Backup",
    ScheduleFrequency.DAILY:        "Daily Backup",
    ScheduleFrequency.WEEKLY:       "Weekly Backup",
    ScheduleFrequency.AFTER_BACKUP: "After Backup",
}

_RESTORE_TYPE_DISPLAY: dict[RestoreType, str] = {
    RestoreType.FILE_LEVEL:        "File Level Restore",
    RestoreType.FULL:              "Full Restore",
    RestoreType.SYSTEM_VOLUME:     "System Volume Restore",
    RestoreType.CUSTOMIZED_VOLUME: "Volume Restore",
    RestoreType.VM_FULL:           "VM Full Restore",
    RestoreType.INSTANT_SANDBOX:   "Instant Restore (Sandbox)",
    RestoreType.INSTANT_VMWARE:    "Instant Restore (VMware)",
    RestoreType.INSTANT_HYPERV:    "Instant Restore (Hyper-V)",
    RestoreType.ORACLE_DATABASE:   "Oracle DB Restore",
    RestoreType.MSSQL_DATABASE:    "MSSQL DB Restore",
    RestoreType.INSTANT_NUTANIX:   "Instant Restore (Nutanix)",
    RestoreType.INSTANT_PROXMOX:   "Instant Restore (Proxmox)",
    RestoreType.UNKNOWN:           "-",
}

_FILE_SERVER_TYPE_DISPLAY: dict[FileServerType, str] = {
    FileServerType.SMB:           "SMB",
    FileServerType.SYNOLOGY_NAS:  "Synology NAS",
    FileServerType.NUTANIX_FILES: "Nutanix",
    FileServerType.NETAPP_ONTAP:  "NetApp",
    FileServerType.UNKNOWN:       "Unknown",
}

_M365_WORKLOAD_TYPE_DISPLAY: dict[M365WorkloadType, str] = {
    M365WorkloadType.EXCHANGE:   "Exchange",
    M365WorkloadType.ONEDRIVE:   "OneDrive",
    M365WorkloadType.CHAT:       "Chat",
    M365WorkloadType.GROUP:      "Group",
    M365WorkloadType.SHAREPOINT: "SharePoint",
    M365WorkloadType.TEAMS:      "Teams",
}

_GWS_WORKLOAD_TYPE_DISPLAY: dict[GWSWorkloadType, str] = {
    GWSWorkloadType.DRIVE:        "Drive",
    GWSWorkloadType.MAIL:         "Mail",
    GWSWorkloadType.CONTACT:      "Contact",
    GWSWorkloadType.CALENDAR:     "Calendar",
    GWSWorkloadType.SHARED_DRIVE: "Shared Drive",
}

# Detail/table column header for each service sub-type's identifier field.
_M365_INFO_COL_LABELS: dict[M365WorkloadType, str] = {
    M365WorkloadType.EXCHANGE:   "UPN",
    M365WorkloadType.ONEDRIVE:   "UPN",
    M365WorkloadType.CHAT:       "UPN",
    M365WorkloadType.GROUP:      "Email",
    M365WorkloadType.SHAREPOINT: "URL",
    M365WorkloadType.TEAMS:      "URL",
}

_GWS_INFO_COL_LABELS: dict[GWSWorkloadType, str] = {
    GWSWorkloadType.MAIL:         "Email",
    GWSWorkloadType.CALENDAR:     "Email",
    GWSWorkloadType.CONTACT:      "Email",
    GWSWorkloadType.DRIVE:        "Email",
    GWSWorkloadType.SHARED_DRIVE: "Backup User",
}

_PLAN_CATEGORY_DISPLAY: dict[WorkloadCategory, str] = {
    WorkloadCategory.MACHINE: "Machine",
    WorkloadCategory.M365:    "M365",
    WorkloadCategory.GWS:     "GWS",
}

_SANDBOX_VIDEO_CARD_DISPLAY: dict[SandboxVideoCard, str] = {
    SandboxVideoCard.CIRRUS: "Cirrus",
    SandboxVideoCard.VGA:    "VGA",
    SandboxVideoCard.VMVGA:  "VMware SVGA",
}

_SANDBOX_MACHINE_TYPE_DISPLAY: dict[SandboxMachineType, str] = {
    SandboxMachineType.PC:  "PC",
    SandboxMachineType.Q35: "Q35",
}

_SANDBOX_ADAPTER_MODEL_DISPLAY: dict[SandboxAdapterModel, str] = {
    SandboxAdapterModel.RTL8139: "RTL8139",
    SandboxAdapterModel.E1000:   "E1000",
    SandboxAdapterModel.VIRTIO:  "VirtIO",
}

_SANDBOX_DISK_CONTROLLER_DISPLAY: dict[SandboxDiskController, str] = {
    SandboxDiskController.IDE:  "IDE controller",
    SandboxDiskController.SATA: "SATA controller",
    SandboxDiskController.SCSI: "SCSI controller",
}

_EXPORT_STATUS_DISPLAY: dict[M365ExportStatus, str] = {
    M365ExportStatus.READY_TO_DOWNLOAD: "[green]Ready to download[/green]",
    M365ExportStatus.DOWNLOADED:        "[bright_black]Downloaded[/bright_black]",
    M365ExportStatus.CANCELED:          "[bright_black]Canceled[/bright_black]",
    M365ExportStatus.PREPARING:         "[blue]Preparing[/blue]",
    M365ExportStatus.EXPIRED:           "[yellow]Expired[/yellow]",
    M365ExportStatus.FAILED:            "[red]Failed[/red]",
    M365ExportStatus.WARNING:           "[yellow]Warning[/yellow]",
    M365ExportStatus.UNKNOWN:           "[bright_black]Unknown[/bright_black]",
}

_NO_SAAS_TENANT_MESSAGE: dict[WorkloadCategory, str] = {
    WorkloadCategory.M365: "No M365 tenant found. Add a tenant in the APM UI or specify --tenant-id.",
    WorkloadCategory.GWS:  "No GWS domain found. Add a domain in the APM UI or specify --domain.",
}
