"""Every value from the API, the config file or the command line is printed literally.

The commands and modes are those of the public surface guard. Each mode runs twice: with its
ordinary values, and with ``_HOSTILE`` appended to every value, which Rich would take for styling
and an emoji code, and the terminal for control sequences. Without that text the second output must
equal the first, so each value is printed in full wherever it appears. Text for people shows its
control characters as escapes, and never sends one to the terminal; JSON, YAML and CSV keep them.

Not changed are enum values, numbers, ``_KEPT_FIELDS``, what the user types at a prompt, and
arguments the CLI parses (``--nic``, ``--status``, ...); wrong ones among the latter have a test of
their own.
"""
from __future__ import annotations

import contextlib
import csv
import dataclasses
import functools
import json
import re
import shutil
import sys
from collections.abc import Callable, Iterator, Mapping
from enum import Enum
from io import StringIO
from pathlib import Path
from typing import Any
from unittest.mock import patch

import keyring
import pytest
import yaml
from rich.console import Console
from typer.testing import Result

from synology_apm.sdk import APIError, SandboxSettings, SandboxSettingsError, SiteInfo
from tests.compat import cli_actions, cli_output, describe
from tests.compat import representatives as models
from tests.compat.cli_output import Mode
from tests.unit.cli.conftest import invoke_cli
from tests.unit.client_double import make_mock_client

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="the local timezone of a process cannot be set on Windows",
)

_CONTROLS = "\x1b[31m\x7f\x9b0m"
_HOSTILE = f"a[/b] [red]c :smile: d{_CONTROLS}"
_HOSTILE_FILE = f"a[red]c :smile: d{_CONTROLS}"  # a file name cannot hold a slash
_SAFE_NAME = re.sub(r"[^\w.-]", "_", _HOSTILE)  # what is left of it in a generated file name


