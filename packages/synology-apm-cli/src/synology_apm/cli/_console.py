"""What everything the CLI prints through Rich goes through: consoles, markup and its escaping."""
from __future__ import annotations

import re
from typing import TypeAlias

from rich.console import Console
from rich.text import Text

Markup: TypeAlias = str
"""Text that Rich may parse for ``[...]`` styling: written by the CLI, or escaped with ``esc()``.

Annotate a parameter with it when the function puts the argument into markup as it is, and a return
value when callers may do so. ``tests/unit/cli/test_markup_convention.py`` checks both sides.
"""


def make_console(*, stderr: bool = False, soft_wrap: bool = False) -> Console:
    """Create a console; the CLI creates every console here.

    Emoji codes are off, so that ``:name:`` in a value is printed as it is.

    The console keeps reading live COLUMNS/LINES instead of caching them. Rich bakes a fixed
    width/height into the Console at construction time if COLUMNS/LINES happen to already be set in
    os.environ, and never re-reads them afterward — freezing every subsequent render at that value
    regardless of the real terminal size or a caller's env override. Resetting _width/_height to
    None keeps the console dynamic for the life of the process.
    """
    console = Console(stderr=stderr, soft_wrap=soft_wrap, emoji=False)
    console._width = None  # noqa: SLF001 -- rich has no public way to unset it
    console._height = None  # noqa: SLF001 -- rich has no public way to unset it
    return console


# A style tag without effect. Rich looks for tags and escapes only between two tags, so nothing on
# one side of it combines with what is on the other.
_SEPARATOR = "[none][/none]"

# Where Rich could see a tag or an escape begin: a bracket before a character that can start a tag,
# and backslashes before a bracket. At the end of the value the character that follows is unknown.
_SPECIAL_RE = re.compile(r"\\+(?=\[|\Z)|\[(?=[a-z#/@]|\Z)")


# C0 controls (with tab and line breaks), DEL and C1 controls.
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def printable(value: str) -> str:
    """Show each control character of a value as an escape such as ``\\x1b``.

    A terminal would obey it: colours, the window title, the cursor. ``esc()`` includes this; call it
    for a value in text that is printed as it is, such as a question.
    """
    return _CONTROL_RE.sub(lambda m: f"\\x{ord(m[0]):02x}", value)


def esc(value: str) -> Markup:
    """Escape a value for use in markup, so that it is printed literally whatever surrounds it.

    Its control characters are shown as by ``printable()``.

    Unlike ``rich.markup.escape()``, this also holds for a value that ends in a backslash, or whose
    bracket would be closed by the text after it.
    """
    # Backslashes directly before a tag are halved by Rich.
    return _SPECIAL_RE.sub(lambda m: (m[0] * 2 if m[0][0] == "\\" else m[0]) + _SEPARATOR, printable(value))


def pad(text: Markup, width: int) -> Markup:
    """Add spaces after markup until it is ``width`` columns wide on the terminal.

    A format such as ``{text:<20}`` counts the characters of tags and escapes, which are not shown.
    """
    return text + " " * (width - Text.from_markup(text, emoji=False).cell_len)
