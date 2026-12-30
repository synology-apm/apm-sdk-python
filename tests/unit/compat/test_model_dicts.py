"""The ``to_dict()`` output of the SDK's classes matches the snapshot, for every class and field."""
from __future__ import annotations

import dataclasses
import inspect
import json
from typing import Any

import pytest

import synology_apm.sdk
from synology_apm.sdk import M365AutoBackupRule
from tests.compat import describe
from tests.compat.representatives import M365_RULE, representative_models
from tests.unit.compat._snapshots import assert_no_changes

_CLASSES = {
    name: value
    for name, value in vars(synology_apm.sdk).items()
    if name in synology_apm.sdk.__all__ and isinstance(value, type) and hasattr(value, "to_dict")
}


def test_model_dicts_match_snapshot() -> None:
    path = describe.MODEL_SNAPSHOT

    assert_no_changes(path, describe.diff_model_dicts(describe.load_snapshot(path), describe.describe_model_dicts()))


def test_reordered_keys_are_reported_at_every_level(monkeypatch: pytest.MonkeyPatch) -> None:
    """A rule's keys are reversed; the snapshot also holds rules inside the list result."""
    to_dict = M365AutoBackupRule.to_dict
    monkeypatch.setattr(M365AutoBackupRule, "to_dict", lambda self: dict(reversed(to_dict(self).items())))
    released = list(to_dict(M365_RULE))

    changes = describe.diff_model_dicts(
        describe.load_snapshot(describe.MODEL_SNAPSHOT), describe.describe_model_dicts()
    )

    orders = f"(order): {json.dumps(released)} → {json.dumps(released[::-1])}"
    assert changes == [
        f"changed M365AutoBackupRule.every field {orders}",
        f"changed M365AutoBackupRuleListResult.every field.rules[0] {orders}",
    ]


def test_every_exported_class_has_a_representative() -> None:
    representatives = representative_models()

    assert representatives.keys() == _CLASSES.keys()
    for name, instances in representatives.items():
        assert instances
        assert {type(instance) for instance in instances.values()} == {_CLASSES[name]}


def _defaults(cls: type) -> dict[str, Any]:
    """The default of each dataclass field or, for an exception, of each constructor parameter."""
    if dataclasses.is_dataclass(cls):
        return {
            f.name: f.default_factory() if f.default_factory is not dataclasses.MISSING else f.default
            for f in dataclasses.fields(cls)
        }
    parameters = dict(inspect.signature(cls).parameters)
    del parameters["message"]
    return {name: p.default for name, p in parameters.items()}


@pytest.mark.parametrize("name", sorted(_CLASSES))
def test_every_field_has_a_value_other_than_its_default(name: str) -> None:
    """A field that keeps its default in every instance could change its output unnoticed."""
    instances = representative_models()[name].values()
    unobserved = [
        field for field, default in _defaults(_CLASSES[name]).items()
        if all(getattr(instance, field) in (default, None, "", ()) for instance in instances)
    ]

    assert unobserved == [], f"Give {name} an instance in tests/compat/representatives.py that sets these fields."
