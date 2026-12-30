"""Unit tests for synology_apm.cli._render: tables, CSV rows and detail views made from their descriptions."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import pytest
from rich.console import Console, RenderableType

from synology_apm.cli._console import esc
from synology_apm.cli._render import (
    Column,
    Field,
    build_table,
    csv_row_function,
    field_rows,
    print_fields,
    print_rows,
    without,
)
from synology_apm.cli.output import ListOutputFormat, dispatch_list_output


@dataclass(frozen=True)
class _Disk:
    name: str
    size: int | None = None


_COLUMNS: tuple[Column[_Disk], ...] = (
    Column(None, csv=("id", lambda d: f"id-{d.name}")),
    Column("Name", lambda d: d.name, {"min_width": 8}, csv=("name", lambda d: d.name)),
    Column("State", markup=lambda d: "[green]ok[/green]"),
    Column("Size", lambda d: f"{d.size} GB" if d.size else None, verbose_only=True, csv=("size", lambda d: d.size)),
)


def _lines(renderable: RenderableType, *, colour: bool = False) -> list[str]:
    console = Console(width=80, force_terminal=colour, color_system="standard" if colour else None)
    with console.capture() as capture:
        console.print(renderable)
    return [line.rstrip() for line in capture.get().splitlines()]


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.replace("┃", "│").split("│")]


# ── build_table ───────────────────────────────────────────────────────────────


def test_table_has_the_columns_with_a_header_that_are_not_verbose_only() -> None:
    lines = _lines(build_table(_COLUMNS, [_Disk("sda", 5)]))

    assert _cells(lines[0]) == ["Name", "State"]
    assert _cells(lines[2]) == ["sda", "ok"]


def test_verbose_table_has_the_verbose_columns_in_their_place() -> None:
    lines = _lines(build_table(_COLUMNS, [_Disk("sda", 5), _Disk("sdb")], verbose=True))

    assert _cells(lines[0]) == ["Name", "State", "Size"]
    assert _cells(lines[2]) == ["sda", "ok", "5 GB"]
    assert _cells(lines[3]) == ["sdb", "ok", "-"]


@pytest.mark.parametrize("name", ["srv[prod]", "a[/b]", "[red]x[/red]", "back\\"])
def test_text_is_printed_literally(name: str) -> None:
    assert _cells(_lines(build_table(_COLUMNS, [_Disk(name)]))[2])[0] == name


def test_markup_is_styled() -> None:
    assert "\x1b[32mok\x1b[0m" in _lines(build_table(_COLUMNS, [_Disk("sda")]), colour=True)[2]


def test_table_of_an_empty_list_has_only_the_header() -> None:
    lines = _lines(build_table(_COLUMNS, []))

    assert _cells(lines[0]) == ["Name", "State"]
    assert len(lines) == 2


def test_column_options_reach_the_table() -> None:
    assert _lines(build_table(_COLUMNS, [_Disk("sda")]))[0].index("┃") == 10  # 8 characters between two spaces


def test_getter_is_called_once_per_item_in_order() -> None:
    seen: list[str] = []

    def name(disk: _Disk) -> str:
        seen.append(disk.name)
        return disk.name

    columns: Sequence[Column[_Disk]] = (Column("Name", name),)

    build_table(columns, [_Disk("b"), _Disk("a")])

    assert seen == ["b", "a"]


def test_column_with_a_header_needs_a_getter() -> None:
    columns: Sequence[Column[_Disk]] = (Column("Name"),)

    with pytest.raises(TypeError, match="text or a markup getter"):
        build_table(columns, [_Disk("sda")])


def test_without_leaves_out_one_column() -> None:
    lines = _lines(build_table(without(_COLUMNS, "State"), [_Disk("sda", 5)], verbose=True))

    assert _cells(lines[0]) == ["Name", "Size"]
    assert _cells(lines[2]) == ["sda", "5 GB"]


def test_without_refuses_an_unknown_header() -> None:
    with pytest.raises(ValueError, match="No column 'Status'"):
        without(_COLUMNS, "Status")


# ── csv_row_function ──────────────────────────────────────────────────────────


def test_csv_row_has_every_key_in_order_with_raw_values() -> None:
    row = csv_row_function(_COLUMNS)(_Disk("srv[prod]", 0))

    assert list(row.items()) == [("id", "id-srv[prod]"), ("name", "srv[prod]"), ("size", 0)]


def test_csv_header_is_the_declared_keys_even_when_values_are_missing(capsys: pytest.CaptureFixture[str]) -> None:
    disks = [_Disk("sda"), _Disk("sdb", 5)]

    dispatch_list_output(disks, ListOutputFormat.CSV, vars, csv_row_function(_COLUMNS))

    assert capsys.readouterr().out == "id,name,size\nid-sda,sda,\nid-sdb,sdb,5\n"


# ── Detail views ──────────────────────────────────────────────────────────────


_FIELDS: tuple[Field[_Disk], ...] = (
    Field("Name", lambda d: d.name),
    Field("Size", lambda d: str(d.size), shown=lambda d: d.size is not None),
    Field("State", markup=lambda d: "[green]ok[/green]"),
)


def test_field_rows_leave_out_what_the_item_does_not_have() -> None:
    assert field_rows(_FIELDS, _Disk("sda")) == [("Name", "sda"), ("State", "[green]ok[/green]")]
    assert field_rows(_FIELDS, _Disk("", 5)) == [("Name", "-"), ("Size", "5"), ("State", "[green]ok[/green]")]


def test_print_fields_aligns_values_and_separates_blocks() -> None:
    console = Console(width=80, color_system=None)
    with console.capture() as capture:
        print_fields(console, _Disk("a[/b]", 5), _FIELDS[:2], _FIELDS[2:], width=8, indent=2)

    assert capture.get().splitlines() == ["  Name:   a[/b]", "  Size:   5", "", "  State:  ok"]


def test_values_align_after_a_label_with_escaped_or_styled_text() -> None:
    console = Console(width=80)
    with console.capture() as capture:
        print_rows(console, [(esc("NIC [a]"), "net-1"), ("[bold]Disk[/bold]", "sata")], width=10)

    assert capture.get().splitlines() == ["NIC [a]:  net-1", "Disk:     sata"]


def test_print_rows_does_not_shorten_a_long_label() -> None:
    console = Console(width=80, color_system=None)
    with console.capture() as capture:
        print_rows(console, [("Serial Number", "SN001")], width=6)

    assert capture.get() == "Serial Number:SN001\n"
