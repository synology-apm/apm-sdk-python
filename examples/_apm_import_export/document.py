"""The YAML document: its version, and how each style of section is written."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, TextIO

import yaml

VERSION = 1

_YAML_DUMP_OPTS: dict[str, Any] = {
    "default_flow_style": False,
    "allow_unicode": True,
    "sort_keys": False,
}

Entries = list[dict[str, Any]]


@dataclass(frozen=True)
class Section:
    """One top-level key of the document.

    An entry's ``_comment``, if it has one, is written as a comment line above the entry, not as a
    field.
    """
    name: str
    description: Sequence[str]  # the comment above the section
    entries: Entries
    counted_as: str             # what the entries are called in the export's last message
    write: Callable[[TextIO, str, Entries], None]


def load_document(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    if not isinstance(raw, dict):
        raise ValueError("YAML file must contain a mapping at the top level.")
    if raw.get("version") != VERSION:
        raise ValueError(f"Unsupported YAML schema version: {raw.get('version')!r} (expected {VERSION}).")
    return raw


def write_document(path: str, sections: Sequence[Section]) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(f"version: {VERSION}\n")
        for section in sections:
            fh.write("\n")
            for line in section.description:
                fh.write(f"# {line}\n")
            section.write(fh, section.name, section.entries)


def yaml_scalar(value: str) -> str:
    """Serialize a string as a YAML scalar, adding quotes when needed."""
    # yaml.dump appends "...\n" (document-end marker) even for plain scalars;
    # strip it before embedding the value inline.
    return yaml.dump(value, default_flow_style=True).removesuffix("...\n").strip()


def _without_comment(entry: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in entry.items() if k != "_comment"}


def _write_comment(fh: TextIO, entry: dict[str, Any]) -> None:
    if entry.get("_comment"):
        fh.write(f"  # {entry['_comment']}\n")


def write_ref_table(fh: TextIO, name: str, entries: Entries) -> None:
    """Write a table of ref_key → one identifying field, without blank lines between the entries."""
    if not entries:
        fh.write(f"{name}: []\n")
        return
    write_ref_table_open(fh, name, entries)


def write_ref_table_open(fh: TextIO, name: str, entries: Entries) -> None:
    """write_ref_table(), except that an empty table is a key without a value."""
    fh.write(f"{name}:\n")
    for entry in entries:
        _write_comment(fh, entry)
        for i, (field, value) in enumerate(_without_comment(entry).items()):
            fh.write(f"  {'-' if i == 0 else ' '} {field}: {yaml_scalar(value)}\n")


def write_commented_entries(fh: TextIO, name: str, entries: Entries) -> None:
    """Write entries of any shape, separated by a blank line for readability."""
    if not entries:
        fh.write(f"{name}: []\n")
        return
    fh.write(f"{name}:\n")
    for i, entry in enumerate(entries):
        if i > 0:
            fh.write("\n")
        _write_comment(fh, entry)
        for line in yaml.dump([_without_comment(entry)], **_YAML_DUMP_OPTS).splitlines():
            fh.write(f"  {line}\n")


def write_plain_entries(fh: TextIO, name: str, entries: Entries) -> None:
    """Write entries that carry no comment of their own."""
    yaml.dump({name: entries}, fh, **_YAML_DUMP_OPTS)
