"""Unit tests for models/_base.py: the to_dict() that `_Model` gives its subclasses."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from typing import Any

from synology_apm.sdk.enums import LogLevel
from synology_apm.sdk.models._base import _Model


@dataclass(frozen=True)
class _Leaf(_Model):
    name: str


@dataclass(frozen=True)
class _Plain(_Model):
    zeta: int
    alpha: str | None

    @property
    def doubled(self) -> int:
        return self.zeta * 2

    @property
    def _internal(self) -> str:
        return "internal"


@dataclass(frozen=True)
class _Values(_Model):
    value: Any


@dataclass(frozen=True)
class _Customised(_Model):
    secret_id: str
    pct: float
    moved: str
    last: int

    _dict_exclude = frozenset({"secret_id", "moved", "hidden_total"})

    @property
    def hidden_total(self) -> int:
        return 99

    def _dict_extra(self) -> dict[str, Any]:
        return {"pct": round(self.pct, 1), "moved": self.moved, "kind": "sample"}


@dataclass(frozen=True)
class _CustomisedChild(_Customised):
    note: str
    child_id: str

    _dict_exclude = _Customised._dict_exclude | {"child_id"}

    def _dict_extra(self) -> dict[str, Any]:
        return {**super()._dict_extra(), "kind": "child"}


@dataclass(frozen=True)
class _InheritingChild(_Customised):
    note: str = "n"


def test_to_dict_has_fields_in_order_then_public_properties() -> None:
    d = _Plain(zeta=2, alpha=None).to_dict()
    assert list(d.items()) == [("zeta", 2), ("alpha", None), ("doubled", 4)]


def test_to_dict_exclude_drops_fields_and_properties() -> None:
    d = _Customised(secret_id="s", pct=1.0, moved="m", last=1).to_dict()
    assert "secret_id" not in d
    assert "hidden_total" not in d


def test_to_dict_extra_replaces_in_place_and_adds_excluded_names_last() -> None:
    d = _Customised(secret_id="s", pct=12.345, moved="m", last=1).to_dict()
    assert list(d.items()) == [("pct", 12.3), ("last", 1), ("moved", "m"), ("kind", "sample")]


def test_to_dict_extra_replaces_a_property_in_place() -> None:
    @dataclass(frozen=True)
    class Rounded(_Model):
        value: float

        @property
        def pct(self) -> float:
            return self.value

        @property
        def unit(self) -> str:
            return "%"

        def _dict_extra(self) -> dict[str, Any]:
            return {"pct": round(self.pct, 1)}

    assert list(Rounded(value=12.345).to_dict().items()) == [("value", 12.345), ("pct", 12.3), ("unit", "%")]


def test_to_dict_of_subclass_extends_exclude_and_extra() -> None:
    d = _CustomisedChild(secret_id="s", pct=0.55, moved="m", last=1, note="n", child_id="c").to_dict()
    assert d == {"pct": 0.6, "last": 1, "note": "n", "moved": "m", "kind": "child"}


def test_to_dict_of_subclass_without_hooks_inherits_them() -> None:
    d = _InheritingChild(secret_id="s", pct=1.0, moved="m", last=1).to_dict()
    assert d == {"pct": 1.0, "last": 1, "note": "n", "moved": "m", "kind": "sample"}


def test_to_dict_converts_enum_and_date_values() -> None:
    assert _Values(LogLevel.WARNING).to_dict() == {"value": LogLevel.WARNING.value}
    assert _Values(datetime(2026, 6, 1, 2, 3, 4, tzinfo=UTC)).to_dict() == {"value": "2026-06-01T02:03:04+00:00"}
    assert _Values(date(2026, 6, 1)).to_dict() == {"value": "2026-06-01"}


def test_to_dict_renders_time_as_hours_and_minutes() -> None:
    assert _Values(time(9, 5, 7)).to_dict() == {"value": "09:05"}
    assert _Values(time(0, 0)).to_dict() == {"value": "00:00"}


def test_to_dict_converts_nested_models_and_containers() -> None:
    value = {"one": _Leaf("a"), "many": (_Leaf("b"), [LogLevel.ERROR, time(20, 0)]), "none": None}
    d = _Values(value).to_dict()
    assert d == {
        "value": {
            "one": {"name": "a"},
            "many": [{"name": "b"}, [LogLevel.ERROR.value, "20:00"]],
            "none": None,
        }
    }
    assert json.loads(json.dumps(d)) == d


def test_to_dict_converts_extra_values_like_field_values() -> None:
    @dataclass(frozen=True)
    class Restructured(_Model):
        leaf: _Leaf
        _dict_exclude = frozenset({"leaf"})

        def _dict_extra(self) -> dict[str, Any]:
            return {"group": {"leaf": self.leaf}}

    assert Restructured(_Leaf("a")).to_dict() == {"group": {"leaf": {"name": "a"}}}


def test_nested_model_uses_its_own_customised_output() -> None:
    nested = _Customised(secret_id="s", pct=1.0, moved="m", last=1)
    assert _Values((nested,)).to_dict() == {"value": [nested.to_dict()]}


def test_model_base_leaves_dataclass_behaviour_alone() -> None:
    """The base adds no field, so positional arguments, equality, hash and repr stay the subclass's own."""

    @dataclass(frozen=True)
    class Mixed(_Model):
        first: int
        option: str = field(default="x", kw_only=True)

    assert repr(Mixed(1, option="y")).endswith("Mixed(first=1, option='y')")
    assert Mixed(1) == Mixed(1, option="x")
    assert hash(Mixed(1)) == hash(Mixed(1))
    assert Mixed(1) != Mixed(2)
