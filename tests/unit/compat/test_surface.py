"""The public SDK and CLI surface and the enum codecs match the snapshots, and the description notices every change."""
from __future__ import annotations

import importlib.util
import itertools
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import typer

from tests.compat import describe
from tests.unit.compat._snapshots import assert_no_changes

# ── The frozen surface ────────────────────────────────────────────────────────


def _assert_matches_snapshot(path: Path, description: dict[str, Any]) -> None:
    assert_no_changes(path, describe.diff(describe.load_snapshot(path), description))


def test_sdk_surface_matches_snapshot() -> None:
    _assert_matches_snapshot(describe.SDK_SNAPSHOT, describe.describe_sdk())


def test_cli_surface_matches_snapshot() -> None:
    _assert_matches_snapshot(describe.CLI_SNAPSHOT, describe.describe_cli())


def test_enum_codecs_match_snapshot() -> None:
    lines = describe.diff(describe.load_snapshot(describe.CODEC_SNAPSHOT), describe.describe_codecs())
    if lines:
        pytest.fail(
            f"The raw API values of the SDK enums differ from tests/compat/{describe.CODEC_SNAPSHOT.name}:\n\n"
            f"{describe.format_diff(lines)}\n\n"
            f"If the API uses these values, regenerate the snapshots with\n    {describe.WRITE_COMMAND}",
            pytrace=False,
        )


# ── Sensitivity of the SDK description ────────────────────────────────────────

_SDK_SOURCE = '''
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

__all__ = ["Client", "Color", "ShapeError", "Shapes", "Size", "paint", "LIMIT", "Paint"]

LIMIT = 10


class Color(Enum):
    RED = "red"
    BLUE = "blue"


@dataclass(frozen=True)
class Size:
    width: int
    height: int = 1
    tags: list[str] = field(default_factory=list)


class ShapeError(ValueError):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.shape_id = message


class Hidden:
    def ping(self) -> bool:
        return True


class _Base:
    def close(self) -> None: ...


class Client(_Base):
    version: str

    def __init__(self, host: str) -> None:
        self._host = host

    async def __aenter__(self) -> Client:
        return self

    async def draw(self, color: Color, size: Size, scale: float = 1.0) -> str:
        return ""

    @property
    def hidden(self) -> Hidden:
        return Hidden()

    @classmethod
    def create(cls, host: str) -> Client:
        return cls(host)


class Shapes:
    def __init__(self, session: WebAPISession) -> None:
        self._session = session

    def count(self) -> int:
        return 0


def paint(color: Color = Color.RED) -> None: ...


Paint = Color | Size
'''


@pytest.fixture
def load(tmp_path: Path) -> Callable[[str], ModuleType]:
    """Import source text as the module `synthetic`, from a file so that its source is readable."""
    numbers = itertools.count()

    def _load(source: str) -> ModuleType:
        path = tmp_path / f"synthetic_{next(numbers)}.py"
        path.write_text(source, encoding="utf-8")
        spec = importlib.util.spec_from_file_location("synthetic", path)
        assert spec is not None
        assert spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules["synthetic"] = module
        try:
            spec.loader.exec_module(module)
            return module
        except BaseException:
            del sys.modules["synthetic"]
            raise

    return _load


@pytest.fixture(autouse=True)
def _forget_synthetic_module() -> Any:
    yield
    sys.modules.pop("synthetic", None)


