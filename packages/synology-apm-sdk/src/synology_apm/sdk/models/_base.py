"""Base class of the SDK's response models, and the serializer behind their `to_dict()`."""
from __future__ import annotations

import dataclasses
import inspect
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time
from enum import Enum
from typing import Any, ClassVar


def _serialize(value: Any) -> Any:
    """Convert one value to its JSON-safe form, by type."""
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, time):
        return value.strftime("%H:%M")
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, _Model):
        return value.to_dict()
    if isinstance(value, (list, tuple)):
        return [_serialize(v) for v in value]
    if isinstance(value, dict):
        return {k: _serialize(v) for k, v in value.items()}
    return value


_property_names_cache: dict[type, tuple[str, ...]] = {}


def _property_names(cls: type) -> tuple[str, ...]:
    """Public (non-underscore) @property names defined on cls, including inherited ones."""
    if cls not in _property_names_cache:
        _property_names_cache[cls] = tuple(
            name for name, _ in inspect.getmembers(cls, lambda v: isinstance(v, property)) if not name.startswith("_")
        )
    return _property_names_cache[cls]


def auto_to_dict(
    obj: Any, *, exclude: frozenset[str] = frozenset(), extra: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Build a JSON-safe dict from a dataclass instance's own fields and public properties.

    Keys come in the order fields, properties, `extra`. `exclude` drops a field or property;
    an `extra` entry named like one that is not excluded replaces its value in place.
    """
    names = [f.name for f in dataclasses.fields(obj)]
    names += [name for name in _property_names(type(obj)) if name not in names]
    values = {name: getattr(obj, name) for name in names if name not in exclude}
    values.update(extra or {})
    return {name: _serialize(value) for name, value in values.items()}


@dataclass(frozen=True)
class _Model:
    """Base of every model the SDK returns; gives it `to_dict()`.

    Every dataclass field and every public property of the instance's class, inherited ones
    included, is serialized without being listed anywhere. A model whose output differs from
    that sets `_dict_exclude`, `_dict_extra()` or both.
    """

    _dict_exclude: ClassVar[frozenset[str]] = frozenset()
    """Fields and properties left out of `to_dict()`. A subclass adds to its base's set with `|`."""

    def _dict_extra(self) -> dict[str, Any]:
        """Entries merged into `to_dict()` last; their values are serialized like field values."""
        return {}

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-safe dict representation."""
        return auto_to_dict(self, exclude=self._dict_exclude, extra=self._dict_extra())
