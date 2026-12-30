"""Readers for single response fields, and encoders for request path segments and references.

The readers turn the API's "no value" markers (empty string, "0", -1) into None or a default.
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

# ── Counts and sizes ──────────────────────────────────────────────────────────


def _parse_bytes_field(raw: str | int | None) -> int | None:
    """Parse a byte-count field where "0" and empty string both mean "no value"."""
    return int(raw) if raw and raw != "0" and raw != 0 else None


def _parse_count_field(raw: str | int | None) -> int:
    """Parse a count field where empty string / None mean 0."""
    return int(raw) if raw else 0


def _parse_int_or_none(raw: str | int | None, *, none_value: int = -1) -> int | None:
    """Parse an integer-valued API field where a sentinel marks the absence of data.

    Returns None when raw is None, empty, or equals the sentinel (default -1); otherwise int(raw).
    """
    if raw is None or raw == "":
        return None
    value = int(raw)
    return None if value == none_value else value


# ── Timestamps ────────────────────────────────────────────────────────────────


def _parse_ts_optional(raw: str | int | None) -> datetime | None:
    """Parse a Unix-second timestamp into an aware UTC datetime.

    Returns None for the API's "no value" markers: None, empty string, "0", or 0.
    """
    if not raw or raw == "0":
        return None
    return datetime.fromtimestamp(int(raw), tz=UTC)


def _parse_ts_or_now(raw: str | int | None) -> datetime:
    """Like _parse_ts_optional, but falls back to the current UTC time when no value is present."""
    return _parse_ts_optional(raw) or datetime.now(tz=UTC)


# ── Request path segments and references ──────────────────────────────────────


def _seg(value: Any) -> str:
    """URL-encode a value for safe use as a single path segment.

    Escapes "/" (and any other reserved character) so a value interpolated
    into a request path cannot introduce extra path segments.
    """
    return quote(str(value), safe="")


def _uid_ref(uid: str, namespace: str) -> dict[str, str]:
    """The reference in a request body to an object stored on the backup server owning `namespace`."""
    return {"uid": uid, "namespace": namespace}
