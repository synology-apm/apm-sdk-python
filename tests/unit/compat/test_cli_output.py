"""What the CLI's commands print matches the snapshots, and every command is accounted for."""
from __future__ import annotations

import contextlib
import os
import sys
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

import keyring
import pytest

import synology_apm.sdk.config
from tests.compat import cli_actions, cli_output, describe
from tests.unit.compat._snapshots import assert_no_changes

_LEAVES = cli_output.leaf_commands(describe.describe_cli())


_needs_timezone = pytest.mark.skipif(
    sys.platform == "win32", reason="the local timezone of a process cannot be set on Windows",
)


@_needs_timezone
@pytest.mark.parametrize("command", cli_actions.covered_commands())
def test_output_matches_snapshot(command: str) -> None:
    path = cli_output.snapshot_path(command)

    output = cli_output.describe_output(command, cli_actions.modes_of(command, _LEAVES[command]))

    assert_no_changes(path, describe.diff_output(cli_output.load_snapshot(path), output))


def test_every_command_is_covered_or_exempt() -> None:
    covered = set(cli_actions.covered_commands())

    assert covered | cli_actions.EXEMPT.keys() == _LEAVES.keys()
    assert not covered & cli_actions.EXEMPT.keys()


def test_every_snapshot_file_belongs_to_a_covered_command() -> None:
    assert set(cli_output.OUTPUT_DIR.glob("*.txt")) == {
        cli_output.snapshot_path(path) for path in cli_actions.covered_commands()
    }


# ── The user's own settings ───────────────────────────────────────────────────
# The uses below reach a stand-in for the user's settings if they are not refused.


def test_refused_directory_is_the_real_one() -> None:
    assert cli_output.REAL_CONFIG_DIR == synology_apm.sdk.config.CONFIG_DIR


@_needs_timezone
@pytest.mark.parametrize(
    "use",
    [
        lambda directory: (directory / "config.toml").open("rb"),
        lambda directory: (directory / "config.toml").write_text(""),
        lambda directory: os.replace(directory / "missing", directory / "config.toml"),
        lambda directory: tempfile.mkstemp(dir=directory),
        lambda directory: directory.mkdir(parents=True, exist_ok=True),
        lambda directory: directory.chmod(0o700),
    ],
    ids=["read", "write", "replace", "temporary-file", "create-directory", "change-mode"],
)
def test_running_a_command_cannot_use_the_real_config(use: Any, tmp_path: Path) -> None:
    with (
        patch.object(cli_output, "REAL_CONFIG_DIR", tmp_path),
        pytest.raises(AssertionError, match="The user's own config was used"),
        cli_output.fixed_environment(),
        contextlib.suppress(AssertionError),  # even when the command hides the failure
    ):
        use(tmp_path)

    assert not list(tmp_path.iterdir())


@_needs_timezone
@pytest.mark.parametrize(
    "use",
    [
        lambda: keyring.get_password("synology-apm-cli:default", "admin"),
        lambda: keyring.set_password("synology-apm-cli:default", "admin", "example-password"),
        lambda: keyring.delete_password("synology-apm-cli:default", "admin"),
        lambda: keyring.get_credential("synology-apm-cli:default", None),
    ],
    ids=["get", "set", "delete", "credential"],
)
def test_running_a_command_cannot_use_the_real_keyring(use: Any) -> None:
    with (
        patch("keyring.core.get_keyring") as real_keyring,
        cli_output.fixed_environment(),
        pytest.raises(AssertionError, match="The OS keyring was used"),
    ):
        use()

    real_keyring.assert_not_called()


# ── Snapshot files and their comparison ───────────────────────────────────────


def test_snapshot_text_reads_back_as_written(tmp_path: Any) -> None:
    outputs = {"table": "$ x\n Name │ Size  \n\n", "json: full": "=not a heading\n[]\n"}
    path = tmp_path / "x.txt"
    path.write_text(cli_output.format_snapshot(outputs), encoding="utf-8", newline="\n")

    assert cli_output.load_snapshot(path) == outputs


@pytest.mark.parametrize(
    ("new", "expected"),
    [
        ({"table": "a\nB\nc\n"}, ['changed [table] line 2: "b" → "B"']),
        ({"table": "a\nb \nc\n"}, ['changed [table] line 2: "b" → "b "']),
        ({"table": "a\nc\n"}, ['removed [table] line: "b"']),
        ({"table": "a\nb\nx\nc\n"}, ['added [table] line: "x"']),
        ({"table": "a\nb\nc\n", "json": "[]\n"}, ["added mode 'json'"]),
        ({}, ["removed mode 'table'"]),
    ],
    ids=["changed-line", "trailing-space", "removed-line", "added-line", "added-mode", "removed-mode"],
)
def test_diff_output_notices_change(new: dict[str, str], expected: list[str]) -> None:
    assert describe.diff_output({"table": "a\nb\nc\n"}, new) == expected
