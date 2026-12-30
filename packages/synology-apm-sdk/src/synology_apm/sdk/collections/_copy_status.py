"""Parsing of backup-copy, tiering and verification status strings."""
from __future__ import annotations

from typing import Any

from .._codec import EnumCodec
from ..enums import CopyReason, MachineWorkloadType, VerifyStatus, VersionCopyStatus
from ..models.tiering_plan import TieringStatus
from ._fields import _parse_bytes_field, _parse_count_field

# ── Backup copy and tiering ───────────────────────────────────────────────────

_COPY_REASON_CODEC = EnumCodec({
    "DESTINATION_DISCONNECTED": CopyReason.DESTINATION_DISCONNECTED,
    "SOURCE_INCOMPATIBLE":      CopyReason.VERSION_INCOMPATIBLE,
    "DESTINATION_INCOMPATIBLE": CopyReason.VERSION_INCOMPATIBLE,
    "UNDER_MAINTENANCE":        CopyReason.DESTINATION_UPDATING,
    "AUTHENTICATION_FAIL":      CopyReason.AUTH_FAILED,
    "OUT_OF_STORAGE":           CopyReason.STORAGE_FULL,
    "OUT_OF_LICENSE_QUOTA":     CopyReason.QUOTA_EXCEEDED,
    "INFRASTRUCTURE_ERROR":     CopyReason.INFRASTRUCTURE_ERROR,
    "VAULT_NOT_MOUNTED":        CopyReason.VAULT_SETUP_ISSUE,
    "DESTINATION_DATA_CORRUPTED": CopyReason.DATA_CORRUPTED,
    "MISSING_LINK_KEY":         CopyReason.DESTINATION_MISSING,
    "FS_READONLY":              CopyReason.VOLUME_READONLY,
    "SSL_VERIFY_FAILED":        CopyReason.CERT_AUTH_FAILED,
    "DESTINATION_NOT_EXIST":    CopyReason.NO_DESTINATION,
})

_COPY_SKIP_REASON_CODEC = EnumCodec({
    "REASON_SKIPPED_FOR_DB_VERSION_INVALID":            CopyReason.SKIPPED_DB_OUTDATED,
    "REASON_SKIPPED_FOR_NAS_ENCRYPTED_SHARED_FOLDER":   CopyReason.SKIPPED_NAS_ENCRYPTED,
    "REASON_SKIPPED_FOR_NAS_TO_EXTERNAL_STORAGE":       CopyReason.SKIPPED_NAS_TO_EXTERNAL,
    "REASON_SKIPPED_FOR_SOURCE_EQUAL_TO_DESTINATION":   CopyReason.SKIPPED_SOURCE_EQ_DEST,
})


def _resolve_copy_reason(status: str, reason: str | None = None) -> CopyReason | None:
    """Map an inner API (copyStatus, copyStatusReason) pair to a CopyReason.

    Used by version and plan parsers; tiering callers may omit reason.
    Returns None for non-error states (NONE, DOING, COMPLETED, NOT_ENABLED, NO_VERSIONS_TO_COPY).
    """
    if status == "SKIPPED_WORKLOAD":
        return _COPY_SKIP_REASON_CODEC.decode(reason)
    return _COPY_REASON_CODEC.decode(status)


_COPY_ERROR_STATUS_CODEC = EnumCodec({
    # RETRY-class: transient / recoverable
    "DESTINATION_DISCONNECTED": VersionCopyStatus.RETRY,
    "UNDER_MAINTENANCE":        VersionCopyStatus.RETRY,
    "AUTHENTICATION_FAIL":      VersionCopyStatus.RETRY,
    "OUT_OF_STORAGE":           VersionCopyStatus.RETRY,
    "OUT_OF_LICENSE_QUOTA":     VersionCopyStatus.RETRY,
    "SOURCE_INCOMPATIBLE":      VersionCopyStatus.RETRY,
    "DESTINATION_INCOMPATIBLE": VersionCopyStatus.RETRY,
    "SSL_VERIFY_FAILED":        VersionCopyStatus.RETRY,
    # FAILED-class: persistent / requires action
    "INFRASTRUCTURE_ERROR":       VersionCopyStatus.FAILED,
    "VAULT_NOT_MOUNTED":          VersionCopyStatus.FAILED,
    "DESTINATION_DATA_CORRUPTED": VersionCopyStatus.FAILED,
    "DESTINATION_NOT_EXIST":      VersionCopyStatus.FAILED,
    "MISSING_LINK_KEY":           VersionCopyStatus.FAILED,
    "FS_READONLY":                VersionCopyStatus.FAILED,
})

