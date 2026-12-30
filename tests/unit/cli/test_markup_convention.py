"""Convention: no value reaches Rich as markup unless it is escaped or was written by the CLI itself.

Rich reads ``[...]`` in a printed string as styling, so a workload named ``srv[prod]`` would lose
part of its name and one named ``a[/b]`` would end the command with an error. Every expression that
ends up in markup must therefore be one of:

- a literal, a number, or an SDK enum's ``.value``;
- a call of ``esc()``, or of ``cell()``, which escapes unless ``styled=True`` is given (its argument
  must then be markup itself);
- something annotated ``Markup``: a parameter, the result of a function, or a field of a CLI
  dataclass. The annotation is checked too: a function must return markup, and its callers, or
  those who create an instance of the dataclass, must pass markup.

Names are followed to all of their assignments. What cannot be followed fails.

The opposite mistakes fail as well:

- Escaping text for something that prints it as it is (Click prompts, ``print(..., markup=False)``)
  would show the escape characters.
- Escaping twice shows them too: ``esc()`` of what ``esc()`` returned, or a ``text`` getter of a
  ``Column`` or ``Field``, whose result is escaped, that returns markup.
- Changing escaped text can take an escape or a tag apart: another case, a part of it, or a width
  counted with the characters that are not shown. Change the value before it is escaped, and pad
  with ``pad()``. ``esc(x).ljust(5)`` and ``'{:>5}'.format(esc(x))`` fail for that reason, and so
  does ``'{}'.format(esc(x))``, which would be correct: use an f-string.

A progress bar prints its description as it is, so values in it need ``printable()``, which keeps
control characters from the terminal, and no ``esc()``.

What prints markup must be called by its name: an alias of ``console.print`` hides the calls.

Markup is what comes from ``esc()`` or ``cell()``, a literal with a style tag, or a parameter or
field annotated ``Markup``. A function is markup if it returns such text, whatever its annotation:
one that returns ``Markup`` without any, such as a formatted date, can also serve as plain text.
"""
from __future__ import annotations

import ast
import dataclasses
import functools
import inspect
import re
from collections.abc import Iterator, Mapping
from pathlib import Path
from types import NoneType, UnionType
from typing import Any, Union, get_args, get_origin, get_type_hints

import pytest

import synology_apm.cli
import synology_apm.sdk

_PACKAGE = "synology_apm.cli"
_ROOT = Path(synology_apm.cli.__file__).parent
_CONSOLE_MODULE = f"{_PACKAGE}._console"

_ESCAPES = {"esc", "cell"}
# Annotations of values that hold no text from outside, and the containers they may be in.
_SAFE_TYPES = {"Markup", "int", "float", "bool", "None", "Table"}
_CONTAINERS = {"list", "tuple", "Sequence", "dict"}
_NUMBER_FUNCTIONS = {"divmod", "len", "int", "float", "round", "abs", "sum"}
# Functions and methods whose result holds nothing but their arguments or receiver.
_TRANSPARENT_FUNCTIONS = {"str", "list", "tuple", "sorted", "reversed", "enumerate", "min", "max"}
_TRANSPARENT_METHODS = {"join", "get", "items", "values", "capitalize", "upper", "lower", "title", "strip"}
_TAG = re.compile(r"\[/?[a-z][a-z0-9_# ]*\]|\[/\]")
# Methods of a string that give another string or its parts. What `join` puts together stays whole.
_CHANGING_METHODS = {
    name for name in dir(str)
    if not name.startswith(("_", "is", "index", "find", "rfind", "rindex", "count", "starts", "ends"))
} - {"join"}
# Rich parses the text given to these by itself, with emoji codes always on.
_SELF_PARSING = {"Progress", "TextColumn", "Status", "Spinner"}
# These parse the text given to them.
_MARKUP_METHODS = {"print", "rule", "log", "add_row", "add_column"}
_MARKUP_KEYWORDS = {"header", "footer", "title", "subtitle", "caption"}
# These print text as it is.
_PLAIN_SINKS = {"confirm", "prompt", "confirm_or_no", "echo", "fail", "BadParameter", "write"}

_Function = ast.FunctionDef | ast.AsyncFunctionDef
_Scope = _Function | ast.Lambda | ast.Module


@functools.cache
def _number_attributes() -> frozenset[str]:
    """Names that are a number or a flag in every SDK model that has them."""
    types: dict[str, set[Any]] = {}
    for name in synology_apm.sdk.__all__:
        cls = getattr(synology_apm.sdk, name)
        if not isinstance(cls, type):
            continue
        hints = get_type_hints(cls) if dataclasses.is_dataclass(cls) else {}
        for attribute, value in inspect.getmembers(cls, lambda member: isinstance(member, property)):
            hints[attribute] = get_type_hints(value.fget).get("return")
        for attribute, hint in hints.items():
            types.setdefault(attribute, set()).update(
                get_args(hint) if get_origin(hint) in (Union, UnionType) else {hint}
            )
    return frozenset(name for name, found in types.items() if found <= {int, float, bool, NoneType})


