"""Command groups whose module is imported only when one of their commands is needed."""
from __future__ import annotations

import functools
import importlib
from typing import Any

import typer
from typer.core import TyperGroup


def add_lazy_group(app: typer.Typer, name: str, *, help: str) -> None:
    """Add the commands of ``synology_apm.cli.commands.<name>``, its ``app``, as the group ``name``.

    The module is imported when the group's own commands are listed, described or run; listing the
    group itself, as the help of ``app`` does, needs only what is given here.
    """
    app.add_typer(typer.Typer(cls=_lazy_group_class(name)), name=name, help=help, no_args_is_help=True)


def _lazy_group_class(module_name: str) -> type[TyperGroup]:
    class LazyGroup(TyperGroup):
        def __init__(self, **attributes: Any) -> None:
            super().__init__(**attributes)
            del self.commands  # so that the first access reaches the property below

        @functools.cached_property
        def commands(self) -> Any:  # type: ignore[override]  # TyperGroup declares a plain attribute
            module = importlib.import_module(f"synology_apm.cli.commands.{module_name}")
            return typer.main.get_group(module.app).commands

    return LazyGroup
