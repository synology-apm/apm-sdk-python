"""Asking the user: every confirmation and every prompt of the CLI goes through this module.

Nothing is asked with ``--no-input``. What happens instead is decided here for the questions that commands
share: ``confirm_action()`` and ``confirm_overwrite()`` end the command with an error that names
``--yes``, and ``confirm_or_no()`` means no. For ``confirm()`` and ``prompt()`` it differs from question
to question (an error naming the missing option, or a default), so the caller handles it before it asks.

A question may be asked while a spinner is displayed, as ``get_client()`` does for the password: the
spinner is taken off the terminal until the answer is given. The caller cannot do that, since the
spinner belongs to a command further out that does not know whether something will be asked.

Questions are asked in the main thread and block the event loop: nothing else of a command runs
meanwhile, and only there can Ctrl+C interrupt the reading of the answer.
"""
from __future__ import annotations

import contextlib
import signal
import sys
from collections.abc import Iterator
from typing import Any

import typer

from synology_apm.cli._context import AppContext
from synology_apm.cli._spinner import without_spinner
from synology_apm.cli.errors import err_console, fail
from synology_apm.cli.output import cell


def confirm(options: AppContext, text: str, *, err: bool = False, **arguments: Any) -> bool:
    """Ask a yes/no question, on stderr with ``err=True``; ``arguments`` are those of ``typer.confirm()``.

    Raises typer.Abort on Ctrl+C or at the end of the input, and for "no" with ``abort=True``.
    """
    with _asking(options, err=err):
        return typer.confirm(text, **arguments)


def confirm_action(options: AppContext, text: str, *, err: bool = False) -> None:
    """Ask whether to do what the command is about to do; for a question that ``--yes`` skips.

    ``err=True`` asks on stderr, for a command whose stdout holds a document.

    Raises typer.Abort for "no", on Ctrl+C and at the end of the input. With ``--no-input`` it prints an
    error and exits instead of asking.
    """
    if options.no_input:
        fail("Confirmation is required: pass --yes when using --no-input.")
    confirm(options, text, err=err, abort=True)


def confirm_overwrite(options: AppContext, path: str) -> bool:
    """Ask whether to overwrite an existing file; for a question that ``--yes`` skips.

    Raises typer.Abort on Ctrl+C and at the end of the input. With ``--no-input`` it prints an error and
    exits instead of asking.
    """
    message = f"File already exists: {cell(path)}"
    if options.no_input:
        fail(message, "Pass --yes to overwrite it when using --no-input.")
    err_console.print(f"[yellow]![/yellow] {message}", soft_wrap=True)
    return confirm(options, "Overwrite?", default=False)


def confirm_or_no(options: AppContext, text: str) -> bool:
    """Ask a yes/no question once; every answer but "y" or "yes" means no.

    ``text`` is printed as it is, so it includes the choices. The end of the input means no too. Raises
    typer.Abort on Ctrl+C. With ``--no-input`` the answer is no, without asking.
    """
    if options.no_input:
        return False
    with _asking(options):
        try:
            return input(text).strip().lower() in ("y", "yes")
        except EOFError:
            typer.echo()  # Ends the line of the question, as Enter does.
            return False


def prompt(options: AppContext, text: str, *, err: bool = False, **arguments: Any) -> str:
    """Ask for a line of text, on stderr with ``err=True``; ``arguments`` are those of ``typer.prompt()``.

    Raises typer.Abort on Ctrl+C or at the end of the input.
    """
    with _asking(options, err=err):
        answer: str = typer.prompt(text, **arguments)
    return answer


@contextlib.contextmanager
def _asking(options: AppContext, *, err: bool = False) -> Iterator[None]:
    """What holds while any question is open.

    ``--no-input`` was not given, no spinner writes over it, and Ctrl+C ends it at once with typer.Abort.
    ``err=True`` puts all of the question on stderr. Typer's own ``err=True`` does not: it still writes
    the last character of the question to stdout.
    """
    if options.no_input:
        raise RuntimeError("Asked for input with --no-input: handle that case before asking.")
    # Redirected after the spinner is gone, which puts back the stdout it had replaced.
    with (
        without_spinner(), _ctrl_c_aborts(),
        contextlib.redirect_stdout(sys.stderr) if err else contextlib.nullcontext(),
    ):
        yield


@contextlib.contextmanager
def _ctrl_c_aborts() -> Iterator[None]:
    """Give Ctrl+C its usual effect, an exception where the program is, whatever handles it outside.

    A question blocks the event loop of an async command. asyncio.run() answers the first Ctrl+C by
    cancelling the command's task, which has no effect until the loop runs again.
    """
    previous = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        yield
    except KeyboardInterrupt:
        raise typer.Abort from None
    finally:
        signal.signal(signal.SIGINT, previous)
