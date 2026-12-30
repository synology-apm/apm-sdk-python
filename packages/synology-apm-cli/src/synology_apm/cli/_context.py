"""The global options, as the root callback parsed them; commands and helpers read them from here."""
from __future__ import annotations

from dataclasses import dataclass, field

import typer


@dataclass(frozen=True)
class AppContext:
    """The options given before the command.

    A connection option that was not given is None, so that ``resolve_connection()`` goes on to the
    environment variables and the config file.
    """

    host: str | None = None
    username: str | None = None
    password: str | None = field(default=None, repr=False)
    profile: str | None = None
    no_verify_ssl: bool | None = None
    no_input: bool = False
    debug: bool = False


def app_context(ctx: typer.Context) -> AppContext:
    """Return the global options of the invocation that ``ctx`` belongs to."""
    options = ctx.obj
    assert isinstance(options, AppContext)
    return options
