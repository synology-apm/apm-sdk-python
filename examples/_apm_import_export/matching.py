"""Matching document entries with each other and with what an APM has."""
from __future__ import annotations

import re
import sys
from collections.abc import Callable
from typing import Any, TypeVar

_T = TypeVar("_T")

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I
)


def is_uuid(s: str) -> bool:
    return bool(_UUID_RE.match(s))


def dedupe_by_key(
    items: list[_T],
    key_of: Callable[[_T], Any],
    warn_of: Callable[[_T], str] | None = None,
) -> list[_T]:
    """Keep the first occurrence per key; print warn_of(item), if given, for each one dropped."""
    seen: set[Any] = set()
    result: list[_T] = []
    for item in items:
        k = key_of(item)
        if k not in seen:
            seen.add(k)
            result.append(item)
        elif warn_of is not None:
            print(warn_of(item), file=sys.stderr)
    return result


def build_ref_map(
    section: str,
    yaml_entries: list[dict[str, Any]],
    items: list[_T],
    id_of: Callable[[_T], str],
    name_of: Callable[[_T], str],
) -> tuple[dict[str, _T], list[str]]:
    """Resolve a YAML ref-table section against a live inventory list.

    Resolution for each entry's name_or_id:
      UUID value  — exact id_of() match only; not found is an error.
      Name value  — case-insensitive name_of() match only; not found is an error.

    Returns ({ref_key: item}, [error_messages]).
    """
    ref_map: dict[str, _T] = {}
    errors: list[str] = []
    seen: set[str] = set()
    for entry in yaml_entries:
        if not isinstance(entry, dict):
            errors.append(f"{section} entry is not a mapping: {entry!r}")
            continue
        ref_key = str(entry.get("ref_key", ""))
        name_or_id = str(entry.get("name_or_id", ""))
        if not ref_key:
            errors.append(f"{section} entry missing 'ref_key'")
            continue
        if ref_key in seen:
            errors.append(f"duplicate {section} ref_key={ref_key!r}")
            continue
        seen.add(ref_key)
        matched: _T | None = None
        if is_uuid(name_or_id):
            matched = next((item for item in items if id_of(item) == name_or_id), None)
            if matched is None:
                errors.append(f"{section} ref_key={ref_key!r} UUID {name_or_id!r} not found")
        else:
            q = name_or_id.lower()
            matched = next((item for item in items if name_of(item).lower() == q), None)
            if matched is None:
                errors.append(f"{section} ref_key={ref_key!r} not found (name_or_id={name_or_id!r})")
        if matched is not None:
            ref_map[ref_key] = matched
    return ref_map, errors


def build_id_ref_map(
    section: str, id_field: str, yaml_entries: list[dict[str, Any]],
) -> tuple[dict[str, str], list[str]]:
    """Build {ref_key: <id_field value>} directly from a flat YAML section.

    Unlike build_ref_map, this resolves no live inventory — it just reads `id_field` straight
    off each YAML entry (used for saas_tenants/gws_domains, which are plain ref tables).
    """
    ref_map: dict[str, str] = {}
    errors: list[str] = []
    seen: set[str] = set()
    for entry in yaml_entries:
        if not isinstance(entry, dict):
            continue
        ref_key = str(entry.get("ref_key", ""))
        id_value = str(entry.get(id_field, ""))
        if not ref_key:
            errors.append(f"{section} entry missing 'ref_key'")
            continue
        if ref_key in seen:
            errors.append(f"duplicate {section} ref_key={ref_key!r}")
            continue
        if not id_value:
            errors.append(f"{section} ref_key={ref_key!r} missing '{id_field}'")
            continue
        seen.add(ref_key)
        ref_map[ref_key] = id_value
    return ref_map, errors
