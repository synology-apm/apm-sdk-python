"""A double of the SDK's ``APMClient`` for the CLI and MCP unit tests.

The double takes its shape from the real classes, so a test fails when the code under test, or
the test itself, uses an SDK method that does not exist or calls one with arguments its signature
rejects.
"""
from __future__ import annotations

import functools
import inspect
from collections.abc import Iterator
from typing import Any, get_type_hints
from unittest.mock import create_autospec

from synology_apm.sdk import APMClient

_CONTEXT_MANAGER = ("__aenter__", "__aexit__")
_COLLECTIONS = "synology_apm.sdk.collections."


def make_mock_client() -> Any:
    """Return a double of a connected ``APMClient``.

    - The client and every collection reachable from it have exactly the real public attributes;
      reading or setting another name raises AttributeError.
    - Coroutine methods are ``AsyncMock`` and the others ``MagicMock``. Calling one with arguments
      the real signature rejects raises TypeError. Set ``return_value`` or ``side_effect`` on them;
      they cannot be replaced, which would drop the signature.
    - Properties holding a plain value (``my_server``, ``device_id``) raise AttributeError until the
      test sets them.
    - ``async with`` yields the double itself.
    """
    client = _double(APMClient, protocol=_CONTEXT_MANAGER)
    client.__aenter__.return_value = client
    client.__aexit__.return_value = None
    return client


def _collection_properties(cls: type) -> Iterator[tuple[str, type]]:
    """The public properties of an SDK class that lead to a collection, with the collection's class."""
    for name, prop in _public_properties(cls):
        returned = get_type_hints(prop.fget).get("return")
        if isinstance(returned, type) and returned.__module__.startswith(_COLLECTIONS):
            yield name, returned


def _public_properties(cls: type) -> Iterator[tuple[str, property]]:
    for name in sorted(_public_names(cls)):
        attribute = inspect.getattr_static(cls, name)
        if isinstance(attribute, property):
            yield name, attribute


@functools.cache
def _public_view(cls: type, protocol: tuple[str, ...] = ()) -> type:
    """A class with only the names a caller may use, as create_autospec() would accept private ones too."""
    names = [name for name in dir(cls) if not name.startswith("_") or name in protocol]
    return type(cls.__name__, (), {name: inspect.getattr_static(cls, name) for name in names})


def _double(cls: type, protocol: tuple[str, ...] = ()) -> Any:
    view = _public_view(cls, protocol)
    double = create_autospec(view, instance=True, spec_set=True)

    collections = dict(_collection_properties(cls))
    values = {name for name, _ in _public_properties(cls)} - collections.keys()
    for name in values:
        delattr(double, name)
    _add_hooks(double, collections, fixed=_public_names(view) - values)
    return double


def _public_names(cls: type) -> set[str]:
    return {name for name in dir(cls) if not name.startswith("_")}


def _add_hooks(double: Any, collections: dict[str, type], fixed: set[str]) -> None:
    """Build each collection's double when it is first read, and refuse to replace the names in fixed."""
    mock_class: Any = type(double)  # unittest.mock gives every mock a class of its own

    def get_missing(self: Any, name: str) -> Any:
        if name not in collections:
            return super(mock_class, self).__getattr__(name)
        child = _double(collections[name])
        super(mock_class, self).__setattr__(name, child)  # also makes self the child's parent
        return child

    def set_attribute(self: Any, name: str, value: Any) -> None:
        if name in fixed:
            raise AttributeError(f"{name!r} keeps the real SDK signature; set its return_value or side_effect instead")
        super(mock_class, self).__setattr__(name, value)

    mock_class.__getattr__ = get_missing
    mock_class.__setattr__ = set_attribute
