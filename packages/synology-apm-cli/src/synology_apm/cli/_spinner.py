"""The spinner shown on stderr during API calls, and taking it away for as long as something else needs the terminal.

While a spinner is displayed Rich redraws its line several times a second and replaces ``sys.stdout``
with an object that writes to the spinner's console.
"""
from __future__ import annotations

import contextlib
from collections.abc import Iterator

from rich.status import Status
from rich.text import Text

from synology_apm.cli.errors import err_console

_displayed: list[Status] = []
"""The spinners displayed now, outermost first."""


@contextlib.contextmanager
def api_spinner(message: str = "Loading...") -> Iterator[None]:
    """Show a transient spinner on stderr while waiting for API responses.

    Automatically suppressed when stderr is not a TTY (CI, piped output). It is on the console that
    messages are printed with, so that Rich prints a message above it.
    """
    with err_console.status(Text(message, style="dim")) as status:
        _displayed.append(status)
        try:
            yield
        finally:
            _displayed.remove(status)


@contextlib.contextmanager
def without_spinner() -> Iterator[None]:
    """Take the displayed spinners off the terminal for the duration of the block."""
    suspended = _displayed.copy()
    _displayed.clear()
    for status in reversed(suspended):
        status.stop()
    try:
        yield
    finally:
        for status in suspended:
            status.start()
        _displayed.extend(suspended)
