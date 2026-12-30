"""Regression guard for the `_seg()` path-segment-escaping convention.

See the SDK README's "Adding a New SDK Method or Field" recipe: any `{variable}`
interpolated into a request path must be wrapped in `_seg()` (collections/_fields.py) so
the value cannot inject an extra path segment into the request URL. Scanning the source is
the only way to catch a future collection method that reintroduces a bare f"...{some_id}"
interpolation, since nothing else in the request/response contract tests would fail.

The scan works on the syntax tree, where adjacent string literals are one f-string, so a
path split over several lines is checked as a whole. An f-string builds a request path when it
contains "/api", starts with "/" (the end of a path joined to its start elsewhere), or starts
with a value named as a path or URL and a "/". That leading value is a path already, with its own
separators, so it is the one value that is not wrapped.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

import synology_apm.sdk.collections as _collections_pkg

_COLLECTIONS_DIR = Path(_collections_pkg.__file__).parent


def _is_seg_call(node: ast.expr) -> bool:
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_seg"


def _is_named_as_path(node: ast.expr) -> bool:
    """Whether the value is a variable, an attribute or the result of a function named "...path" or "..._url"."""
    if isinstance(node, ast.Call):
        node = node.func
    name = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""
    return name.lower().endswith(("path", "_url"))


def _path_parts(node: ast.JoinedStr) -> list[ast.expr]:
    """The parts of an f-string that belong to a request path, less a leading base path; [] for any other text."""
    literals = [str(part.value) if isinstance(part, ast.Constant) else "" for part in node.values]
    match node.values:
        case [ast.FormattedValue(value=base), _, *_] if _is_named_as_path(base) and literals[1].startswith("/"):
            return node.values[1:]
        case [ast.Constant(), *_] if literals[0].startswith("/"):
            return node.values
    return node.values if any("/api" in literal for literal in literals) else []


def _unescaped_interpolations(source: str) -> list[tuple[int, str]]:
    """(line, expression) of every value interpolated into a request path without _seg()."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.JoinedStr):
            continue
        found += [
            (part.value.lineno, ast.unparse(part.value))
            for part in _path_parts(node)
            if isinstance(part, ast.FormattedValue) and not _is_seg_call(part.value)
        ]
    return found


def test_no_unescaped_id_interpolation_in_api_paths() -> None:
    """Every f-string that builds a request path must route each interpolated value through
    _seg(); a bare f"...{some_id}" silently reintroduces path-segment injection."""
    violations = [
        f"{path.relative_to(_COLLECTIONS_DIR)}:{lineno}: {{{expression}}}"
        for path in sorted(_COLLECTIONS_DIR.rglob("*.py"))
        for lineno, expression in _unescaped_interpolations(path.read_text(encoding="utf-8"))
    ]
    assert violations == [], "Path segment(s) not wrapped in _seg():\n" + "\n".join(violations)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('f"/api/v1/thing/{thing_id}"', ["thing_id"]),
        ('f"/api/v1/thing/{thing.id}/{_seg(sub_id)}"', ["thing.id"]),
        ('(\n    f"/portal/api/v1/thing"\n    f"/{ns}/{_seg(uid)}"\n)', ["ns"]),
        ('(\n    "/api/v1/thing"\n    f"/{str(uid)}"\n)', ["str(uid)"]),
        ('f"/api/v1/thing/{_seg(ns)}/{_seg(uid)}"', []),
        ('f"{self._rules_path}/{rule_id}"', ["rule_id"]),
        ('f"{base_url}/{rule.uid}/{_seg(sub_id)}"', ["rule.uid"]),
        ('f"{path}/things/{thing_id}"', ["thing_id"]),
        ('f"{self._rules_url(owner)}/{rule_id}"', ["rule_id"]),
        ('base + f"/{thing_id}"', ["thing_id"]),
        ('f"{self._rules_path}/{_seg(rule_id)}"', []),
        ('f"{self._rules_path}/collab_service"', []),
        ('f"No thing named {name}"', []),
        ('f"{path} is not a file; use {other}"', []),
        ('f"{wrong}/{right}"', []),
    ],
)
def test_scan_detects_only_unescaped_values(source: str, expected: list[str]) -> None:
    """Guard the guard: the scan flags bare values, also across lines, and nothing else."""
    assert [expression for _, expression in _unescaped_interpolations(source)] == expected
