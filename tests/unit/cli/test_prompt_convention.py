"""Convention: only ``cli/_prompt.py`` asks the user, so that what ``--no-input`` means has one place.

Every other CLI module asks through that module, imported as a module: ``_prompt.confirm()``. A
question put in any other way fails here: through Typer or Click, Rich, ``getpass``, ``input()``,
standard input or its file descriptor, or an option that prompts for its own value.

The confirmation that ``--yes`` skips is asked with ``_prompt.confirm_action()``, which is what refuses
it with ``--no-input``: ``_prompt.confirm(..., abort=True)`` fails here too.
"""
from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

import pytest

import synology_apm.cli

_ROOT = Path(synology_apm.cli.__file__).parent
_PROMPT_MODULE = "_prompt"

_ASKING_NAMES = {
    "confirm", "confirm_action", "confirm_or_no", "prompt", "input", "getpass", "getchar", "pause", "stdin",
}
_ASKING_MODULES = {"click", "getpass", "rich.prompt"}
# Functions of `os`, `io` and the builtins that read from, or open, the file descriptor given first.
_OPENING_NAMES = {"open", "fdopen", "FileIO", "read", "readv", "dup"}


def _violations(source: str) -> list[str]:
    return [f"{node.lineno}: {ast.unparse(node)}" for node in _asking_nodes(ast.parse(source))]


def _is_descriptor_0(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and type(node.value) is int and node.value == 0


def _asking_nodes(tree: ast.Module) -> Iterator[ast.expr | ast.stmt]:
    options = {"Option"} | {
        alias.asname or alias.name
        for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) for alias in node.names if alias.name == "Option"
    }
    for node in ast.walk(tree):
        match node:
            case ast.Call(func=ast.Attribute(value=ast.Name(id=owner), attr="confirm"), keywords=keywords) if (
                owner == _PROMPT_MODULE and any(keyword.arg == "abort" for keyword in keywords)
            ):
                yield node
            case ast.Attribute(value=ast.Name(id=owner), attr=name) if name in _ASKING_NAMES:
                if owner != _PROMPT_MODULE:
                    yield node
            case ast.Attribute(attr=name) if name in _ASKING_NAMES:
                yield node
            case ast.Name(id="input", ctx=ast.Load()):
                yield node
            case ast.Import(names=names) if any(alias.name in _ASKING_MODULES for alias in names):
                yield node
            case ast.ImportFrom(module=module, names=names) if module in _ASKING_MODULES or any(
                alias.name in _ASKING_NAMES or f"{module}.{alias.name}" in _ASKING_MODULES for alias in names
            ):
                yield node
            case ast.Call(
                func=ast.Attribute(attr=name) | ast.Name(id=name), args=args, keywords=keywords,
            ) if (
                (name in options and any(keyword.arg == "prompt" for keyword in keywords))
                or (name in _OPENING_NAMES and any(
                    map(_is_descriptor_0, [*args[:1], *(k.value for k in keywords if k.arg in ("file", "fd"))])
                ))
            ):
                yield node


def test_only_the_prompt_module_asks() -> None:
    violations = {
        str(path.relative_to(_ROOT)): found
        for path in sorted(_ROOT.rglob("*.py"))
        if path.stem != _PROMPT_MODULE and (found := _violations(path.read_text(encoding="utf-8")))
    }

    assert violations == {}


def test_the_prompt_module_itself_is_recognized_as_asking() -> None:
    assert _violations((_ROOT / f"{_PROMPT_MODULE}.py").read_text(encoding="utf-8")) != []


@pytest.mark.parametrize(
    "source",
    [
        "typer.confirm('Sure?')",
        "typer.prompt('Name')",
        "ask = typer.confirm",
        "from typer import confirm",
        "import click",
        "from click import prompt",
        "from rich.prompt import Confirm",
        "from rich import prompt",
        "console.input('Name: ')",
        "self.console.input('Name: ')",
        "input('Name: ')",
        "import getpass",
        "from getpass import getpass",
        "typer.getchar()",
        "sys.stdin.readline()",
        "typer.Option(None, '--name', prompt=True)",
        "from synology_apm.cli._prompt import confirm",
        "from synology_apm.cli._prompt import confirm_action",
        "from synology_apm.cli._prompt import confirm_or_no",
        "_prompt.confirm(options, 'Sure?', abort=True)",
        "from typer import Option\nOption(None, '--name', prompt=True)",
        "from typer import Option as O\nO(None, '--name', prompt='Name')",
        "open(0)",
        "io.open(0, encoding='utf-8')",
        "open(file=0)",
        "os.fdopen(0)",
        "os.read(0, 100)",
        "from os import read\nread(0, 100)",
    ],
)
def test_check_finds_violation(source: str) -> None:
    assert len(_violations(source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        "from synology_apm.cli import _prompt\n_prompt.confirm_action(options, 'Sure?')",
        "_prompt.confirm(options, 'Skip?', default=True)",
        "_prompt.prompt(options, 'Password', hide_input=True)",
        "context.no_input",
        "typer.Option(None, '--name', help='Name')",
        "from typer import Option\nOption(0, '--port', help='Port')",
        "open('0')",
        "file.read(100)",
    ],
)
def test_check_accepts(source: str) -> None:
    assert _violations(source) == []
