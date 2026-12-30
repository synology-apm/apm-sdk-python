"""Masking of credentials in printed requests, responses and errors (private module)."""
from __future__ import annotations

from typing import Any

_SENSITIVE_EXACT_KEYS = frozenset({
    "passwd", "otp_code", "device_id", "did", "sid", "synotoken",
    "accesskey", "secretkey", "secret", "password", "loginpassword",
    "storageencryptionkey", "encryptionkey",
    # Bearer links: sandbox console links (single-use, no sign-in) and time-limited
    # verification-video download links; sharing_id is a console link's id.
    "url", "sharing_id",
})


def _redact(value: Any) -> Any:
    """Recursively mask dict values whose key exactly matches a known credential/secret
    field name (see _SENSITIVE_EXACT_KEYS).

    Applied to every request/response in debug output, not just the login endpoint's own
    known fields, and to the response body in str(APMError).
    Uses exact matching rather than a substring heuristic, since the latter would also
    mask unrelated fields that merely contain a sensitive-looking word — e.g. the login
    flag "enable_syno_token" (a plain "yes"/"no" value, not a secret).
    """
    if isinstance(value, dict):
        return {
            k: "***" if isinstance(k, str) and k.lower() in _SENSITIVE_EXACT_KEYS else _redact(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_redact(v) for v in value]
    if isinstance(value, tuple):
        # Query params are sometimes a list of (key, value) tuples rather than a dict
        # (see WebAPISession.get()/.delete()'s `params` type) — mask those the same way.
        if len(value) == 2 and isinstance(value[0], str) and value[0].lower() in _SENSITIVE_EXACT_KEYS:
            return (value[0], "***")
        return tuple(_redact(v) for v in value)
    return value