_DRAW = "color: Color, size: Size, scale: float = 1.0"
_DRAW_PATH = "exports.Client.attributes.draw"


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        pytest.param(_DRAW, "colour: Color, size: Size, scale: float = 1.0",
                     f"removed {_DRAW_PATH}.parameters.color", id="renamed-parameter"),
        pytest.param(_DRAW, "size: Size, color: Color, scale: float = 1.0",
                     f"changed {_DRAW_PATH}.parameters (order)", id="reordered-parameters"),
        pytest.param("scale: float = 1.0", "scale: float = 2.0",
                     f"changed {_DRAW_PATH}.parameters.scale.default", id="changed-default"),
        pytest.param("size: Size, scale", "size: Size, *, scale",
                     f"changed {_DRAW_PATH}.parameters.scale.kind", id="keyword-only"),
        pytest.param("scale: float = 1.0", "scale: int = 1.0",
                     f"changed {_DRAW_PATH}.parameters.scale.annotation", id="parameter-annotation"),
        pytest.param("scale: float = 1.0) -> str", "scale: float = 1.0) -> bytes",
                     f"changed {_DRAW_PATH}.returns", id="return-annotation"),
        pytest.param("async def draw", "def draw", f"changed {_DRAW_PATH}.kind", id="async-to-sync"),
        pytest.param("def close", "async def close",
                     "changed exports.Client.attributes.close.kind", id="sync-to-async-inherited"),
        pytest.param("async def draw", "async def _draw", f"removed {_DRAW_PATH}", id="removed-method"),
        pytest.param("def close", "def _close",
                     "removed exports.Client.attributes.close", id="removed-inherited-method"),
        pytest.param("async def __aenter__", "async def _enter",
                     "removed exports.Client.attributes.__aenter__", id="removed-protocol-method"),
        pytest.param("    @classmethod\n    def create(cls", "    def create(cls",
                     "removed exports.Client.attributes.create.binding", id="classmethod-to-method"),
        pytest.param("    @property\n    def hidden", "    def hidden",
                     "changed exports.Client.attributes.hidden.kind", id="property-to-method"),
        pytest.param("def hidden(self) -> Hidden", "def hidden(self) -> object",
                     "changed exports.Client.attributes.hidden.returns", id="property-return-annotation"),
        pytest.param("    version: str\n", "    version: int\n",
                     "changed exports.Client.attributes.version.annotation", id="attribute-annotation"),
        pytest.param("def ping", "def pong",
                     "removed unexported.Client.hidden.attributes.ping", id="reachable-unexported-class"),
        pytest.param("self.shape_id", "self.id",
                     "removed exports.ShapeError.instance_attributes.shape_id", id="instance-attribute"),
        pytest.param("ShapeError(ValueError)", "ShapeError(TypeError)",
                     "removed exports.ShapeError.bases.ValueError", id="exception-base"),
        pytest.param("    height: int = 1\n", "",
                     "removed exports.Size.fields.height", id="removed-field"),
        pytest.param("    width: int\n    height: int = 1\n", "    height: int\n    width: int = 1\n",
                     "changed exports.Size.fields (order)", id="reordered-fields"),
        pytest.param("    width: int\n", "    width: str\n",
                     "changed exports.Size.fields.width.annotation", id="retyped-field"),
        pytest.param("field(default_factory=list)", "field(default_factory=list, init=False)",
                     "changed exports.Size.fields.tags.init", id="field-left-out-of-init"),
        pytest.param("frozen=True", "frozen=False",
                     "changed exports.Size.dataclass.frozen", id="frozen-flag"),
        pytest.param('    BLUE = "blue"\n', "", "removed exports.Color.members.BLUE", id="removed-member"),
        pytest.param('BLUE = "blue"', 'BLUE = "navy"',
                     "changed exports.Color.members.BLUE.value", id="changed-enum-value"),
        pytest.param('"Client", ', "", "removed exports.Client", id="removed-export"),
        pytest.param("color: Color = Color.RED", "color: Color = Color.BLUE",
                     "changed exports.paint.parameters.color.default", id="function-default"),
        pytest.param("LIMIT = 10", "LIMIT = 11", "changed exports.LIMIT.value", id="constant"),
        pytest.param("Paint = Color | Size", "Paint = Color | Client",
                     "changed exports.Paint.value", id="union-alias"),
    ],
)
def test_sdk_description_notices_change(
    load: Callable[[str], ModuleType], old: str, new: str, expected: str
) -> None:
    assert _SDK_SOURCE.count(old) == 1
    before = describe.describe_exports(load(_SDK_SOURCE))
    after = describe.describe_exports(load(_SDK_SOURCE.replace(old, new)))

    changes = [line.split(": ", 1)[0] for line in describe.diff(before, after)]

    assert expected in changes


def test_sdk_description_ignores_internal_changes(load: Callable[[str], ModuleType]) -> None:
    before = describe.describe_exports(load(_SDK_SOURCE))
    after = describe.describe_exports(load(
        _SDK_SOURCE.replace("self._host = host", "self._address = host").replace('return ""', 'return "drawn"')
    ))

    assert describe.diff(before, after) == []


@pytest.mark.parametrize(
    ("old", "new"),
    [
        pytest.param("_Base", "_Core", id="renamed-private-base"),
        pytest.param("session: WebAPISession) -> None", "session: WebAPISession, cache: dict[str, str]) -> None",
                     id="sdk-only-constructor"),
    ],
)
def test_sdk_description_ignores_how_the_sdk_is_built(
    load: Callable[[str], ModuleType], old: str, new: str
) -> None:
    assert old in _SDK_SOURCE
    before = describe.describe_exports(load(_SDK_SOURCE))
    after = describe.describe_exports(load(_SDK_SOURCE.replace(old, new)))

    assert describe.diff(before, after) == []
    assert "close" in before["exports"]["Client"]["attributes"]
    assert "count" in before["exports"]["Shapes"]["attributes"]


# ── Sensitivity of the CLI description ────────────────────────────────────────


def _describe_synthetic_cli(
    *, flag: str = "--limit", default: int = 25, text: str = "Maximum rows.", name: str = "list"
) -> dict[str, Any]:
    app = typer.Typer(name="tool")
    group = typer.Typer()

    @group.command(name, help="List things.")
    def _list(limit: int = typer.Option(default, flag, help=text)) -> None: ...

    app.add_typer(group, name="thing")
    return describe.describe_command(typer.main.get_command(app))


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"flag": "--max"}, "removed commands.thing.commands.list.parameters.limit.opts.--limit"),
        ({"default": 50}, "changed commands.thing.commands.list.parameters.limit.default: \"25\" → \"50\""),
        ({"text": "Row cap."},
         "changed commands.thing.commands.list.parameters.limit.help: \"Maximum rows.\" → \"Row cap.\""),
        ({"name": "ls"}, "removed commands.thing.commands.list"),
    ],
    ids=["renamed-option", "changed-default", "changed-help", "renamed-command"],
)
def test_cli_description_notices_change(change: dict[str, Any], expected: str) -> None:
    changes = describe.diff(_describe_synthetic_cli(), _describe_synthetic_cli(**change))

    assert any(line.startswith(expected) for line in changes)


# ── Failure text ──────────────────────────────────────────────────────────────


def test_format_diff_caps_the_number_of_lines() -> None:
    lines = describe.diff({}, {f"name{i}": i for i in range(45)})

    shown = describe.format_diff(lines).splitlines()

    assert shown[0] == "added name0: 0"
    assert shown[40:] == ["... and 5 more"]


def test_diff_shows_where_long_values_differ() -> None:
    [line] = describe.diff({"help": "x" * 500 + "old"}, {"help": "x" * 500 + "new"})

    old_text, new_text = line.split(" → ")
    assert old_text.endswith('old"')
    assert new_text.endswith('new"')
