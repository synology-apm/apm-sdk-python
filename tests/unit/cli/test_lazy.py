"""Unit tests for synology_apm.cli._lazy: which modules a run of the CLI imports."""
from __future__ import annotations

import json
import subprocess
import sys

import pytest

# In a process of its own: here every command module is imported already.
_LOADED_MODULES = """
import json, sys
from typer.testing import CliRunner
from synology_apm.cli.main import app
result = CliRunner().invoke(app, sys.argv[1:])
print(json.dumps([result.exit_code, result.stdout, sorted(sys.modules)]))
"""


def _run(*args: str) -> tuple[str, set[str]]:
    """The output of a command line that succeeds, and the modules it needed."""
    process = subprocess.run(
        [sys.executable, "-c", _LOADED_MODULES, *args], capture_output=True, text=True, encoding="utf-8", check=True,
    )
    exit_code, output, modules = json.loads(process.stdout)
    assert exit_code == 0, output
    return output, set(modules)


def _command_modules(modules: set[str]) -> set[str]:
    prefix = "synology_apm.cli.commands."
    return {name.removeprefix(prefix) for name in modules if name.startswith(prefix)}


def test_root_help_lists_the_groups_without_importing_them() -> None:
    output, modules = _run("--help")

    assert "Manage Microsoft 365 backup resources." in output
    assert _command_modules(modules) == set()
    assert "synology_apm.sdk" not in modules


@pytest.mark.parametrize(("group", "imported"), [
    ("config", {"config"}),
    ("machine", {"machine", "machine_sandbox", "_workload"}),
])
def test_command_imports_only_its_own_group(group: str, imported: set[str]) -> None:
    output, modules = _run(group, "--help")

    assert "Commands" in output
    assert _command_modules(modules) == imported
