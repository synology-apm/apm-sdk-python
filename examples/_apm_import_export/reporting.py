"""What an import prints about its entries: tables, status lines and counts."""
from __future__ import annotations

import sys
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass
class ItemResult:
    """The outcome of one entry of an import."""
    name: str
    type: str
    shown_as: str     # how the status line names the entry
    action: str       # "create" | "overwrite" | "skip" | "error"
    result: str       # "ok" | "skipped" | "failed"
    message: str = ""  # why it failed, or a warning when the result is "ok"


def status_line(result: ItemResult) -> str:
    """The line printed for one entry once it has been applied."""
    if result.result == "ok":
        status = f"ok (warning: {result.message})" if result.message else "ok"
    elif result.result == "failed":
        status = f"failed: {result.message}"
    else:
        status = "skipped"
    return f"  [{result.action}] {result.shown_as}... {status}"


def result_cell(result: ItemResult) -> str:
    """The Result column of the final summary table."""
    if result.result == "ok" and result.message:
        return f"ok (warning: {result.message})"
    if result.result == "failed" and result.message:
        return f"failed: {result.message}"
    return result.result


def print_table(rows: Sequence[tuple[str, ...]], headers: tuple[str, ...]) -> None:
    all_rows: list[tuple[str, ...]] = [headers, *rows]
    widths = [max(len(r[i]) for r in all_rows) for i in range(len(headers))]
    sep = "  ".join("-" * w for w in widths)
    for i, row in enumerate(all_rows):
        print("  ".join(row[j].ljust(widths[j]) for j in range(len(headers))), file=sys.stderr)
        if i == 0:
            print(sep, file=sys.stderr)
