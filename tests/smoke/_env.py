"""Parsing of .env settings shared by the SDK and CLI smoke tests."""
from __future__ import annotations

import os

_NO_VERIFY_SSL_VAR = "APM_NO_VERIFY_SSL"
_TRUE_VALUES = frozenset({"true", "1", "yes", "on"})
_FALSE_VALUES = frozenset({"false", "0", "no", "off", ""})


def env_no_verify_ssl() -> bool:
    """Return whether APM_NO_VERIFY_SSL asks to skip SSL verification; unset or empty means no.

    Raises:
        RuntimeError: The value is not a recognized boolean, so a typo never decides silently.
    """
    raw = os.environ.get(_NO_VERIFY_SSL_VAR, "")
    value = raw.strip().lower()
    if value in _TRUE_VALUES:
        return True
    if value in _FALSE_VALUES:
        return False
    raise RuntimeError(f"{_NO_VERIFY_SSL_VAR} must be true/1/yes/on or false/0/no/off, got {raw!r}")
