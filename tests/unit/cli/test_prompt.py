"""Unit tests for synology_apm.cli._prompt."""
from __future__ import annotations

import asyncio
import io
import signal
from collections.abc import Callable, Iterator
from typing import Any
from unittest.mock import patch

import pytest
import typer
from rich.status import Status

from synology_apm.cli import _prompt
from synology_apm.cli._context import AppContext
from synology_apm.cli._spinner import api_spinner
from synology_apm.cli.errors import EXIT_ERROR

_ASK = pytest.mark.parametrize(
    ("ask", "answer"), [(_prompt.confirm, True), (_prompt.prompt, "admin")], ids=["confirm", "prompt"],
)
_NO_INPUT = AppContext(no_input=True)


@_ASK
def test_returns_the_answer(ask: Callable[..., Any], answer: Any) -> None:
    with patch(f"typer.{ask.__name__}", return_value=answer) as asked:
        assert ask(AppContext(), "Question", default=answer) == answer
    asked.assert_called_once_with("Question", default=answer)


@_ASK
def test_no_input_must_be_handled_by_the_caller(ask: Callable[..., Any], answer: Any) -> None:
    with patch(f"typer.{ask.__name__}", return_value=answer) as asked, pytest.raises(RuntimeError, match="--no-input"):
        ask(AppContext(no_input=True), "Question")
    asked.assert_not_called()


@pytest.mark.parametrize("err", [False, True], ids=["stdout", "stderr"])
@_ASK
def test_question_is_wholly_on_one_stream(
    ask: Callable[..., Any], answer: Any, err: bool, capsys: pytest.CaptureFixture[str],
) -> None:
    with patch("sys.stdin", io.StringIO("y\n")):
        ask(AppContext(), "Question", err=err)

    captured = capsys.readouterr()
    asked, other = (captured.err, captured.out) if err else (captured.out, captured.err)
    assert asked.startswith("Question")
    assert asked.endswith(": ")
    assert other == ""


def test_confirm_action_asks_and_goes_on_after_yes() -> None:
    with patch("typer.confirm", return_value=True) as asked:
        _prompt.confirm_action(AppContext(), "Sure?")
    asked.assert_called_once_with("Sure?", abort=True)


def test_confirm_action_ends_the_command_with_no_input(capsys: pytest.CaptureFixture[str]) -> None:
    with patch("typer.confirm", return_value=True) as asked, pytest.raises(typer.Exit) as exc_info:
        _prompt.confirm_action(_NO_INPUT, "Sure?")
    asked.assert_not_called()
    assert exc_info.value.exit_code == EXIT_ERROR
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "✗ Confirmation is required: pass --yes when using --no-input.\n"


def test_confirm_overwrite_asks() -> None:
    with patch("typer.confirm", return_value=False) as asked:
        assert _prompt.confirm_overwrite(AppContext(), "out.png") is False
    asked.assert_called_once_with("Overwrite?", default=False)


def test_confirm_overwrite_ends_the_command_with_no_input(capsys: pytest.CaptureFixture[str]) -> None:
    with patch("typer.confirm", return_value=True) as asked, pytest.raises(typer.Exit) as exc_info:
        _prompt.confirm_overwrite(_NO_INPUT, "[old].png")
    asked.assert_not_called()
    assert exc_info.value.exit_code == EXIT_ERROR
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "✗ File already exists: [old].png\n  Pass --yes to overwrite it when using --no-input.\n"
    )


@pytest.mark.parametrize(
    ("answer", "confirmed"), [("y", True), (" YES ", True), ("n", False), ("", False), ("yep", False)],
)
def test_confirm_or_no_takes_only_y_or_yes(answer: str, confirmed: bool) -> None:
    with patch("builtins.input", return_value=answer) as asked:
        assert _prompt.confirm_or_no(AppContext(), "Cancel? [y/N] ") is confirmed
    asked.assert_called_once_with("Cancel? [y/N] ")


def test_confirm_or_no_means_no_at_the_end_of_the_input(capsys: pytest.CaptureFixture[str]) -> None:
    with patch("sys.stdin", io.StringIO("")):
        assert _prompt.confirm_or_no(AppContext(), "Cancel? [y/N] ") is False
    assert capsys.readouterr().out == "Cancel? [y/N] \n"


def test_confirm_or_no_means_no_with_no_input() -> None:
    with patch("builtins.input", return_value="y") as asked:
        assert _prompt.confirm_or_no(_NO_INPUT, "Cancel? [y/N] ") is False
    asked.assert_not_called()


@pytest.mark.parametrize(("ask", "reads"), [
    (_prompt.confirm, "typer.confirm"),
    (_prompt.prompt, "typer.prompt"),
    (_prompt.confirm_or_no, "builtins.input"),
], ids=["confirm", "prompt", "confirm_or_no"])
def test_first_ctrl_c_ends_a_question_asked_in_an_event_loop(ask: Callable[..., Any], reads: str) -> None:
    """asyncio.run() turns the first Ctrl+C into a cancelled task, which a blocked event loop never notices."""
    handlers = []

    async def command() -> None:
        handlers.append(signal.getsignal(signal.SIGINT))
        try:
            ask(AppContext(), "Question")
        finally:
            handlers.append(signal.getsignal(signal.SIGINT))

    with (
        patch(reads, side_effect=lambda _: signal.raise_signal(signal.SIGINT)),
        pytest.raises(typer.Abort),
    ):
        asyncio.run(command())
    assert handlers[0] == handlers[1]


@pytest.fixture
def spinner_states() -> Iterator[list[str]]:
    """What spinners do, in order: "start" and "stop"."""
    states: list[str] = []
    with (
        patch.object(Status, "start", autospec=True, side_effect=lambda _: states.append("start")),
        patch.object(Status, "stop", autospec=True, side_effect=lambda _: states.append("stop")),
    ):
        yield states


@_ASK
def test_spinner_is_off_the_terminal_while_a_question_is_asked(
    ask: Callable[..., Any], answer: Any, spinner_states: list[str],
) -> None:
    def answered(*_args: Any, **_kwargs: Any) -> Any:
        spinner_states.append("asked")
        return answer

    with patch(f"typer.{ask.__name__}", side_effect=answered), api_spinner():
        ask(AppContext(), "Question")
        spinner_states.append("answered")

    assert spinner_states == ["start", "stop", "asked", "start", "answered", "stop"]


def test_spinner_is_off_the_terminal_while_a_line_is_read(spinner_states: list[str]) -> None:
    def answered(_text: str) -> str:
        spinner_states.append("asked")
        return "y"

    with patch("builtins.input", side_effect=answered), api_spinner():
        _prompt.confirm_or_no(AppContext(), "Cancel? [y/N] ")

    assert spinner_states == ["start", "stop", "asked", "start", "stop"]