@dataclasses.dataclass(frozen=True)
class _Unknown:
    """A binding whose value cannot be followed."""


class _Module:
    def __init__(self, name: str, source: str) -> None:
        self.name = name
        self.tree = ast.parse(source)
        self.parents = {child: node for node in ast.walk(self.tree) for child in ast.iter_child_nodes(node)}
        self.imports: dict[str, tuple[str, str]] = {
            alias.asname or alias.name: (node.module or "", alias.name)
            for node in ast.walk(self.tree) if isinstance(node, ast.ImportFrom) for alias in node.names
        }

    def scopes(self, node: ast.AST) -> Iterator[_Scope]:
        """The function scopes around a node, innermost first, and the module."""
        while node in self.parents:
            node = self.parents[node]
            if isinstance(node, _Scope):
                yield node


def _annotation_is_safe(annotation: ast.expr | None) -> bool:
    if annotation is None:
        return False
    names = {
        "None" if isinstance(node, ast.Constant) else node.id
        for node in ast.walk(annotation) if isinstance(node, (ast.Name, ast.Constant))
    }
    return bool(names & _SAFE_TYPES) and names <= _SAFE_TYPES | _CONTAINERS


def _callable_result(annotation: ast.expr | None) -> ast.expr | None:
    """``R`` of an annotation ``Callable[[...], R]``."""
    match annotation:
        case ast.Subscript(value=ast.Name(id="Callable"), slice=ast.Tuple(elts=[_, result])):
            return result
        case ast.BinOp(op=ast.BitOr(), right=ast.Constant(value=None)):
            return _callable_result(annotation.left)
    return None


def _mentions_markup(annotation: ast.expr | None) -> bool:
    return annotation is not None and any(
        isinstance(node, ast.Name) and node.id == "Markup" for node in ast.walk(annotation)
    )


def _parameters(function: _Function | ast.Lambda) -> list[ast.arg]:
    return [*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs]


def _fields(cls: ast.ClassDef) -> list[ast.arg]:
    """The fields of a dataclass as the parameters of its constructor."""
    return [
        ast.arg(arg=node.target.id, annotation=node.annotation)
        for node in cls.body if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
    ]


def _own_nodes(scope: _Scope) -> Iterator[ast.AST]:
    """The nodes of a scope without those of the functions defined in it, which are yielded themselves."""
    pending: list[ast.AST] = list(scope.body) if isinstance(scope.body, list) else [scope.body]
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, _Scope):
            pending.extend(ast.iter_child_nodes(node))


def _target_names(target: ast.AST) -> set[str]:
    return {node.id for node in ast.walk(target) if isinstance(node, ast.Name)}


def _called_name(call: ast.Call) -> str:
    return call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")