_PENDING_RELEVANT_STATUSES = frozenset({
    VersionCopyStatus.WAITING,
    VersionCopyStatus.IN_PROGRESS,
    VersionCopyStatus.RETRY,
    VersionCopyStatus.FAILED,
})


def _parse_copy_status_core(
    raw_status: str, pending: int, remaining: int | None, raw_reason: str | None,
) -> tuple[VersionCopyStatus, CopyReason | None, int, int | None] | None:
    """Shared status/reason resolution for tiering and plan backup-copy status strings.

    Returns (status, reason, pending_version_count, remaining_bytes); pending/remaining are
    zeroed out when not meaningful for the resolved status. Returns None for an
    unrecognized raw_status.
    """
    if raw_status in ("NONE", "COMPLETED"):
        status = VersionCopyStatus.WAITING if pending > 0 else VersionCopyStatus.COMPLETED
        reason = None
    elif raw_status == "NOT_ENABLED":
        status, reason = VersionCopyStatus.NOT_ENABLED, None
    elif raw_status == "DOING":
        status, reason = VersionCopyStatus.IN_PROGRESS, None
    elif raw_status == "NO_VERSIONS_TO_COPY":
        status, reason = VersionCopyStatus.COMPLETED, CopyReason.NO_VERSIONS_TO_COPY
    elif raw_status == "SKIPPED_WORKLOAD":
        status, reason = VersionCopyStatus.SKIPPED, _resolve_copy_reason("SKIPPED_WORKLOAD", raw_reason)
    else:
        outer_status = _COPY_ERROR_STATUS_CODEC.decode(raw_status)
        if outer_status is None:
            return None
        status, reason = outer_status, _resolve_copy_reason(raw_status, raw_reason)

    if status not in _PENDING_RELEVANT_STATUSES:
        pending, remaining = 0, None
    return status, reason, pending, remaining


def _parse_tiering_status(tiering_info: dict[str, Any]) -> TieringStatus | None:
    """Parse a tieringInfo dict from an API response into TieringStatus.

    Returns None when tieringStatus is absent or empty.
    """
    raw_status = tiering_info.get("tieringStatus") or ""
    if not raw_status:
        return None
    pending = _parse_count_field(tiering_info.get("pendingVersionCount"))
    remaining = _parse_bytes_field(tiering_info.get("remainingBytes"))
    resolved = _parse_copy_status_core(raw_status, pending, remaining, tiering_info.get("statusReason"))
    if resolved is None:
        return None
    status, reason, pending, remaining = resolved
    return TieringStatus(status=status, reason=reason, pending_version_count=pending, remaining_bytes=remaining)


# ── Verification ──────────────────────────────────────────────────────────────

# Shared by the machine workload, version and backup activity parsers and the verify_status filter.
# VERIFY_NONE has no entry: it means there is no verification result.
_VERIFY_STATUS_CODEC = EnumCodec({
    "VERIFY_VERIFYING":     VerifyStatus.VERIFYING,
    "VERIFY_COMPLETED":     VerifyStatus.SUCCESS,
    "VERIFY_FAILED":        VerifyStatus.FAILED,
    "VERIFY_CANCEL":        VerifyStatus.CANCELED,
    "VERIFY_NOT_SUPPORTED": VerifyStatus.NOT_SUPPORTED,
    "VERIFY_NOT_ENABLED":   VerifyStatus.NOT_ENABLED,
    "VERIFY_PARTIAL":       VerifyStatus.PARTIAL,
    "VERIFY_WAITING":       VerifyStatus.WAITING,
})

_VERIFY_SUPPORTED_TYPES: frozenset[MachineWorkloadType] = frozenset({
    MachineWorkloadType.PS,
    MachineWorkloadType.VM,
})


def _parse_verify_status_core(raw: str | None, *, verify_supported: bool) -> VerifyStatus | None:
    """Map a raw verifyStatus string to VerifyStatus.

    VERIFY_NONE and unknown strings map to None; NOT_ENABLED maps to None when the
    workload/subtype does not support verification.
    """
    mapped = _VERIFY_STATUS_CODEC.decode(raw)
    if mapped == VerifyStatus.NOT_ENABLED and not verify_supported:
        return None
    return mapped


def _parse_verify_status(raw: str | None, wl_type: MachineWorkloadType | None) -> VerifyStatus | None:
    """Map a raw verifyStatus string to VerifyStatus; VERIFY_NONE and non-PS/VM NOT_ENABLED → None."""
    return _parse_verify_status_core(raw, verify_supported=wl_type in _VERIFY_SUPPORTED_TYPES)
