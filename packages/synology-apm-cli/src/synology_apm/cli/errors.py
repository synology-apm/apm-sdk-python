"""SDK Exception → CLI error message and exit code mapping."""
from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterator
from typing import NoReturn, cast

import typer

from synology_apm.cli._console import Markup, esc, make_console
from synology_apm.sdk import (
    DEFAULT_PROFILE,
    APMError,
    KeyringUnavailableError,
    ResourceNotFoundError,
    classify_error,
    load_config,
)

err_console = make_console(stderr=True)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_AUTH = 2
EXIT_USAGE = 2
EXIT_CONNECT = 3
EXIT_CANCEL = 4
EXIT_NOT_SUPPORTED = 5

# Exit code for each ERROR_CODES classification that isn't the EXIT_ERROR default.
_EXIT_CODE_BY_CODE: dict[str, int] = {
    "authentication_error": EXIT_AUTH,
    "otp_required": EXIT_AUTH,
    "otp_incorrect": EXIT_AUTH,
    "not_management_server": EXIT_CONNECT,
    "backup_server_disconnected": EXIT_CONNECT,
    "connection_timeout": EXIT_CONNECT,
    "not_supported": EXIT_NOT_SUPPORTED,
}


def fail(message: Markup, detail: Markup = "", code: int = EXIT_ERROR) -> NoReturn:
    """Print an error (and an optional indented detail line) to stderr and exit with ``code``.

    ``message`` and ``detail`` are Rich markup: escape every value in them with ``esc()``.
    """
    err_console.print(f"[red]✗[/red] {message}", soft_wrap=True)
    if detail:
        err_console.print(f"  {detail}", soft_wrap=True)
    raise typer.Exit(code=code)


def _not_found_message(exc: APMError) -> tuple[str, str]:
    # classify_error() only maps ResourceNotFoundError to "not_found" at runtime (see
    # ERROR_CODES's docstring) — cast() documents that as a type-only narrowing to
    # access resource_type/resource_id, not a runtime branch.
    not_found = cast(ResourceNotFoundError, exc)
    if not_found.resource_type and not_found.resource_type != "unknown":
        return f"{not_found.resource_type} not found: {not_found.resource_id}", ""
    return exc.message, ""


# Only codes needing something other than a plain exc.message passthrough are listed
# here; every other code defaults to (exc.message, "") in _message_for.
_MESSAGE_BUILDERS: dict[str, Callable[[APMError], tuple[str, str]]] = {
    "authentication_error": lambda exc: (f"Authentication failed: {exc.message}", ""),
    "otp_required": lambda exc: (f"Two-factor authentication required: {exc.message}", ""),
    "otp_incorrect": lambda exc: (f"Two-factor authentication failed: {exc.message}", ""),
    "not_found": _not_found_message,
    "permission_denied": lambda exc: (f"Permission denied: {exc.message}", ""),
    "not_supported": lambda exc: (f"Not supported: {exc.message}", ""),
    "backup_server_disconnected": lambda exc: (
        "Unable to perform this operation because the designated backup server is disconnected",
        "",
    ),
    "connection_timeout": lambda exc: ("Connection timed out", exc.message),
}


def _message_for(code: str, exc: APMError) -> tuple[str, str]:
    """Return (message, detail) for an sdk.ERROR_CODES-classified exception."""
    builder = _MESSAGE_BUILDERS.get(code)
    return builder(exc) if builder is not None else (exc.message, "")


# How the SDK begins the message of each connection failure it reports as a plain APIError.
_CONNECTION_FAILURE_PREFIXES = (
    "Cannot connect to ",
    "The connection was refused",
    "The sandbox console refused the connection",
    "The sandbox console connection closed",
)


def handle_apm_error(exc: APMError) -> NoReturn:
    """Convert an SDK exception to a CLI error message and exit the process."""
    code = classify_error(exc)
    if code is not None:
        message, detail = _message_for(code, exc)
        fail(esc(message), esc(detail), _EXIT_CODE_BY_CODE.get(code, EXIT_ERROR))

    # APIError and other unclassified APMErrors (backup rejected, connection issues, etc.).
    # Connection failures are recognized by how the SDK begins their messages; the same words
    # further in are the server's own text about something else.
    msg = exc.message
    if msg.startswith("SSL certificate verification failed"):
        fail(
            "SSL certificate verification failed",
            "For self-signed certificates, add the --no-verify-ssl flag "
            "or choose to skip SSL verification when running config set.",
            EXIT_CONNECT,
        )
    if msg.startswith(_CONNECTION_FAILURE_PREFIXES):
        fail(esc(msg), code=EXIT_CONNECT)

    fail(f"API error: {esc(msg)}")


def handle_keyring_error(exc: KeyringUnavailableError, hint: str = "") -> NoReturn:
    """Convert a KeyringUnavailableError to a CLI error message and exit the process."""
    fail(esc(str(exc)), esc(hint))


@contextlib.contextmanager
def apm_error_handler() -> Iterator[None]:
    """Context manager that converts APMError and ValueError exceptions to CLI error messages.

    Usage::

        with apm_error_handler():
            async with get_client(ctx) as apm:
                ...
    """
    try:
        yield
    except Exception as exc:
        if isinstance(exc, APMError):
            handle_apm_error(exc)
        if isinstance(exc, ValueError):
            fail(esc(str(exc)))
        raise


@contextlib.contextmanager
def abortable() -> Iterator[None]:
    """Convert a user-cancelled confirmation (typer.Abort) into a clean message and Exit(4).

    Wrap this OUTSIDE apm_error_handler so a declined ``_prompt.confirm_action()``
    prints "Cancelled." and exits with EXIT_CANCEL instead of a traceback::

        with abortable():
            with apm_error_handler():
                async with get_client(ctx) as apm:
                    ...
    """
    try:
        yield
    except typer.Abort:
        err_console.print("\n[bright_black]Cancelled.[/bright_black]")
        raise typer.Exit(code=EXIT_CANCEL) from None


def config_set_hint(profile: str) -> str:
    """Return the `config set` command line to run for `profile`, for every hint to run it.

    It names the default profile too: without `--profile`, the command may act on the one in APM_PROFILE.
    """
    return f"synology-apm-cli config set --profile {profile}"


def missing_config_hint(profile: str = DEFAULT_PROFILE) -> NoReturn:
    """Display a hint when connection settings are missing and exit."""
    err_console.print(f"[red]✗[/red] Connection settings not configured for profile '{esc(profile)}'")
    err_console.print()

    other_profiles = sorted(name for name in load_config().profiles if name != profile)
    if other_profiles:
        err_console.print(f"  Configured profiles found: {', '.join(esc(name) for name in other_profiles)}")
        err_console.print("  Select one with --profile <name> or APM_PROFILE=<name>, or configure this one:")
        err_console.print()

    err_console.print("  Run first (interactive wizard):")
    err_console.print(f"    {esc(config_set_hint(profile))}")
    err_console.print()
    err_console.print("  Or set environment variables:")
    err_console.print("    export APM_HOST=apm.corp.com")
    err_console.print("    export APM_USERNAME=admin")
    err_console.print("    export APM_PASSWORD=...")
    err_console.print("    export APM_NO_VERIFY_SSL=true   # only needed for self-signed certificates")
    raise typer.Exit(code=EXIT_ERROR)