class _Checker:
    def __init__(self, sources: Mapping[str, str]) -> None:
        self.modules = {name: _Module(name, source) for name, source in sources.items()}
        self._following: set[ast.AST] = set()
        self._classifying: set[ast.AST] = set()
        self._tracing: set[ast.AST] = set()
        self._sizing: set[ast.AST] = set()

    # ── Names ─────────────────────────────────────────────────────────────

    def _bindings(self, module: _Module, name: str, at: ast.AST) -> list[tuple[_Module, ast.AST | _Unknown]]:
        """Everything a name can stand for at a node: values, parameters (ast.arg) and functions."""
        node = at
        while node in module.parents and not isinstance(node, _Scope):  # comprehension variables
            node = module.parents[node]
            for generator in getattr(node, "generators", ()):
                if name in _target_names(generator.target):
                    return [(module, generator.iter)]
        for scope in module.scopes(at):
            found: list[ast.AST | _Unknown] = []
            if not isinstance(scope, ast.Module):
                found += [parameter for parameter in _parameters(scope) if parameter.arg == name]
            for node in _own_nodes(scope):
                found += self._bound_by(node, name)
            if found:
                return [(module, value) for value in found]
        if name in module.imports:
            source, original = module.imports[name]
            if source in self.modules:
                other = self.modules[source]
                return self._bindings(other, original, other.tree.body[-1])
        return []

    @staticmethod
    def _bound_by(node: ast.AST, name: str) -> list[ast.AST | _Unknown]:
        if isinstance(node, _Function):
            return [node] if node.name == name else []
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.NamedExpr)):
            found: list[ast.AST | _Unknown] = []
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                if isinstance(target, ast.Name) and target.id == name and node.value is not None:
                    found.append(node.value)
                elif isinstance(target, ast.Tuple) and name in _target_names(target):
                    pairs = (
                        zip(target.elts, node.value.elts, strict=True)
                        if isinstance(node.value, ast.Tuple) else [(target, node.value)]
                    )
                    found += [value for part, value in pairs if value is not None and name in _target_names(part)]
            return found
        if isinstance(node, (ast.For, ast.AsyncFor)) and name in _target_names(node.target):
            return [node.iter]
        if isinstance(node, ast.withitem) and node.optional_vars and name in _target_names(node.optional_vars):
            return [_Unknown()]
        if isinstance(node, ast.ExceptHandler) and node.name == name:
            return [_Unknown()]
        if (
            isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr in ("append", "extend", "insert")
            and isinstance(node.func.value, ast.Name) and node.func.value.id == name
        ):
            return list(node.args)
        return []

    def _function(self, module: _Module, call: ast.Call) -> _Function | None:
        """The CLI function a call goes to."""
        if not isinstance(call.func, ast.Name):
            return None
        found = [value for _, value in self._bindings(module, call.func.id, call)]
        return found[0] if len(found) == 1 and isinstance(found[0], _Function) else None

    # ── Dataclasses of the CLI ────────────────────────────────────────────

    def _class(self, module: _Module, name: str) -> ast.ClassDef | None:
        """The class a name stands for in a module, if the CLI defines it."""
        for node in module.tree.body:
            if isinstance(node, ast.ClassDef) and node.name == name:
                return node
        source, original = module.imports.get(name, ("", ""))
        return self._class(self.modules[source], original) if source in self.modules else None

    def _class_of(self, module: _Module, node: ast.AST | _Unknown) -> ast.ClassDef | None:
        """The CLI class of a value, or of the items of a sequence, that a parameter was annotated with."""
        if isinstance(node, _Unknown) or node in self._classifying:
            return None
        self._classifying.add(node)
        try:
            match node:
                case ast.Name():
                    found = [self._class_of(owner, value) for owner, value in self._bindings(module, node.id, node)]
                    return found[0] if found and all(cls is found[0] for cls in found) else None
                case ast.ListComp():
                    return self._class_of(module, node.elt)
                case ast.arg(annotation=ast.expr() as annotation):
                    match annotation:
                        case ast.Subscript(value=ast.Name(id="Sequence"), slice=item):
                            annotation = item
                    match annotation:
                        case ast.Subscript(value=ast.Name(id=name)) | ast.Name(id=name):
                            return self._class(module, name)
            return None
        finally:
            self._classifying.discard(node)

    def _field_is_markup(self, module: _Module, node: ast.Attribute) -> bool:
        """Whether an attribute is a field that is annotated as markup, or as a function that returns it."""
        cls = self._class_of(module, node.value)
        return cls is not None and any(
            field.arg == node.attr and self.is_markup(module, field) for field in _fields(cls)
        )

    # ── Values ────────────────────────────────────────────────────────────

    def is_markup(self, module: _Module, node: ast.AST | _Unknown) -> bool:
        """Whether an expression, parameter or function yields only markup, numbers or renderables."""
        if isinstance(node, _Unknown):
            return False
        if node in self._following:  # a value built from itself, as in `x += ...`
            return True
        self._following.add(node)
        try:
            return self._is_markup(module, node)
        finally:
            self._following.discard(node)

    def _is_markup(self, module: _Module, node: ast.AST) -> bool:
        check = functools.partial(self.is_markup, module)
        match node:
            case ast.Constant() | ast.Compare() | ast.UnaryOp():
                return True
            case ast.arg():
                return _annotation_is_safe(node.annotation) or _annotation_is_safe(_callable_result(node.annotation))
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                return _annotation_is_safe(node.returns)
            case ast.Lambda():
                return check(node.body)
            case ast.JoinedStr():
                return all(map(check, node.values))
            case ast.FormattedValue():
                spec = ast.unparse(node.format_spec).strip("f'\"") if node.format_spec else ""
                # Only a number accepts a format such as `02d` or `.1f`.
                return re.search(r"\d[df]$", spec) is not None or check(node.value)
            case ast.BinOp(left=ast.Constant(), op=ast.Mult()):  # a repeated literal
                return True
            case ast.BinOp():
                return check(node.left) and check(node.right)
            case ast.BoolOp():
                return all(map(check, node.values))
            case ast.IfExp():
                return check(node.body) and check(node.orelse)
            case ast.List() | ast.Tuple() | ast.Set():
                return all(map(check, node.elts))
            case ast.Dict():
                return all(map(check, node.values))
            case ast.ListComp() | ast.GeneratorExp() | ast.SetComp():
                return check(node.elt)
            case ast.Starred() | ast.Subscript() | ast.Await():
                return check(node.value)
            case ast.Attribute():
                return (
                    node.attr == "value" or node.attr in _number_attributes() or self._field_is_markup(module, node)
                )
            case ast.Name():
                bindings = self._bindings(module, node.id, node)
                return bool(bindings) and all(self.is_markup(owner, value) for owner, value in bindings)
            case ast.Call():
                return self._call_is_markup(module, node)
        return False

    def _call_is_markup(self, module: _Module, call: ast.Call) -> bool:
        check = functools.partial(self.is_markup, module)
        name = _called_name(call)
        if isinstance(call.func, ast.Attribute):
            if name == "strftime":
                return True
            if name in _CHANGING_METHODS and self.holds_markup(module, call.func.value):
                return True  # reported as broken markup, once
            if name in _TRANSPARENT_METHODS and check(call.func.value) and all(
                map(check, call.args[1:] if name == "get" else call.args)
            ):
                return True
            return self._field_is_markup(module, call.func)
        if name == "esc":
            return True
        if name == "cell":
            keywords = {keyword.arg: keyword.value for keyword in call.keywords}
            fallback = [*call.args[1:], *(value for key, value in keywords.items() if key == "fallback")]
            styled = keywords.get("styled")
            escapes = styled is None or (isinstance(styled, ast.Constant) and styled.value is False)
            return all(map(check, fallback)) and (escapes or check(call.args[0]))
        if name in _NUMBER_FUNCTIONS or module.imports.get(name, ("",))[0].split(".")[0] == "rich":
            return True
        if name in _TRANSPARENT_FUNCTIONS:
            return all(map(check, call.args))
        return check(call.func)

    # ── Escaped text ──────────────────────────────────────────────────────

    def holds_markup(self, module: _Module, node: ast.AST | _Unknown, *, literals: bool = True) -> bool:
        """Whether an expression, or an item of it, can be escaped text or, with ``literals``, a style tag."""
        if isinstance(node, _Unknown) or node in self._tracing:
            return False
        self._tracing.add(node)
        try:
            return self._holds_markup(module, node, literals)
        finally:
            self._tracing.discard(node)

    def _holds_markup(self, module: _Module, node: ast.AST, literals: bool) -> bool:
        check = functools.partial(self.holds_markup, module, literals=literals)
        match node:
            case ast.Constant(value=str(text)):
                return literals and _TAG.search(text) is not None
            case ast.arg(annotation=annotation):
                return _mentions_markup(annotation)
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                return any(
                    check(returned.value) for returned in _own_nodes(node)
                    if isinstance(returned, ast.Return) and returned.value is not None
                )
            case ast.Lambda(body=value) | ast.Starred(value=value) | ast.Await(value=value) | (
                ast.Subscript(value=value) | ast.FormattedValue(value=value)
            ):
                return check(value)
            case ast.ListComp(elt=value) | ast.GeneratorExp(elt=value) | ast.SetComp(elt=value):
                return check(value)
            case ast.JoinedStr(values=values) | ast.BoolOp(values=values) | ast.Dict(values=values):
                return any(map(check, values))
            case ast.List(elts=values) | ast.Tuple(elts=values) | ast.Set(elts=values):
                return any(map(check, values))
            case ast.BinOp(left=left, right=right) | ast.IfExp(body=left, orelse=right):
                return check(left) or check(right)
            case ast.Attribute():
                return self._field_mentions_markup(module, node)
            case ast.Name():
                return any(
                    self.holds_markup(owner, value, literals=literals)
                    for owner, value in self._bindings(module, node.id, node)
                )
            case ast.Call():
                return self._call_holds_markup(module, node, literals)
        return False

    def _call_holds_markup(self, module: _Module, call: ast.Call, literals: bool) -> bool:
        check = functools.partial(self.holds_markup, module, literals=literals)
        name = _called_name(call)
        if isinstance(call.func, ast.Attribute):
            if name in _CHANGING_METHODS | _TRANSPARENT_METHODS and any(map(check, [call.func.value, *call.args])):
                return True
            return self._field_mentions_markup(module, call.func)
        if name in _ESCAPES:
            return True
        if name in _TRANSPARENT_FUNCTIONS:
            return any(map(check, call.args))
        return check(call.func)

    def _field_mentions_markup(self, module: _Module, node: ast.Attribute) -> bool:
        cls = self._class_of(module, node.value)
        return cls is not None and any(
            field.arg == node.attr and _mentions_markup(field.annotation) for field in _fields(cls)
        )

    def _is_container(self, module: _Module, node: ast.AST | _Unknown) -> bool:
        """Whether an expression is a sequence or mapping of texts rather than one text."""
        if isinstance(node, _Unknown) or node in self._sizing:
            return False
        self._sizing.add(node)
        try:
            match node:
                case ast.List() | ast.Tuple() | ast.Set() | ast.Dict() | ast.ListComp() | ast.SetComp():
                    return True
                case ast.arg(annotation=annotation) | ast.FunctionDef(returns=annotation):
                    return annotation is not None and any(
                        isinstance(part, ast.Name) and part.id in _CONTAINERS for part in ast.walk(annotation)
                    )
                case ast.Subscript(value=value, slice=ast.Slice()) | ast.Call(func=ast.Name() as value):
                    return self._is_container(module, value) or (
                        isinstance(node, ast.Call) and _called_name(node) in {"list", "tuple", "sorted"}
                    )
                case ast.Name():
                    return any(
                        self._makes_container(owner, value) for owner, value in self._bindings(module, node.id, node)
                    )
            return False
        finally:
            self._sizing.discard(node)

    def _makes_container(self, module: _Module, value: ast.AST | _Unknown) -> bool:
        """Whether a binding of a name makes the name a container."""
        parent = None if isinstance(value, _Unknown) else module.parents.get(value)
        if isinstance(parent, (ast.For, ast.AsyncFor, ast.comprehension)):  # the name is an item of the value
            return False
        added = isinstance(parent, ast.Call) and _called_name(parent) in ("append", "extend", "insert")
        return added or self._is_container(module, value)

    def _broken_markup(self, module: _Module, node: ast.AST) -> list[str]:
        """Operations that change escaped text, and a second escape of it."""
        match node:
            case ast.Call(func=ast.Attribute(value=receiver, attr=name)) if name in _CHANGING_METHODS:
                broken = self.holds_markup(module, receiver) and not self._is_container(module, receiver)
            case ast.Subscript(value=receiver, ctx=ast.Load()):
                broken = self.holds_markup(module, receiver) and not self._is_container(module, receiver)
            case ast.FormattedValue(value=value) if node.format_spec is not None or node.conversion != -1:
                broken = self.holds_markup(module, value)
            case ast.Call(func=ast.Name(id=name), args=[value, *_]) if name in _ESCAPES:
                styled = {keyword.arg: keyword.value for keyword in node.keywords}.get("styled")
                if (styled is None or _is_false(styled)) and self.holds_markup(module, value):
                    return [f"escaped twice: {ast.unparse(node)}"]
                return []
            case _:
                return []
        return [f"escaped before it was changed: {ast.unparse(node)}"] if broken else []

    def _is_printable(self, module: _Module, node: ast.AST | _Unknown) -> bool:
        """Whether text for something that prints it as it is holds no value but through ``printable()``."""
        check = functools.partial(self._is_printable, module)
        match node:
            case ast.Call(func=ast.Name(id="printable")):
                return True
            case ast.JoinedStr(values=values):
                return all(map(check, values))
            case ast.FormattedValue(value=value):
                return check(value)
            case ast.BinOp(left=left, right=right):
                return check(left) and check(right)
            case ast.Name():
                bindings = self._bindings(module, node.id, node)
                return bool(bindings) and all(self._is_printable(owner, value) for owner, value in bindings)
        return self.is_markup(module, node) and not self.holds_markup(module, node)

    # ── Rules ─────────────────────────────────────────────────────────────

    def violations(self) -> list[str]:
        found: list[tuple[_Module, ast.expr, str]] = []
        for module in self.modules.values():
            for node in ast.walk(module.tree):
                if isinstance(node, ast.expr):
                    found += [(module, node, text) for text in self._broken_markup(module, node)]
                if (
                    isinstance(node, ast.Attribute) and node.attr in _MARKUP_METHODS
                    and not (isinstance(call := module.parents[node], ast.Call) and call.func is node)
                ):
                    found.append((module, node, f"call it by its name: {ast.unparse(node)}"))
                if isinstance(node, ast.Call):
                    found += [(module, node, text) for text in self._check_call(module, node)]
                elif isinstance(node, _Function) and _mentions_markup(node.returns) and node.name not in _ESCAPES:
                    found += [
                        (module, value, "returned as Markup, but not markup: " + ast.unparse(value))
                        for value in (n.value for n in _own_nodes(node) if isinstance(n, ast.Return))
                        if value is not None and not self.is_markup(module, value)
                    ]
        path = {name: name.removeprefix(f"{_PACKAGE}.").replace(".", "/") + ".py" for name in self.modules}
        return [f"{path[module.name]}:{node.lineno}: {text}" for module, node, text in found]

    def _check_call(self, module: _Module, call: ast.Call) -> list[str]:
        name = _called_name(call)
        source = module.imports.get(name, ("",))[0]
        from_rich = isinstance(call.func, ast.Name) and source.split(".")[0] == "rich"
        keywords = {keyword.arg: keyword.value for keyword in call.keywords}
        plain = _is_false(keywords.get("markup"))
        if from_rich and source == "rich.console" and module.name != _CONSOLE_MODULE:
            return ["consoles come from make_console()"]
        if name == "from_markup" or (name in _SELF_PARSING and from_rich) or name == "status":
            strings = [arg for arg in call.args if isinstance(arg, (ast.Constant, ast.JoinedStr, ast.BinOp))]
            if strings and not plain:
                return [f"{name}() parses markup by itself, with emoji codes: give it a Text or markup=False"]
            return []

        is_method = isinstance(call.func, ast.Attribute)
        if is_method and (name == "add_task" or "description" in keywords):
            values = [*(call.args[:1] if name == "add_task" else []), *(
                value for key, value in keywords.items() if key == "description"
            )]
            return [
                f"needs printable(), and no markup: {ast.unparse(value)}"
                for value in values if not self._is_printable(module, value)
            ]
        if (is_method and name in _PLAIN_SINKS) or (name == "print" and plain):
            return [
                f"escaped for {name}(), which prints text as it is: {ast.unparse(value)}"
                for value in [*call.args, *keywords.values()] if self.holds_markup(module, value, literals=False)
            ]
        if (is_method and name in _MARKUP_METHODS) or (from_rich and name != "Text"):
            values = [*call.args, *(value for key, value in keywords.items() if key in _MARKUP_KEYWORDS)]
        elif name == "replace" and (source == "dataclasses" or ast.unparse(call.func) == "dataclasses.replace"):
            fields = [
                field for other in self.modules.values() for cls in other.tree.body if isinstance(cls, ast.ClassDef)
                for field in _fields(cls) if _mentions_markup(field.annotation)
            ]
            values = [value for key, value in keywords.items() if key in {field.arg for field in fields}]
        else:
            values = self._markup_arguments(module, call)
        return [
            *(f"not escaped: {ast.unparse(value)}" for value in values if not self.is_markup(module, value)),
            *self._escaped_getters(module, call),
        ]

    def _escaped_getters(self, module: _Module, call: ast.Call) -> list[str]:
        """The ``text`` getters of a ``Column`` or ``Field`` that return markup."""
        cls = self._class(module, call.func.id) if isinstance(call.func, ast.Name) else None
        given = [] if cls is None else [
            *zip([field.arg for field in _fields(cls)], call.args, strict=False),
            *((keyword.arg, keyword.value) for keyword in call.keywords),
        ]
        return [
            f"escaped twice, as `text` is escaped: {ast.unparse(value)}"
            for name, value in given if name == "text" and self.holds_markup(module, value)
        ]

    def _markup_arguments(self, module: _Module, call: ast.Call) -> list[ast.expr]:
        """The arguments given to parameters annotated ``Markup``."""
        function = self._function(module, call)
        if function is not None:
            positional = [*function.args.posonlyargs, *function.args.args]
            parameters = _parameters(function)
        else:
            cls = self._class(module, _called_name(call)) if isinstance(call.func, ast.Name) else None
            if cls is None:
                return []
            positional = parameters = _fields(cls)
        by_name = {parameter.arg: parameter for parameter in parameters}
        given = [
            *zip(positional, call.args, strict=False),
            *((by_name[k.arg], k.value) for k in call.keywords if k.arg in by_name),
        ]
        return [value for parameter, value in given if _mentions_markup(parameter.annotation)]


