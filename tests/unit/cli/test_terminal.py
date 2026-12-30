"""What the CLI does on a real terminal, as a process of its own (see ``terminal.py``)."""
from __future__ import annotations

import csv
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.unit.cli.terminal import CONNECTED, CTRL_C, WITHOUT_PASSWORD, run_in_terminal, visible

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="There is no pty on Windows.")

_SPINNER = "Fetching workloads..."


def _csv_names(text: str) -> list[str]:
    return [row["name"] for row in csv.DictReader(text.splitlines())]


def _ndjson_names(text: str) -> list[str]:
    return [json.loads(line)["name"] for line in text.splitlines()]


def _yaml_names(text: str) -> list[str]:
    return [item["name"] for document in yaml.safe_load_all(text) for item in document]


@pytest.mark.parametrize(("options", "names"), [
    (["-o", "csv"], _csv_names),
    (["-o", "json"], lambda text: [item["name"] for item in json.loads(text)]),
    (["--page-all", "--limit", "1", "-o", "csv"], _csv_names),
    (["--page-all", "--limit", "1", "-o", "json"], _ndjson_names),
    (["--page-all", "--limit", "1", "-o", "yaml"], _yaml_names),
], ids=["csv", "json", "every page csv", "every page json", "every page yaml"])
def test_redirected_listing_is_complete(
    options: list[str], names: Callable[[str], list[Any]], tmp_path: Path,
) -> None:
    """`machine list -o csv > out.csv` typed in a terminal: the spinner stays there, the data does not."""
    file = tmp_path / "out"

    run = run_in_terminal([*CONNECTED, "machine", "list", *options], stdout=file)

    assert run.exit_code == 0
    assert _SPINNER in run.output
    assert "vm-web-01" not in run.output
    assert names(file.read_text(encoding="utf-8")) == ["vm-web-01", "CORP-PC-001", "Corp Share"]


@pytest.mark.parametrize("output", ["csv", "json", "yaml"])
def test_data_on_a_terminal_is_not_mixed_with_the_spinner(output: str) -> None:
    run = run_in_terminal([*CONNECTED, "machine", "list", "--page-all", "--limit", "1", "-o", output])

    # What stays of a line is what follows the last time the cursor went back and erased it.
    lines = [line.rpartition("\x1b[2K")[2] for line in run.output.splitlines()]
    data = [line for line in lines if "vm-web-" in line or "Corp Share" in line or line.endswith("---")]
    assert len(data) >= 2
    assert not [line for line in data if _SPINNER in line]


def test_message_during_a_spinner_has_a_line_of_its_own() -> None:
    run = run_in_terminal([*CONNECTED, "machine", "list"])

    lines = [visible(line.rpartition("\x1b[2K")[2]) for line in run.output.splitlines()]
    assert "Connected to apm-server-01 (APM 1.2-71845)" in lines


def test_password_prompt_stays_on_the_terminal_until_it_is_answered() -> None:
    run = run_in_terminal([*WITHOUT_PASSWORD, "machine", "list"], typed=[("Password: ", b"example-password\n")])

    assert visible(run.at_prompt[0]).splitlines()[-1] == "Password: "
    _before, _, after = run.output.partition("Password: ")
    assert _SPINNER in after
    assert run.exit_code == 0
    assert "Showing 3 of 3" in visible(after)


@pytest.mark.parametrize(("output", "load"), [("json", json.loads), ("yaml", yaml.safe_load)])
def test_redirected_sandbox_start_asks_on_the_terminal(
    output: str, load: Callable[[str], Any], tmp_path: Path,
) -> None:
    """`machine sandbox start -o json > out.json`: the question is on the terminal, the file has only the document."""
    file = tmp_path / "out"

    run = run_in_terminal(
        [*CONNECTED, "machine", "sandbox", "start", "vm-web-01", "-o", output],
        typed=[("Start this sandbox? [y/N]: ", b"y\n")], stdout=file,
    )

    assert run.exit_code == 0
    text = file.read_text(encoding="utf-8")
    assert not text[0].isspace()
    assert load(text)["name"] == "drill-01"


@pytest.mark.parametrize(("args", "names"), [
    (["machine", "sandbox", "start", "vm-web-01", "--yes", "-o", "json"], lambda text: [json.loads(text)["name"]]),
    (["machine", "sandbox", "start", "vm-web-01", "--yes", "-o", "yaml"], lambda text: [yaml.safe_load(text)["name"]]),
    (["machine", "list", "-o", "csv"], _csv_names),
], ids=["json", "yaml", "csv under a spinner"])
def test_redirected_command_asks_for_the_password_on_the_terminal(
    args: list[str], names: Callable[[str], list[Any]], tmp_path: Path,
) -> None:
    file = tmp_path / "out"

    run = run_in_terminal(
        [*WITHOUT_PASSWORD, *args], typed=[("Password: ", b"example-password\n")], stdout=file,
    )

    assert run.exit_code == 0
    text = file.read_text(encoding="utf-8")
    assert not text[0].isspace()
    assert names(text)[0] in ("drill-01", "vm-web-01")


def test_redirected_table_does_not_hold_the_password_question(tmp_path: Path) -> None:
    file = tmp_path / "out"

    run_in_terminal(
        [*WITHOUT_PASSWORD, "machine", "list"], typed=[("Password: ", b"example-password\n")], stdout=file,
    )

    text = file.read_text(encoding="utf-8")
    assert "Password" not in text
    assert "Showing 3 of 3" in text


@pytest.mark.parametrize(("args", "question", "message", "exit_code"), [
    ([*CONNECTED, "machine", "cancel", "vm-web-01"], "Confirm? [y/N]: ", "Cancelled.", 4),
    ([*CONNECTED, "config", "clear"], "[y/N]: ", "Cancelled.", 4),
    ([*CONNECTED, "machine", "sandbox", "start", "vm-web-01"], "Start this sandbox? [y/N]: ", "Cancelled.", 4),
    (
        [*CONNECTED, "m365", "exchange", "export", "download", "alice@contoso.com"],
        "Cancel export task on APM? [y/N] ", "Cancelled.", 4,
    ),
    ([*WITHOUT_PASSWORD, "machine", "cancel", "vm-web-01"], "Password: ", "Cancelled.", 4),
    ([*WITHOUT_PASSWORD, "machine", "list"], "Password: ", "Aborted.", 1),
    (["config", "set"], "10443): ", "Aborted.", 1),
], ids=[
    "confirmation in an async command", "confirmation in a sync command",
    "confirmation on stderr", "running export",
    "password in a command that can be cancelled", "password under a spinner", "text",
])
def test_one_ctrl_c_ends_the_command_at_any_question(
    args: list[str], question: str, message: str, exit_code: int,
) -> None:
    run = run_in_terminal(
        args, typed=[(question, CTRL_C)], scenario="interrupted export" if "export" in args else "ready",
    )

    assert run.exit_code == exit_code
    assert visible(run.output).splitlines()[-1].endswith(message)
    assert "Traceback" not in run.output
    assert run.echoes
