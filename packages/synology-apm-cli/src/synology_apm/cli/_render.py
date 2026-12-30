"""Declared tables and detail views: what a resource shows, and the functions that print it.

A list command declares its columns once, as a sequence of `Column`: `build_table()` makes the table
from it, with or without the verbose columns, and `csv_row_function()` the CSV row. A detail view
declares its ``Label: value`` lines as `Field`s, which `print_fields()` prints.

Both get what they show from the item in one of two ways: `text` returns a value, which is escaped
here ("-" when it is missing or empty), and `markup` returns Rich markup written by the CLI, which
is used as it is.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Generic, TypedDict, TypeVar

from rich.console import Console
from rich.table import Table

from synology_apm.cli._console import Markup, pad
from synology_apm.cli.output import cell, new_table

T = TypeVar("T")
T_contra = TypeVar("T_contra", contravariant=True)


class ColumnOptions(TypedDict, total=False):
    """The options of ``rich.table.Table.add_column()`` the CLI's tables use."""

    style: str
    width: int
    min_width: int
    ratio: int
    no_wrap: bool


@dataclass(frozen=True)
class Column(Generic[T_contra]):
    """One column of a listing, in its table, its CSV output or both.

    Attributes:
        header:       Header in the table; None for a column of the CSV output only.
        text:         Gets the cell as a value.
        options:      Rich's options of the column.
        markup:       Gets the cell as markup, instead of ``text``.
        verbose_only: Whether the table has the column only with --verbose.
        csv:          Key in the CSV output and the getter of its raw value; None for a column of
                      the table only. The CSV output has every key, with and without --verbose.
    """

    header: Markup | None
    text: Callable[[T_contra], str | None] | None = None
    options: ColumnOptions = field(default_factory=ColumnOptions)
    markup: Callable[[T_contra], Markup] | None = None
    verbose_only: bool = False
    csv: tuple[str, Callable[[T_contra], Any]] | None = None


@dataclass(frozen=True)
class Field(Generic[T_contra]):
    """One ``Label: value`` line of a detail view.

    Attributes:
        label:  The label, without its colon.
        text:   Gets the value.
        markup: Gets the value as markup, instead of ``text``.
        shown:  Whether an item has the line; None when every item has it.
    """

    label: Markup
    text: Callable[[T_contra], str | None] | None = None
    markup: Callable[[T_contra], Markup] | None = None
    shown: Callable[[T_contra], bool] | None = None


def _value(
    item: T, text: Callable[[T], str | None] | None, markup: Callable[[T], Markup] | None
) -> Markup:
    if markup is not None:
        return markup(item)
    if text is None:
        raise TypeError("A column or field needs a text or a markup getter.")
    return cell(text(item))


# ── Listings ──────────────────────────────────────────────────────────────


def build_table(
    columns: Sequence[Column[T]], items: Sequence[T], *, verbose: bool = False, expand: bool = False
) -> Table:
    """Make the table of a listing. Each getter is called once per item, in the order of the items."""
    shown = [column for column in columns if column.header is not None and (verbose or not column.verbose_only)]
    table = new_table(expand=expand)
    for column in shown:
        table.add_column(column.header or "", **column.options)
    for item in items:
        table.add_row(*[_value(item, column.text, column.markup) for column in shown])
    return table


def without(columns: Sequence[Column[T]], header: str) -> Sequence[Column[T]]:
    """The columns except the one with the given header, for a table that does not always have it."""
    kept = [column for column in columns if column.header != header]
    if len(kept) == len(columns):
        raise ValueError(f"No column {header!r}")
    return kept


def csv_row_function(columns: Sequence[Column[T]]) -> Callable[[T], dict[str, Any]]:
    """The function that makes the CSV row of an item: every key of the columns, in their order.

    A missing value (None) is an empty string.
    """
    declared = [column.csv for column in columns if column.csv is not None]

    def to_csv_row(item: T) -> dict[str, Any]:
        values = {key: get(item) for key, get in declared}
        return {key: "" if value is None else value for key, value in values.items()}

    return to_csv_row


# ── Detail views ──────────────────────────────────────────────────────────


def field_rows(fields: Sequence[Field[T]], item: T) -> list[tuple[Markup, Markup]]:
    """The (label, value) pairs of the fields an item has."""
    return [
        (line.label, _value(item, line.text, line.markup))
        for line in fields if line.shown is None or line.shown(item)
    ]


def print_rows(console: Console, rows: Sequence[tuple[Markup, Markup]], *, width: int, indent: int = 0) -> None:
    """Print ``Label: value`` lines; the values start ``width`` characters after the labels do."""
    for label, value in rows:
        console.print(f"{' ' * indent}{pad(label + ':', width)}{value}")


def print_fields(console: Console, item: T, *blocks: Sequence[Field[T]], width: int, indent: int = 0) -> None:
    """Print the fields of an item, with an empty line between two blocks."""
    for number, fields in enumerate(blocks):
        if number:
            console.print()
        print_rows(console, field_rows(fields, item), width=width, indent=indent)