def _shown(text: str) -> str:
    """How a text appears in output for people."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f]", lambda match: f"\\x{ord(match[0]):02x}", text)


# Wide enough for every table at its natural width with the longer values.
_WIDTH = 4000

_LEAVES = cli_output.leaf_commands(describe.describe_cli())

# Options that take any text, besides the NAME argument.
_TEXT_OPTIONS = {
    "--id", "--workload-id", "--version-id", "--namespace", "--tenant-id", "--domain", "--plan", "--profile",
    "--username", "--host", "--location-id", "--export-name",
}
_KEPT_FIELDS = {
    (SiteInfo, "port"),  # decides whether the management URL shows it
    (SandboxSettings, "name"),  # may not hold brackets
}
_UUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def _map_text(value: Any, change: Callable[[str], str]) -> Any:
    """Change every text in a model, exception or container, except enum values and type names."""
    if isinstance(value, Enum):
        return value
    if isinstance(value, str):
        return change(value) if value else value
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.replace(value, **{
            field.name: _map_text(getattr(value, field.name), change)
            for field in dataclasses.fields(value) if field.init and (type(value), field.name) not in _KEPT_FIELDS
        })
    if isinstance(value, tuple) and hasattr(value, "_fields"):
        return type(value)(*(_map_text(item, change) for item in value))
    if isinstance(value, (list, tuple)):
        return type(value)(_map_text(item, change) for item in value)
    return value


_make_hostile = functools.partial(_map_text, change=lambda text: text + _HOSTILE)
_restore = functools.partial(_map_text, change=lambda text: text.removesuffix(_HOSTILE))


def _make_hostile_error(exc: Exception) -> Exception:
    """A copy of an SDK exception with other texts; the kind of resource and the setting stay."""
    if isinstance(exc, SandboxSettingsError):
        return SandboxSettingsError(_make_hostile(exc.message), field=exc.field, other_field=exc.other_field)
    if isinstance(exc, OSError):
        return OSError(exc.errno, _make_hostile(exc.strerror))
    copy = type(exc).__new__(type(exc), *_make_hostile(exc.args))
    copy.__dict__.update({
        name: value if name == "resource_type" else _make_hostile(value) for name, value in vars(exc).items()
    })
    return copy


class _HostileClient:
    """Passes calls on to a client double, with the texts in the answers changed.

    The double knows the ordinary values, so the change is undone in the arguments.
    """

    def __init__(self, double: Any) -> None:
        self._double = double

    def __getattr__(self, name: str) -> Any:
        attribute = getattr(self._double, name)
        if not callable(attribute):
            return _HostileClient(attribute)

        def restored(args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
            return attribute(*_restore(args), **{key: _restore(value) for key, value in kwargs.items()})

        async def call_async(*args: Any, **kwargs: Any) -> Any:
            try:
                return _make_hostile(await restored(args, kwargs))
            except Exception as exc:
                raise _make_hostile_error(exc) from exc

        def call(*args: Any, **kwargs: Any) -> Any:
            return restored(args, kwargs)  # a context manager

        return call if name == "open_vnc_bridge" else call_async


def _hostile_arguments(path: str, args: list[str]) -> list[str]:
    """Append the text to NAME and to the values of ``_TEXT_OPTIONS``."""
    takes_value = {
        option: parameter["type"] != "boolean"
        for parameter in _LEAVES[path]["parameters"] for option in parameter["opts"]
    }
    result = []
    option = ""
    for arg in args:
        if option:
            is_text = option in _TEXT_OPTIONS and not (option == "--plan" and _UUID.fullmatch(arg))
            result.append(
                arg + _HOSTILE_FILE if option in ("--filename", "-f") else arg + _HOSTILE if is_text else arg
            )
            option = ""
        elif arg.startswith("-"):
            result.append(arg)
            option = arg if takes_value.get(arg) else ""
        else:
            result.append(arg + _HOSTILE)
    return result


@contextlib.contextmanager
def _hostile_context(mode: Mode) -> Iterator[None]:
    """The context of a mode; a file it creates and the OS keyring are found under the changed names."""
    with mode.context():
        for file in list(Path().iterdir()):
            shutil.copy(file, file.name + _HOSTILE_FILE)
        with contextlib.ExitStack() as stack:
            for name in ("get_password", "set_password", "delete_password"):
                function = getattr(keyring, name)
                stack.enter_context(patch.object(
                    keyring, name, lambda *args, function=function: function(*_restore(args)),
                ))
            yield


def _hostile_profiles() -> dict[str, Any]:
    return {
        kind: {
            name if name == "default" else _make_hostile(name): _make_hostile(profile)
            for name, profile in profiles.items()
        }
        for kind, profiles in cli_output._PROFILES.items()
    }


def _run(path: str, mode: Mode, *, hostile: bool) -> tuple[Result, str]:
    """Run a command; return its result, and its exit code and output as the guard records them."""
    results = []

    def invoke(client: Any, args: list[str], **kwargs: Any) -> Result:
        if hostile:
            prefix = len(args) - len(mode.args)
            client = _HostileClient(client)
            # The command's own arguments, and the values of the global options before it.
            args = [
                arg + _HOSTILE if option in _TEXT_OPTIONS else arg
                for option, arg in zip(["", *args], args[:prefix], strict=False)
            ] + _hostile_arguments(path, args[prefix:])
        results.append(invoke_cli(client, args, **kwargs))
        return results[0]

    context = functools.partial(_hostile_context, mode) if hostile else mode.context
    profiles = _hostile_profiles() if hostile else {}
    with (
        patch.object(cli_output, "invoke_cli", invoke),
        patch.dict(cli_output._PROFILES, profiles),
    ):
        # Raises for a traceback.
        text = cli_output.describe_output(path, {"": dataclasses.replace(mode, context=context, width=_WIDTH)})[""]
    return results[0], text


def _without_hostile(text: str) -> str:
    """The text as with ordinary values, apart from its layout and shell quotes."""
    for added in (_HOSTILE, _HOSTILE_FILE, _SAFE_NAME):
        # As text for people, as CSV, and as JSON.
        for form in (_shown(added), added, json.dumps(added)[1:-1], json.dumps(added, ensure_ascii=False)[1:-1]):
            text = text.replace(form, "")
    return re.sub(r"\s+", " ", re.sub("([─━])+", r"\1", text)).replace("'", "")


def _texts(document: Any) -> Iterator[str]:
    if isinstance(document, str):
        yield document
    elif isinstance(document, Mapping):
        for value in document.values():
            yield from _texts(value)
    elif isinstance(document, list):
        for item in document:
            yield from _texts(item)


@pytest.mark.parametrize("path", cli_actions.covered_commands())
def test_values_are_printed_literally(path: str) -> None:
    appeared = False
    for name, mode in cli_actions.modes_of(path, _LEAVES[path]).items():
        ordinary, ordinary_text = _run(path, mode, hostile=False)
        hostile, hostile_text = _run(path, mode, hostile=True)

        assert hostile.exit_code == ordinary.exit_code, f"[{name}] {hostile_text}"
        if "yaml" in mode.args:
            documents = list(yaml.safe_load_all(hostile.stdout))
            restored = json.loads(json.dumps(documents, default=str).replace(json.dumps(_HOSTILE)[1:-1], ""))
            expected = json.loads(json.dumps(list(yaml.safe_load_all(ordinary.stdout)), default=str))
            assert restored == expected, f"[{name}]"
            assert _without_hostile(hostile.stderr) == _without_hostile(ordinary.stderr), f"[{name}]"
            appeared |= any(_HOSTILE in text for text in _texts(documents))
        else:
            assert _without_hostile(hostile_text) == _without_hostile(ordinary_text), f"[{name}]"
            is_data = "json" in mode.args or "csv" in mode.args
            for_people = hostile.stderr if is_data else hostile.output
            assert not re.search(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]", for_people), f"[{name}] {for_people!r}"
            appeared |= _shown(_HOSTILE) in for_people or _shown(_HOSTILE_FILE) in for_people
    assert appeared


# ── What those runs leave out ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    "args",
    [
        ("machine", "list", "--type"),
        ("machine", "list", "--status"),
        ("machine", "list", "--verify-status"),
        ("plan", "protection", "list", "--category"),
        ("log", "drive", "list", "apm-server-01", "--level"),
        ("machine", "sandbox", "start", "vm-web-01", "--video-card"),
        ("machine", "sandbox", "start", "vm-web-01", "--nic"),
        ("machine", "sandbox", "start", "vm-web-01", "--disk"),
    ],
    ids=lambda args: " ".join(args),
)
@pytest.mark.parametrize("value", ["[/red]", _HOSTILE])
def test_rejected_option_value_is_printed_literally(args: tuple[str, ...], value: str) -> None:
    with cli_output.fixed_environment(width=_WIDTH):
        result = invoke_cli(make_mock_client(), [*args, value])

    assert result.exit_code == 2
    assert _shown(value) in result.stderr


def test_rejected_time_is_printed_literally() -> None:
    with cli_output.fixed_environment(width=_WIDTH):
        result = invoke_cli(make_mock_client(), ["activity", "backup", "list", "--since", _HOSTILE])

    assert result.exit_code == 2
    assert f"Cannot parse time format: {_HOSTILE!r}." in result.stderr


def test_download_progress_shows_the_file_name_literally(tmp_path: Path) -> None:
    client = cli_output._make_client("items", "every field", cli_actions._ready)
    terminal = Console(file=StringIO(), force_terminal=True, width=300, emoji=False, _environ={"TERM": "xterm"})
    file = tmp_path / f"mailbox{_HOSTILE_FILE}.pst"
    with patch("synology_apm.cli.commands.m365_export.make_console", return_value=terminal):
        result = invoke_cli(client, ["m365", "exchange", "export", "download", "alice@contoso.com", "-f", str(file)])

    assert result.exit_code == 0, result.output
    assert f"Downloading {_shown(str(file))}..." in terminal.file.getvalue()  # type: ignore[attr-defined]


def test_failed_connection_message_is_printed_literally() -> None:
    message = f"Cannot connect {_HOSTILE}"
    with cli_output.fixed_environment(width=_WIDTH), cli_actions._settings(APIError(message)):
        result = invoke_cli(
            make_mock_client(),
            ["config", "set", "--host", "apm.corp.com", "--username", "admin"], input="secret\nn\n",
        )

    assert result.exit_code == 0, result.output
    assert f"Could not verify the connection: {_shown(message)}\n" in result.stderr


@pytest.mark.parametrize("name", ["srv[prod", "srv[", "C:\\", "C:\\\\", "\\[red]", "a [b [c] d", "[1]"])
def test_name_that_other_text_could_complete_is_printed_literally(name: str) -> None:
    client = make_mock_client()
    client.machine.workloads.get.return_value = dataclasses.replace(
        models.MACHINE_WORKLOADS["vm"], name=name, namespace="b] c",
    )
    with cli_output.fixed_environment(width=_WIDTH):
        result = invoke_cli(
            client, ["machine", "cancel", "--id", "x", "--namespace", "y"], input="y\n",
        )

    assert result.exit_code == 0, result.output
    assert f"  Workload:  {name} (Virtual Machine)\n" in result.stderr
    assert f"Backup cancelled: {name}\n" in result.stdout


@pytest.mark.parametrize(("name", "shown"), [
    ("two\nlines\r", r"two\x0alines\x0d"),
    ("a\tb", r"a\x09b"),
    ("\x1b[31mred\x1b[0m", r"\x1b[31mred\x1b[0m"),
    ("\x1b]0;title\x07", r"\x1b]0;title\x07"),
    ("\x9b31m\x85\x7f\x00", r"\x9b31m\x85\x7f\x00"),
    ("x[re\nd]", r"x[re\x0ad]"),
    ("Zoe\u0308 \u202eabc\u202c \u6771\u4eac \u200d", "Zoe\u0308 \u202eabc\u202c \u6771\u4eac \u200d"),
], ids=["line breaks", "tab", "colour", "title", "C1, DEL and NUL", "in a tag", "combining and bidirectional"])
def test_control_characters_are_shown_in_text_and_kept_in_data(name: str, shown: str) -> None:
    client = make_mock_client()
    client.machine.workloads.list.return_value = (
        [dataclasses.replace(models.MACHINE_WORKLOADS["vm"], name=name)], 1,
    )
    client.machine.workloads.get.return_value = dataclasses.replace(models.MACHINE_WORKLOADS["vm"], name=name)
    direct = ["--id", "x", "--namespace", "y"]
    with cli_output.fixed_environment(width=_WIDTH):
        table = invoke_cli(client, ["machine", "list"])
        detail = invoke_cli(client, ["machine", "get", *direct])
        question = invoke_cli(client, ["machine", "cancel", *direct], input="n\n")
        documents = {
            output: invoke_cli(client, ["machine", "list", "-o", output]).stdout for output in ("json", "yaml", "csv")
        }

    assert table.stdout.splitlines()[2].startswith(f" {shown} ")
    assert f"Workload: {shown}\n" in detail.stdout
    assert f"  Workload:  {shown} (Virtual Machine)\n" in question.stderr
    assert json.loads(documents["json"])[0]["name"] == name
    assert yaml.safe_load(documents["yaml"])[0]["name"] == name
    assert next(csv.DictReader(StringIO(documents["csv"], newline="")))["name"] == name
