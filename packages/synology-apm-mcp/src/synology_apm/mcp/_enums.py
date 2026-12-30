"""Literal type aliases mirroring SDK enums, shared across MCP tool modules.
"""
from __future__ import annotations

from typing import Literal

MachineWorkloadTypeLiteral = Literal["pc", "ps", "vm", "fs"]
M365WorkloadTypeLiteral = Literal["exchange", "onedrive", "chat", "sharepoint", "teams", "group"]
GWSWorkloadTypeLiteral = Literal["drive", "mail", "contact", "calendar", "shared_drive"]
BackupActivityStatusLiteral = Literal[
    "queuing", "backing_up", "canceling", "success", "failed", "partial", "canceled"
]
RestoreActivityStatusLiteral = Literal[
    "preparing", "restoring", "canceling", "sandbox_ready", "ready_for_migrate", "migrate_vm_manually",
    "migrating", "success", "failed", "partial", "canceled",
]
# Without "retired": the list tools filter on that with their is_retired parameter.
WorkloadStatusLiteral = Literal[
    "queuing", "backing_up", "success", "failed", "partial", "canceled", "no_backups", "deleting"
]
VerifyStatusLiteral = Literal[
    "verifying", "success", "failed", "canceled", "not_supported", "not_enabled", "partial", "waiting"
]
# Statuses a listed version can have (versions still backing up are never listed).
VersionListStatusLiteral = Literal["success", "partial", "failed", "canceled"]
ServerStatusLiteral = Literal["healthy", "warning", "critical", "disconnected", "syncing"]
BackupServerTypeLiteral = Literal["dp", "nas"]
LogLevelLiteral = Literal["info", "warning", "error"]
# "unknown" only describes an existing file server: adding one of that type is rejected.
FileServerTypeLiteral = Literal["smb", "nas", "nutanix", "netapp", "unknown"]
# The SDK enum's values are numbers: these are its names, as to_dict() writes them.
WeekDayLiteral = Literal["sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"]
MachineOsTypeLiteral = Literal["windows", "mac", "linux", "none"]
MachineTaskScopeLiteral = Literal["entire_machine", "system_volume", "custom_volume"]
SandboxVideoCardLiteral = Literal["cirrus", "vga", "vmvga"]
SandboxMachineTypeLiteral = Literal["pc", "q35"]
SandboxAdapterModelLiteral = Literal["rtl8139", "e1000", "virtio"]
SandboxDiskControllerLiteral = Literal["ide", "sata", "scsi"]
SandboxKeyLiteral = Literal[
    "enter", "esc", "space", "tab", "backspace", "up", "down", "left", "right",
    "f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9", "f10", "f11", "f12",
    "shift", "ctrl_alt_delete",
]
WorkloadCategoryLiteral = Literal["machine", "m365", "gws"]
ActivityLogTypeLiteral = Literal["protection", "system", "data_access"]
RetentionTypeLiteral = Literal["keep_all", "keep_days", "keep_versions", "keep_advanced", "none"]
# A plan's own schedule: "after_backup" exists for Backup Copy only.
ScheduleFrequencyLiteral = Literal["manual", "hourly", "daily", "weekly"]
# A Backup Copy schedule: it is never manual or hourly.
BackupCopyFrequencyLiteral = Literal["daily", "weekly", "after_backup"]
DbActionOnErrorLiteral = Literal["continue", "stop"]
MssqlLogSettingLiteral = Literal["do_not_truncate", "truncate"]
OracleLogSettingLiteral = Literal["do_not_delete", "delete"]
# "unknown" only describes an existing storage: adding one of that type is rejected.
RemoteStorageTypeLiteral = Literal[
    "s3_compatible", "active_protect_vault", "amazon_s3", "amazon_s3_china",
    "c2_object_storage", "wasabi", "azure_blob", "azure_blob_china", "unknown",
]
