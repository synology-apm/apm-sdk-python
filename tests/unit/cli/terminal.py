"""Runs the CLI in a process of its own on a real terminal (a pty), for what only shows there.

The spinner, the question that waits for a key and Ctrl+C all need a terminal. ``run_in_terminal()``
starts this module as the program of that process: the CLI's own entry point with a client double,
and with neither the user's config file nor the OS keyring (``cli_output.fixed_environment()``).
"""
from __future__ import annotations

import asyncio
import dataclasses
import functools
import os
import re
import select
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from unittest.mock import patch

_ROOT = Path(__file__).parents[3]
_TIMEOUT_SECONDS = 20
# Both longer than the time between two frames of the spinner.
_SETTLE_SECONDS = 0.4
_ANSWER_SECONDS = 0.3

CTRL_C = b"\x03"
WITHOUT_PASSWORD = ("--host", "apm.corp.com", "--username", "admin")
CONNECTED = (*WITHOUT_PASSWORD, "--password", "example-password")


@dataclasses.dataclass(frozen=True)
class TerminalRun:
    """What a run left behind.

    Attributes:
        exit_code: The exit code of the process.
        output:    Everything written to the terminal.
        at_prompt: What the terminal had received when each key was typed, a moment after the
            question appeared.
        echoes:    Whether the terminal shows what is typed, after the process ended.
    """

    exit_code: int
    output: str
    at_prompt: tuple[str, ...]
    echoes: bool


def run_in_terminal(
    args: Sequence[str], *, typed: Sequence[tuple[str, bytes]] = (), stdout: Path | None = None,
    scenario: str = "ready",
) -> TerminalRun:
    """Run the CLI with its standard streams on a terminal, or with stdout in a file.

    ``typed`` holds the questions to wait for, each with the keys to type at it. A question that
    does not come, or a process that does not end, is an error.
    """
    if sys.platform == "win32":
        raise RuntimeError("There is no pty on Windows.")
    import pty
    import termios

    environment = {
        key: value for key, value in os.environ.items()
        if not key.startswith(("APM_", "COV_")) and key not in ("NO_COLOR", "FORCE_COLOR")
    }
    environment |= {"TERM": "xterm", "PYTHONPATH": str(_ROOT)}
    main_fd, terminal_fd = pty.openpty()
    file = None if stdout is None else stdout.open("wb")
    try:
        process = subprocess.Popen(
            [sys.executable, "-m", __name__, scenario, *args], cwd=_ROOT, env=environment,
            stdin=terminal_fd, stdout=terminal_fd if file is None else file, stderr=terminal_fd,
            start_new_session=True,
        )
        try:
            reader = _Reader(main_fd, process)
            at_prompt = []
            for question, keys in typed:
                reader.read_until(question)
                at_prompt.append(reader.text)
                os.write(main_fd, keys)
            reader.read_to_end()
            exit_code = process.wait(_TIMEOUT_SECONDS)
        finally:
            process.kill()
            process.wait()
        echoes = bool(termios.tcgetattr(main_fd)[3] & termios.ECHO)
    finally:
        if file is not None:
            file.close()
        os.close(terminal_fd)
        os.close(main_fd)
    return TerminalRun(exit_code, reader.text, tuple(at_prompt), echoes)


class _Reader:
    def __init__(self, fd: int, process: subprocess.Popen[bytes]) -> None:
        self._fd = fd
        self._process = process
        self._received = b""
        self._seen = 0
        self._deadline = time.monotonic() + _TIMEOUT_SECONDS

    @property
    def text(self) -> str:
        return self._received.decode("utf-8", errors="replace")

    def _read(self, seconds: float) -> bool:
        """Read what arrives within a time; False when nothing did."""
        if time.monotonic() > self._deadline:
            raise AssertionError(f"The command did not end or ask in time: {self.text!r}")
        if not select.select([self._fd], [], [], seconds)[0]:
            return False
        try:
            data = os.read(self._fd, 65536)
        except OSError:  # Linux reports a terminal that nobody has open any more this way
            return False
        self._received += data
        return bool(data)

    def read_until(self, question: str) -> None:
        while question not in self.text[self._seen:]:
            if not self._read(0.1) and self._process.poll() is not None and not self._read(0):
                raise AssertionError(f"The command ended without asking {question!r}: {self.text!r}")
        end = time.monotonic() + _SETTLE_SECONDS
        while (left := end - time.monotonic()) > 0:
            self._read(left)
        self._seen = len(self.text)

    def read_to_end(self) -> None:
        while self._process.poll() is None:
            self._read(0.05)
        while self._read(0):
            pass


def visible(output: str) -> str:
    """Terminal output without the sequences that move the cursor, erase and set colours."""
    return re.sub(r"\x1b\[[0-9;?]*[A-Za-z]|\r", "", output)


# ── The process on the terminal ───────────────────────────────────────────────


def _scenario(name: str) -> Any:
    """What the client double answers."""
    from tests.compat import cli_actions
    from tests.compat import representatives as models

    interrupted: Any = functools.partial(
        cli_actions._exporting_interrupted, models.EXPORT_ACTIVITIES["not started"],
    )
    scenarios: Mapping[str, Any] = {"ready": cli_actions._ready, "interrupted export": interrupted}
    return scenarios[name]


def _main(scenario: str, args: list[str]) -> None:
    if sys.platform == "win32":
        raise RuntimeError("There is no pty on Windows.")
    import fcntl
    import signal
    import termios

    signal.signal(signal.SIGINT, signal.default_int_handler)  # a background job starts with it ignored
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)  # so that Ctrl+C typed on the terminal interrupts this process

    terminal = os.environ["TERM"]
    from tests.compat import cli_output

    os.environ["TERM"] = terminal  # the shared test helpers turn the terminal features off
    from synology_apm.cli import _helpers, output
    from synology_apm.cli.main import main
    from tests.unit.factories import make_backup_server

    client = cli_output._make_client("items", "every field", _scenario(scenario))
    client.my_server = make_backup_server()

    class _Client:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> Any:
            await asyncio.sleep(_ANSWER_SECONDS)
            return client

        async def __aexit__(self, *_exc: object) -> None:
            pass

    sys.argv = ["synology-apm-cli", *args]
    with (
        cli_output.fixed_environment(width=200),
        patch.object(_helpers, "APMClient", _Client),
        patch.object(output, "_PAGE_FETCH_DELAY_SECONDS", _ANSWER_SECONDS),
    ):
        main()


if __name__ == "__main__":
    _main(sys.argv[1], sys.argv[2:])
