"""The credential CSV files that travel beside the YAML document.

The document holds no secrets. An export writes a template of each file with the credential columns
blank, and an import reads the files that have been filled in.
"""
from __future__ import annotations

import csv
import os
import stat
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import TextIO

Key = tuple[str, ...]


@dataclass(frozen=True)
class CredentialFile:
    """The format of one credential file."""
    name: str                       # in the file's name and in messages about its content
    label: str                      # in messages about where it is
    key_columns: tuple[str, ...]    # identify a row
    non_empty: tuple[str, ...]      # key columns that must have a value
    secret_columns: tuple[str, ...]
    optional_columns: tuple[str, ...] = ()  # secrets whose column may be missing

    @property
    def columns(self) -> tuple[str, ...]:
        return (*self.key_columns, *self.secret_columns, *self.optional_columns)

    def path_beside(self, document_path: str) -> str:
        return f"{os.path.splitext(document_path)[0]}.{self.name}.csv"


@dataclass
class Credentials:
    """A credential file that has been read: {key: {secret column: value}}."""
    path: str
    rows: dict[Key, dict[str, str]]


FILE_SERVER_CREDENTIALS = CredentialFile(
    name="fs-credentials",
    label="FS",
    key_columns=("endpoint", "login_user"),
    non_empty=("endpoint", "login_user"),
    secret_columns=("password",),
)

STORAGE_CREDENTIALS = CredentialFile(
    name="storage-credentials",
    label="storage",
    key_columns=("storage_type", "endpoint", "vault_name"),
    non_empty=("vault_name",),
    secret_columns=("access_key", "secret_key"),
    # Azure Blob Storage and Azure Blob Storage China use the last three instead of the access key.
    optional_columns=("relink_encryption_key", "tenant_id", "client_id", "secret"),
)


def load_credentials(file: CredentialFile, path: str) -> Credentials:
    """Read a credential file; blank lines, lines starting with '#' and extra columns are ignored.

    Raises ValueError when a required column or a required value is missing.
    """
    required = (*file.key_columns, *file.secret_columns)
    with open(path, newline="", encoding="utf-8-sig") as fh:
        lines = [ln for ln in fh if ln.strip() and not ln.lstrip().startswith("#")]
    reader = csv.DictReader(lines)
    if reader.fieldnames is None or not set(required).issubset(reader.fieldnames):
        raise ValueError(f"{file.name} file must have a header row with {', '.join(required)} columns")

    rows: dict[Key, dict[str, str]] = {}
    for i, row in enumerate(reader, start=2):
        values = {column: (row.get(column) or "").strip() for column in file.columns}
        for column in file.non_empty:
            if not values[column]:
                raise ValueError(f"{file.name} file row {i}: {column} must not be empty")
        key = tuple(values.pop(column) for column in file.key_columns)
        rows[key] = values
    _warn_if_readable_by_others(path, file.name)
    return Credentials(path, rows)


def _warn_if_readable_by_others(path: str, name: str) -> None:
    mode = stat.S_IMODE(os.stat(path).st_mode)
    if mode & (stat.S_IRGRP | stat.S_IROTH):
        print(
            f"WARNING: {name} file {path!r} is readable by group or others "
            f"(mode {oct(mode)}). Consider: chmod 600 {path}",
            file=sys.stderr,
        )


def find_credentials(
    document_path: str, given: Mapping[CredentialFile, str | None],
) -> dict[CredentialFile, Credentials] | None:
    """Read each credential file from the path given for it, or from beside the document if it is there.

    Returns what was found, or None if a file could not be read (reported to stderr).
    """
    paths: dict[CredentialFile, str] = {}
    for file, path in given.items():
        if path is not None:
            paths[file] = path
        elif os.path.exists(beside := file.path_beside(document_path)):
            print(f"Using auto-detected {file.label} credentials: {beside}", file=sys.stderr)
            paths[file] = beside

    found: dict[CredentialFile, Credentials] = {}
    for file, path in paths.items():
        try:
            found[file] = load_credentials(file, path)
        except (OSError, ValueError) as e:
            print(f"Error loading {file.name} file {path!r}: {e}", file=sys.stderr)
            return None
    return found


def _write_rows(fh: TextIO, file: CredentialFile, rows: Mapping[Key, Mapping[str, str]]) -> None:
    writer = csv.DictWriter(fh, fieldnames=file.columns, restval="")
    writer.writeheader()
    for key, secrets in rows.items():
        writer.writerow({**dict(zip(file.key_columns, key, strict=True)), **secrets})


def write_template(file: CredentialFile, path: str, keys: Iterable[Key]) -> None:
    """Write a credential file with a row for each key, whose credentials are left blank."""
    with open(path, "w", newline="", encoding="utf-8") as fh:
        _write_rows(fh, file, {key: {} for key in keys})
    os.chmod(path, 0o600)


def rewrite_credentials(file: CredentialFile, credentials: Credentials, backup_suffix: str) -> None:
    """Atomically replace a credential file with its updated rows, keeping the old one as a backup.

    Writes to a .tmp file first, then renames the original to .bak, then atomically
    replaces the original with the tmp file. If the write fails before replacement,
    the original is preserved. If it fails after the .bak rename, the .tmp file
    retains the new encryption keys for manual recovery.
    """
    path = credentials.path
    tmp_path = f"{path}.tmp"
    # Create the tmp file owner-only (0600) so the secrets it holds are never
    # world-readable, and so the final os.replace() preserves that mode.
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", newline="", encoding="utf-8") as fh:
        _write_rows(fh, file, credentials.rows)
    os.replace(path, f"{path}.{backup_suffix}.bak")
    os.replace(tmp_path, path)