def _is_false(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and node.value is False


def _cli_sources() -> dict[str, str]:
    return {
        ".".join([_PACKAGE, *path.relative_to(_ROOT).with_suffix("").parts]): path.read_text(encoding="utf-8")
        for path in sorted(_ROOT.rglob("*.py"))
    }


def test_every_value_in_markup_is_escaped() -> None:
    assert _Checker(_cli_sources()).violations() == []


# ── The check itself ──────────────────────────────────────────────────────────


_DATACLASS = (
    "class C:\n"
    "    show: Callable[[int], Markup] | None\n"
    "    get: Callable[[int], str]\n"
    "    title: Markup | None = None\n"
)


_COLUMN = (
    "class Column:\n"
    "    header: Markup | None\n"
    "    text: Callable[[int], str | None] | None = None\n"
    "    markup: Callable[[int], Markup] | None = None\n"
)


def _violations(source: str) -> list[str]:
    return _Checker({f"{_PACKAGE}.sample": source}).violations()


@pytest.mark.parametrize(
    "source",
    [
        "def f(wl): console.print(f'Workload: {wl.name}')",
        "def f(wl): console.print('Workload: ' + wl.name)",
        "def f(wl): err_console.print(wl.name)",
        "def f(name: str): console.print(name)",
        "def f(wl): console.print(f'{wl.name:<20}')",
        "def f(wl): console.print(f'{wl.name!r}')",
        "def f(wl): console.print(wl.name or '-')",
        "def f(wl): console.print(wl.name if wl else '-')",
        "def f(names): console.print(', '.join(names))",
        "def f(names): console.print(', '.join(n for n in names))",
        "def f(wl):\n    label = '-'\n    if wl: label = wl.name\n    console.print(label)",
        "def f(wl):\n    label = 'x'\n    label += wl.name\n    console.print(label)",
        "def f(wl):\n    name = wl.name\n    def g(): console.print(name)",
        "def f(items):\n    for item in items: console.print(item)",
        "def f(run):\n    try: run()\n    except OSError as exc: console.print(f'{exc}')",
        "def f(t, wl): t.add_row('a', wl.name)",
        "def f(t, wl):\n    row = ['a']\n    row.append(wl.name)\n    t.add_row(*row)",
        "def f(t, wl):\n    row = ['a']\n    row += [wl.name]\n    t.add_row(*row)",
        "def f(t, wl): t.add_column(wl.name)",
        "def f(wl): console.print(cell(wl.name, styled=True))",
        "def f(wl): console.print(cell(None, wl.name))",
        "def g(wl) -> str: return wl.name\ndef f(wl): console.print(g(wl))",
        "def f(wl) -> Markup: return wl.name",
        "def fail(message: Markup): pass\ndef f(wl): fail(f'{wl.name} failed')",
        "def fail(message: Markup): pass\ndef f(wl): fail(message=wl.name)",
        "def f(show: Callable[[int], Markup]): pass\ndef g(i) -> str: return i.name\nf(g)",
        "def f(show: Callable[[int], str]): console.print(show(1))",
        _DATACLASS + "C(lambda wl: wl.name, get)",
        _DATACLASS + "C(None, get, title=wl.name)",
        _DATACLASS + "def g(wl) -> str: return wl.name\nC(g, get)",
        _DATACLASS + "def f(c: C): console.print(c.get(1))",
        _DATACLASS + "def f(c: C): console.print(c.name)",
        _DATACLASS + "def f(cs: Sequence[C[int]]):\n    for c in cs: console.print(c.get(1))",
        _DATACLASS + "def f(wl): console.print(wl.title)",
        "from rich.panel import Panel\ndef f(wl): Panel(wl.name)",
        "from rich.table import Table\ndef f(wl): Table(title=wl.name)",
        "from rich.console import Console\nc = Console()",
        "from rich.progress import TextColumn\nTextColumn('{task.description}')",
        "from rich.progress import Progress\nProgress('{task.description}')",
        "from rich.text import Text\ndef f(wl): Text.from_markup(f'{wl.name}')",
        "def f(message): console.status(f'[dim]{message}[/dim]')",
        "def f(name): typer.confirm(f'Clear {esc(name)}?')",
        "def f(name): console.print(esc(name), markup=False)",
        # Escaped twice
        "def f(wl): console.print(esc(esc(wl.name)))",
        "def f(wl): console.print(cell(esc(wl.name)))",
        "def f(wl):\n    name = esc(wl.name)\n    console.print(cell(name, styled=False))",
        "def f(name: Markup): console.print(esc(name))",
        "def g(wl) -> Markup: return f'[dim]{esc(wl.name)}[/dim]'\ndef f(wl): console.print(esc(g(wl)))",
        _COLUMN + "Column('a', lambda wl: esc(wl.name))",
        _COLUMN + "Column('a', text=lambda wl: cell(wl.name))",
        _COLUMN + "def g(wl) -> Markup: return '[green]ok[/green]'\nColumn('a', g)",
        _COLUMN + "def g(wl) -> str: return esc(wl.name)\nColumn('a', g)",
        _COLUMN + "Column('a', markup=lambda wl: wl.name)",
        _COLUMN + "def f(c): dataclasses.replace(c, markup=lambda wl: wl.name)",
        "from dataclasses import replace\n" + _COLUMN + "def f(c, wl): replace(c, header=wl.name)",
        # Changed after it was escaped
        "def f(wl): console.print(esc(wl.name).upper())",
        "def f(wl): console.print(cell(wl.name).title())",
        "def f(wl): console.print(esc(wl.name)[:20])",
        "def f(wl): console.print(esc(wl.name)[0])",
        "def f(wls):\n    names = [esc(wl.name) for wl in wls]\n    for name in names: console.print(name[:20])",
        "def f(wl): console.print(f'{esc(wl.name):<20}')",
        "def f(wl): console.print(f'{esc(wl.name)!r}')",
        "def f(wl):\n    name = esc(wl.name)\n    console.print(f'{name:>{WIDTH}}')",
        "def f(label: Markup): console.print(f'{label:<20}')",
        "def f(wl): console.print(esc(wl.name).ljust(5))",
        "def f(wl): console.print('{}'.format(esc(wl.name)))",
        "def f(wl): return esc(wl.name).replace('a', 'b')",
        # Not escaped, elsewhere
        "def f(wl): console.rule(wl.name)",
        "def f(wl): console.rule(title=wl.name)",
        "def f(wl): console.log(wl.name)",
        "def f(t, wl): t.add_column('x', footer=wl.name)",
        "from rich.table import Table\ndef f(wl): Table(caption=wl.name)",
        "from rich.panel import Panel\ndef f(wl): console.print(Panel('x', subtitle=wl.name))",
        "def f(p, wl): p.update(1, description=wl.name)",
        "def f(p, wl): p.update(1, description=f'[b]{printable(wl.name)}')",
        "def f(p, wl): p.add_task(f'Copying {wl.name}')",
        "def f(p, wl): p.add_task(description=f'Copying {wl.name}')",
        "def f(wl):\n    show = console.print\n    show(wl.name)",
        "def f(t, rows): list(map(t.add_row, rows))",
        # Escaped for text that is printed as it is
        "def f(name): _prompt.prompt(options, text=esc(name))",
        "def f(name): ctx.fail(message=esc(name))",
        "def f(name): typer.echo(message=f'{esc(name)}')",
        "def f(name):\n    text = esc(name)\n    typer.confirm(text)",
        "def f(p, name): p.add_task(description=esc(name))",
    ],
)
def test_check_finds_violation(source: str) -> None:
    violations = _violations(source)

    assert len(violations) == 1
    assert re.match(r"sample\.py:[1-9]: ", violations[0])


@pytest.mark.parametrize(
    "source",
    [
        "console.print('[bold]Site[/bold]')",
        "def f(wl): console.print(f'Workload: [bold]{esc(wl.name)}[/bold]')",
        "def f(wl): console.print('Workload: ' + cell(wl.name))",
        "def f(names): console.print(', '.join(esc(n) for n in names))",
        "def f(n: int): console.print(f'{n} of {n + 1}')",
        "def f(t): console.print(f'{t.hour:02d}')",
        "def f(plan): console.print(f'{plan.workload_count}')",
        "def f(names): console.print(f'{len(names)}')",
        "LABELS = {1: 'one'}\ndef f(n): console.print(LABELS.get(n, n.value))",
        "def g(s) -> Markup: return '[red]' + esc(s)\ndef f(s): console.print(g(s))",
        "def f(value: Markup): console.print(f'  {value}')",
        "def f(rows: Sequence[tuple[Markup, Markup]]):\n    for k, v in rows: console.print(f'{k} {v}')",
        "def f(t, row_fn: Callable[[Any], list[Markup]]): t.add_row(*row_fn(1))",
        "def f(t, wl):\n    row = [cell(wl.name)]\n    row += [cell(wl.id)]\n    t.add_row(*row)",
        _DATACLASS + "C(lambda wl: esc(wl.name), lambda wl: wl.name, title='x')",
        _DATACLASS + "def f(c: C): console.print(c.title)",
        _DATACLASS + (
            "def f(t, cs: Sequence[C[int]]):\n"
            "    kept = [c for c in cs if c.title]\n"
            "    t.add_row(*[c.show(1) for c in kept])"
        ),
        "def g() -> Table: return x\ndef f():\n    t = g()\n    console.print(t)",
        "def f(name): typer.confirm(f'Clear {name}?')",
        "def f(name): console.print(name, markup=False)",
        "from rich.text import Text\ndef f(message): console.status(Text(message))",
        "def f(wl): console.print(cell(f'[dim]{esc(wl.name)}[/dim]', styled=True))",
        "def f(wl): console.print(esc(wl.name.upper()[:20]))",
        "def f(wl): console.print(esc(f'{wl.name:<20}'))",
        "def pad(text: Markup, n: int) -> Markup: return text + ' ' * n\ndef f(wl): console.print(pad(esc(wl.name), 20))",
        "def f(names):\n    lines = [esc(n) for n in names]\n    console.print(lines[0])\n    for n in lines[1:]: console.print(n)",
        _COLUMN + "Column('a', lambda wl: wl.name)",
        _COLUMN + "def g(wl) -> Markup: return f'{len(wl.name)} B'\nColumn('a', g)",
        _COLUMN + "Column('a', markup=lambda wl: esc(wl.name))",
        "def f(p, wl): p.add_task(f'Copying {printable(wl.name)}')",
        "def f(p, n: int): p.update(1, completed=n, description=f'{n} files')",
        "def f(name): ctx.fail(message=f'No {name}')",
        "def f(): _prompt.confirm_or_no(options, 'Cancel? [y/n]')",
        "def f(wl): console.rule(esc(wl.name))",
    ],
)
def test_check_accepts(source: str) -> None:
    assert _violations(source) == []


def test_check_follows_imports_between_modules() -> None:
    sources = {
        f"{_PACKAGE}._labels": "LABELS = {1: 'one'}\ndef plain(x) -> str: return x\ndef styled(x) -> Markup: return esc(x)",
        f"{_PACKAGE}.commands.sample": (
            f"from {_PACKAGE}._labels import LABELS, plain, styled\n"
            "def f(x):\n"
            "    console.print(LABELS[x])\n"
            "    console.print(styled(x))\n"
            "    console.print(plain(x))\n"
        ),
    }

    assert _Checker(sources).violations() == ["commands/sample.py:5: not escaped: plain(x)"]
