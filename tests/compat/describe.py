"""Describe what the SDK, CLI and MCP server expose: the public SDK surface and the CLI command
tree, the `to_dict()` output of the SDK's classes, what the CLI's commands print, the raw API
values of the SDK's enum codecs, and the MCP server's tools and resources.

Regenerate the snapshots next to this file with `uv run python -m tests.compat.describe --write`;
without `--write` the command prints the differences and exits non-zero when there are any.

The surface and the command tree are read by introspection of the imported packages. A sequence
whose order matters to callers (parameters, dataclass fields, enum members) is a list; everything
else is a dict. Only in the `to_dict()` outputs does the order of a dict's keys count: it is
recorded and compared.
Annotations are recorded as written in the source, which keeps the description identical across
Python versions. The outputs are those for the models in `representatives.py`; `cli_output.py` runs
the commands, in the modes it and `cli_actions.py` list. `mcp_tools.py` describes the MCP server.
"""
from __future__ import annotations

import argparse
import ast
import builtins
import dataclasses
import difflib
import functools
import importlib
import inspect
import json
import pkgutil
import sys
import textwrap
from collections.abc import Iterator
from enum import Enum
from pathlib import Path
from types import ModuleType, UnionType
from typing import Any, ForwardRef, Union, get_args, get_origin

import typer

import synology_apm.sdk
import synology_apm.sdk.collections
from synology_apm.cli.main import app as cli_app
from synology_apm.sdk._codec import EnumCodec
from tests.compat import cli_actions, cli_output
from tests.compat.mcp_tools import describe_mcp_tools
from tests.compat.representatives import representative_models

SDK_SNAPSHOT = Path(__file__).with_name("sdk_api.json")
CLI_SNAPSHOT = Path(__file__).with_name("cli_tree.json")
MODEL_SNAPSHOT = Path(__file__).with_name("model_dicts.json")
CODEC_SNAPSHOT = Path(__file__).with_name("enum_codecs.json")
MCP_SNAPSHOT = Path(__file__).with_name("mcp_tools.json")
WRITE_COMMAND = "uv run python -m tests.compat.describe --write"

_MAX_DIFF_LINES = 40
_MAX_VALUE_LENGTH = 160

# Dunder methods that callers reach through syntax (`async with`, `for`, ...).
_PROTOCOL_METHODS = frozenset({
    "__aenter__", "__aexit__", "__enter__", "__exit__", "__aiter__", "__anext__", "__iter__", "__next__",
    "__len__", "__getitem__", "__contains__", "__call__",
})


# ── Values and annotations ────────────────────────────────────────────────────


def _render_value(value: Any) -> str | None:
    """Return a stable repr of a plain value, or None when it has none.

    Plain values are scalars, enum members and classes, and unions, containers and dataclass
    instances made of those. Sets and dicts are sorted: their order is not part of their value.
    """
    if value is None or isinstance(value, (str, int, float, bool, bytes, Enum)):
        return repr(value)
    if isinstance(value, type):
        return value.__name__
    if get_origin(value) in (Union, UnionType):
        return " | ".join(_render_value(member) or _render_annotation(member) for member in get_args(value))
    if dataclasses.is_dataclass(value):
        fields = [(field.name, _render_value(getattr(value, field.name))) for field in dataclasses.fields(value)]
        if any(rendered is None for _, rendered in fields):
            return None
        return f"{type(value).__name__}({', '.join(f'{name}={rendered}' for name, rendered in fields)})"
    if isinstance(value, dict):
        pairs = [(_render_value(k), _render_value(v)) for k, v in value.items()]
        if any(k is None or v is None for k, v in pairs):
            return None
        return "{" + ", ".join(sorted(f"{k}: {v}" for k, v in pairs)) + "}"
    if isinstance(value, (tuple, list, set, frozenset)):
        items = [_render_value(item) for item in value]
        rendered = [item for item in items if item is not None]
        if len(rendered) != len(items):
            return None
        if isinstance(value, (set, frozenset)):
            rendered.sort()
        return f"{type(value).__name__}({', '.join(rendered)})"
    return None


def _render_default(value: Any) -> str:
    """Return the repr of a default, or its type name when the repr is not stable."""
    rendered = _render_value(value)
    if rendered is not None:
        return rendered
    # The placeholder a generated dataclass __init__ uses for a default_factory field.
    return "<factory>" if repr(value) == "<factory>" else f"<{type(value).__name__}>"


def _render_annotation(annotation: Any) -> str:
    if isinstance(annotation, ForwardRef):  # How NamedTuple keeps a string before Python 3.14.
        return annotation.__forward_arg__
    return annotation if isinstance(annotation, str) else inspect.formatannotation(annotation)


# ── Functions ─────────────────────────────────────────────────────────────────


def _function_kind(function: Any) -> str:
    if inspect.iscoroutinefunction(function):
        return "coroutine function"
    if inspect.isasyncgenfunction(function):
        return "async generator function"
    if inspect.isgeneratorfunction(function):
        return "generator function"
    return "function"


def _describe_function(function: Any) -> dict[str, Any]:
    signature = inspect.signature(function)
    parameters = []
    for parameter in signature.parameters.values():
        entry: dict[str, Any] = {"name": parameter.name, "kind": parameter.kind.description}
        if parameter.annotation is not inspect.Parameter.empty:
            entry["annotation"] = _render_annotation(parameter.annotation)
        if parameter.default is not inspect.Parameter.empty:
            entry["default"] = _render_default(parameter.default)
        parameters.append(entry)
    description: dict[str, Any] = {"kind": _function_kind(function), "parameters": parameters}
    if signature.return_annotation is not inspect.Signature.empty:
        description["returns"] = _render_annotation(signature.return_annotation)
    if hasattr(function, "__wrapped__"):
        # e.g. an async generator turned into a context manager by its decorator.
        description["wraps"] = _function_kind(inspect.unwrap(function))
    return description


# ── Classes ───────────────────────────────────────────────────────────────────


def _is_defined_in(cls: type, package: str) -> bool:
    return cls.__module__ == package or cls.__module__.startswith(f"{package}.")


def _package_mro(cls: type, package: str) -> list[type]:
    return [base for base in cls.__mro__ if _is_defined_in(base, package)]


def _is_public(name: str) -> bool:
    return not name.startswith("_") or name == "__init__" or name in _PROTOCOL_METHODS


def _describe_attribute(value: Any) -> dict[str, Any]:
    """Describe one class attribute, as found in the class namespace."""
    if isinstance(value, (classmethod, staticmethod)):
        return {**_describe_function(value.__func__), "binding": type(value).__name__}
    if isinstance(value, property):
        description: dict[str, Any] = {"kind": "property", "has_setter": value.fset is not None}
        returns = inspect.signature(value.fget).return_annotation if value.fget else inspect.Signature.empty
    elif isinstance(value, functools.cached_property):
        description = {"kind": "cached_property"}
        returns = inspect.signature(value.func).return_annotation
    elif inspect.isfunction(value):
        return _describe_function(value)
    else:
        return _describe_constant(value)
    if returns is not inspect.Signature.empty:
        description["returns"] = _render_annotation(returns)
    return description


def _describe_constant(value: Any) -> dict[str, Any]:
    if isinstance(value, Path):
        type_name = "Path"  # The concrete type depends on the platform, the value on the machine.
    elif get_origin(value) in (Union, UnionType):
        type_name = "Union"  # The type of a union object depends on the Python version.
    else:
        type_name = type(value).__name__
    description: dict[str, Any] = {"kind": "value", "type": type_name}
    rendered = _render_value(value)
    if rendered is not None:
        description["value"] = rendered
    return description


def _instance_attributes(cls: type, package: str) -> list[str]:
    """Names of the public attributes that the class's own __init__ methods assign on self.

    Such an attribute (e.g. an exception's `resource_id`) exists on no class namespace, so the
    names come from the source of each __init__. Generated ones have no source and are covered
    by the dataclass fields.
    """
    names: set[str] = set()
    for base in _package_mro(cls, package):
        init = vars(base).get("__init__")
        if not inspect.isfunction(init) or init.__code__.co_filename.startswith("<"):
            continue
        function = ast.parse(textwrap.dedent(inspect.getsource(init))).body[0]
        self_name = init.__code__.co_varnames[0]
        names.update(
            node.attr
            for node in ast.walk(function)
            if isinstance(node, ast.Attribute)
            and isinstance(node.ctx, ast.Store)
            and isinstance(node.value, ast.Name)
            and node.value.id == self_name
            and not node.attr.startswith("_")
        )
    return sorted(names)


def _describe_field(field: dataclasses.Field[Any]) -> dict[str, Any]:
    description: dict[str, Any] = {
        "name": field.name,
        "annotation": _render_annotation(field.type),
        "init": field.init,
        "kw_only": field.kw_only,
    }
    if field.default is not dataclasses.MISSING:
        description["default"] = _render_default(field.default)
    if field.default_factory is not dataclasses.MISSING:
        description["has_default_factory"] = True
    return description


def _describe_dataclass_parameters(cls: Any) -> dict[str, bool]:
    parameters = cls.__dataclass_params__
    init_fields = [field for field in dataclasses.fields(cls) if field.init]
    return {
        "frozen": parameters.frozen,
        "eq": parameters.eq,
        "order": parameters.order,
        # Python 3.11 does not keep the decorator's kw_only argument; the fields show its effect.
        "kw_only": bool(init_fields) and all(field.kw_only for field in init_fields),
        "slots": "__slots__" in vars(cls),
    }


def _is_internal_constructor(cls: type) -> bool:
    """Whether only the SDK can construct cls: its __init__ takes the private HTTP session."""
    init = inspect.getattr_static(cls, "__init__", None)
    annotations = getattr(init, "__annotations__", {})
    return any("WebAPISession" in _render_annotation(annotation) for annotation in annotations.values())


def describe_class(cls: type, package: str) -> dict[str, Any]:
    """Describe a class; members inherited from classes outside `package` are left out.

    Private base classes and constructors only the SDK can call are how the SDK is built, not
    what callers use, so they are left out; the members a private base contributes are listed.
    """
    package_mro = _package_mro(cls, package)
    description: dict[str, Any] = {
        "kind": "class",
        "bases": [
            base.__name__
            for base in cls.__mro__[1:]
            if (base in package_mro and not base.__name__.startswith("_"))
            or (base.__module__ == builtins.__name__ and base is not object)
        ],
    }
    covered: set[str] = set()  # names described by a list of fields or members

    if issubclass(cls, Enum):
        description["kind"] = "enum"
        description["members"] = [
            {"name": name, "value": _render_default(member.value)} for name, member in cls.__members__.items()
        ]
        covered.update(cls.__members__)
    if dataclasses.is_dataclass(cls):
        description["dataclass"] = _describe_dataclass_parameters(cls)
        description["fields"] = [_describe_field(field) for field in dataclasses.fields(cls)]
        covered.update(field.name for field in dataclasses.fields(cls))
    annotations = {
        name: _render_annotation(annotation)
        for base in reversed(package_mro)
        for name, annotation in inspect.get_annotations(base).items()
    }
    namedtuple_fields = getattr(cls, "_fields", None) if issubclass(cls, tuple) else None
    if namedtuple_fields is not None:
        defaults: dict[str, Any] = getattr(cls, "_field_defaults", {})
        description["namedtuple_fields"] = [
            {"name": name, "annotation": annotations[name]}
            | ({"default": _render_default(defaults[name])} if name in defaults else {})
            for name in namedtuple_fields
        ]
        covered.update(namedtuple_fields)

    names = {name for base in package_mro for name in vars(base)}
    attributes = {
        name: _describe_attribute(inspect.getattr_static(cls, name))
        for name in names - covered
        if _is_public(name) and not (name == "__init__" and _is_internal_constructor(cls))
    }
    for name, annotation in annotations.items():
        if name not in covered and _is_public(name):
            attributes.setdefault(name, {"kind": "annotation only"})["annotation"] = annotation
    description["attributes"] = attributes
    instance_attributes = _instance_attributes(cls, package)
    if instance_attributes:
        description["instance_attributes"] = instance_attributes
    return description


# ── Exports ───────────────────────────────────────────────────────────────────


def _classes_in_annotation(annotation: Any, module: str, package: str) -> Iterator[type]:
    """Yield the package's classes named anywhere in an annotation written in `module`."""
    namespace = vars(sys.modules[module])
    for node in ast.walk(ast.parse(_render_annotation(annotation), mode="eval")):
        if isinstance(node, ast.Name):
            value = namespace.get(node.id)
            if isinstance(value, type) and _is_defined_in(value, package):
                yield value


def _public_attribute_classes(cls: type, package: str) -> Iterator[tuple[str, type]]:
    """Yield (attribute name, package class) for each public property and annotated attribute."""
    for base in _package_mro(cls, package):
        annotations = dict(inspect.get_annotations(base))
        for name, value in vars(base).items():
            if isinstance(value, property) and value.fget is not None:
                annotations[name] = inspect.signature(value.fget).return_annotation
        for name, annotation in sorted(annotations.items()):
            if not name.startswith("_") and annotation is not inspect.Signature.empty:
                for found in _classes_in_annotation(annotation, base.__module__, package):
                    yield name, found


def _describe_unexported(exported: dict[str, type], package: str) -> dict[str, Any]:
    """Describe the classes that exported ones expose without exporting them, by access path."""
    described = set(exported.values())
    pending = list(exported.items())
    result: dict[str, Any] = {}
    while pending:
        path, cls = pending.pop(0)
        for name, found in _public_attribute_classes(cls, package):
            if found not in described:
                described.add(found)
                result[f"{path}.{name}"] = {"class": found.__name__, **describe_class(found, package)}
                pending.append((f"{path}.{name}", found))
    return result


def describe_exports(module: ModuleType) -> dict[str, Any]:
    """Describe everything in a package's `__all__`, plus the classes reachable from it."""
    package = module.__name__
    exports: dict[str, Any] = {}
    classes: dict[str, type] = {}
    for name in sorted(module.__all__):
        value = getattr(module, name)
        if isinstance(value, type):
            classes[name] = value
            exports[name] = describe_class(value, package)
        elif inspect.isfunction(value):
            exports[name] = _describe_function(value)
        else:
            exports[name] = _describe_constant(value)
    return {
        "all": sorted(module.__all__),
        "exports": exports,
        "unexported": _describe_unexported(classes, package),
    }


def describe_sdk() -> dict[str, Any]:
    """Describe the public interface of `synology_apm.sdk`."""
    return describe_exports(synology_apm.sdk)


# ── CLI ───────────────────────────────────────────────────────────────────────


def _describe_cli_parameter(parameter: Any) -> dict[str, Any]:
    description: dict[str, Any] = {
        "name": parameter.name,
        "kind": parameter.param_type_name,
        "opts": list(parameter.opts),
        "secondary_opts": list(parameter.secondary_opts),
        "type": parameter.type.name,
        "required": parameter.required,
        "is_flag": getattr(parameter, "is_flag", False),
        "multiple": getattr(parameter, "multiple", False),
        "nargs": parameter.nargs,
        "envvar": parameter.envvar,
        "hidden": getattr(parameter, "hidden", False),
        "help": getattr(parameter, "help", None),
    }
    if not callable(parameter.default):
        description["default"] = _render_default(parameter.default)
    choices = getattr(parameter.type, "choices", None)
    if choices is not None:
        description["choices"] = [str(c.value if isinstance(c, Enum) else c) for c in choices]
    return description


def describe_command(command: Any) -> dict[str, Any]:
    """Describe a command, or a group and everything below it."""
    description: dict[str, Any] = {
        "name": command.name,
        "help": command.help,
        "hidden": command.hidden,
        "deprecated": command.deprecated,
        "parameters": [_describe_cli_parameter(parameter) for parameter in command.params],
    }
    subcommands = getattr(command, "commands", None)
    if subcommands is not None:
        description["commands"] = {name: describe_command(sub) for name, sub in sorted(subcommands.items())}
    return description


def describe_cli() -> dict[str, Any]:
    """Describe the whole `synology-apm-cli` command tree."""
    return describe_command(typer.main.get_command(cli_app))


# ── Outputs ───────────────────────────────────────────────────────────────────


def describe_model_dicts() -> dict[str, Any]:
    """The `to_dict()` output of each representative instance, by class and instance name.

    The names are sorted; the keys of each output keep the order the SDK gives them.
    """
    return {
        class_name: {name: instance.to_dict() for name, instance in sorted(instances.items())}
        for class_name, instances in sorted(representative_models().items())
    }


def describe_cli_output() -> dict[Path, dict[str, str]]:
    """What each covered command prints, by snapshot file and mode."""
    leaves = cli_output.leaf_commands(describe_cli())
    return {
        cli_output.snapshot_path(path): cli_output.describe_output(path, cli_actions.modes_of(path, leaves[path]))
        for path in cli_actions.covered_commands()
    }


# ── Enum codecs ───────────────────────────────────────────────────────────────


def _assigned_names(module: ModuleType) -> set[str]:
    """The names a module assigns at its top level, as opposed to those it imports."""
    tree = ast.parse(inspect.getsource(module))
    targets = [target for node in tree.body if isinstance(node, ast.Assign) for target in node.targets]
    targets += [node.target for node in tree.body if isinstance(node, ast.AnnAssign)]
    return {target.id for target in targets if isinstance(target, ast.Name)}


def sdk_codecs() -> dict[str, EnumCodec[Any, Any]]:
    """Every enum codec of the SDK's collections modules, as `<module>.<name>`."""
    codecs: dict[str, EnumCodec[Any, Any]] = {}
    package = synology_apm.sdk.collections
    for info in pkgutil.iter_modules(package.__path__):
        module = importlib.import_module(f"{package.__name__}.{info.name}")
        assigned = _assigned_names(module)
        for name, value in vars(module).items():
            if isinstance(value, EnumCodec) and name in assigned:
                codecs[f"{info.name}.{name}"] = value
    return codecs


def codec_enum(codec: EnumCodec[Any, Any]) -> type[Enum]:
    """The enum whose members a codec decodes to."""
    return type(next(iter(codec.table.values())))


def _describe_codec(codec: EnumCodec[Any, Any]) -> dict[str, Any]:
    fallback = getattr(codec, "fallback", None)
    enum = codec_enum(codec)
    return {
        "enum": enum.__name__,
        "fallback": fallback.name if fallback is not None else None,
        "aliases": {member.name: raw for member, raw in codec.aliases.items()},
        "members": {
            member.name: {
                "decoded_from": [raw for raw, decoded in codec.table.items() if decoded is member],
                "filter_values": list(codec.filter_values(member)) if member in codec else None,
            }
            for member in enum
        },
    }


def describe_codecs() -> dict[str, Any]:
    """Describe the raw API values each SDK enum codec reads and sends for every member."""
    return {name: _describe_codec(codec) for name, codec in sdk_codecs().items()}


# ── Snapshots and differences ─────────────────────────────────────────────────


def load_snapshot(path: Path) -> dict[str, Any]:
    snapshot: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return snapshot


def _write_snapshot(path: Path, description: dict[str, Any]) -> None:
    text = json.dumps(description, indent=2, sort_keys=path != MODEL_SNAPSHOT, ensure_ascii=False)
    path.write_text(text + "\n", encoding="utf-8", newline="\n")


def _write_cli_output(outputs: dict[Path, dict[str, str]]) -> None:
    for stale in set(cli_output.OUTPUT_DIR.glob("*.txt")) - outputs.keys():
        stale.unlink()
    for path, output in outputs.items():
        path.write_text(cli_output.format_snapshot(output), encoding="utf-8", newline="\n")


def _shorten(text: str, start: int = 0) -> str:
    start = max(0, start - 40)
    end = start + _MAX_VALUE_LENGTH
    return ("..." if start else "") + text[start:end] + ("..." if end < len(text) else "")


def _dump(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=repr)


def _format_change(path: str, old: Any, new: Any) -> str:
    old_text, new_text = (_dump(value) for value in (old, new))
    first_difference = next(
        (i for i, (a, b) in enumerate(zip(old_text, new_text, strict=False)) if a != b),
        min(len(old_text), len(new_text)),
    )
    start = first_difference if max(len(old_text), len(new_text)) > _MAX_VALUE_LENGTH else 0
    return f"changed {path}: {_shorten(old_text, start)} → {_shorten(new_text, start)}"


def _by_name(items: list[Any]) -> dict[str, Any] | None:
    """Index a list by its entries' names (strings name themselves); None when that is ambiguous."""
    names = [str(item.get("name") if isinstance(item, dict) else item) for item in items]
    if len(set(names)) != len(names):
        return None
    return dict(zip(names, items, strict=True))


def diff(old: Any, new: Any, path: str = "") -> list[str]:
    """List the differences between two descriptions, one line per changed path."""
    if old == new and _dump(old) == _dump(new):  # The text tells 1, 1.0 and True apart.
        return []
    if isinstance(old, list) and isinstance(new, list):
        old_items, new_items = _by_name(old), _by_name(new)
        if old_items is None or new_items is None:
            return [_format_change(path, old, new)]
        old_order = [name for name in old_items if name in new_items]
        new_order = [name for name in new_items if name in old_items]
        reordered = [] if old_order == new_order else [_format_change(f"{path} (order)", old_order, new_order)]
        return reordered + diff(old_items, new_items, path)
    if isinstance(old, dict) and isinstance(new, dict):
        lines = []
        for key in [*old, *(key for key in new if key not in old)]:
            key_path = f"{path}.{key}" if path else key
            if key not in new:
                lines.append(f"removed {key_path}: {_shorten(_dump(old[key]))}")
            elif key not in old:
                lines.append(f"added {key_path}: {_shorten(_dump(new[key]))}")
            else:
                lines.extend(diff(old[key], new[key], key_path))
        return lines
    return [_format_change(path, old, new)]


def diff_model_dicts(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """List the differences between two results of `describe_model_dicts()`, key order included."""
    lines = diff(old, new)
    for class_name, instances in old.items():
        for name, output in instances.items():
            if name in new.get(class_name, {}):
                lines += _diff_key_order(output, new[class_name][name], f"{class_name}.{name}")
    return lines


def _diff_key_order(old: Any, new: Any, path: str) -> list[str]:
    """List each dict, at any depth, whose keys present on both sides come in another order."""
    lines = []
    if isinstance(old, dict) and isinstance(new, dict):
        old_order = [key for key in old if key in new]
        new_order = [key for key in new if key in old]
        if old_order != new_order:
            lines.append(f"changed {path} (order): {_dump(old_order)} → {_dump(new_order)}")
        for key in old_order:
            lines += _diff_key_order(old[key], new[key], f"{path}.{key}")
    elif isinstance(old, list) and isinstance(new, list):
        for index, (old_item, new_item) in enumerate(zip(old, new, strict=False)):
            lines += _diff_key_order(old_item, new_item, f"{path}[{index}]")
    return lines


def diff_output(old: dict[str, str], new: dict[str, str]) -> list[str]:
    """List the differences between two outputs of a command, one line per changed line and mode."""
    lines = [f"removed mode {mode!r}" for mode in old if mode not in new]
    lines += [f"added mode {mode!r}" for mode in new if mode not in old]
    for mode, old_text in old.items():
        if mode in new and new[mode] != old_text:
            lines += _diff_lines(f"[{mode}]", old_text.split("\n"), new[mode].split("\n"))
    return lines


def _diff_lines(path: str, old: list[str], new: list[str]) -> list[str]:
    lines = []
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    for operation, old_start, old_end, new_start, new_end in matcher.get_opcodes():
        if operation == "equal":
            continue
        before, after = old[old_start:old_end], new[new_start:new_end]
        paired = min(len(before), len(after))
        for number, (a, b) in enumerate(zip(before, after, strict=False), old_start + 1):
            lines.append(_format_change(f"{path} line {number}", a, b))
        lines += [f"removed {path} line: {_shorten(_dump(line))}" for line in before[paired:]]
        lines += [f"added {path} line: {_shorten(_dump(line))}" for line in after[paired:]]
    return lines


def format_diff(lines: list[str]) -> str:
    """Join difference lines, keeping the first ones when there are many."""
    shown = lines[:_MAX_DIFF_LINES]
    if len(lines) > len(shown):
        shown.append(f"... and {len(lines) - len(shown)} more")
    return "\n".join(shown)


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare what the SDK, CLI and MCP server expose with the snapshots.")
    parser.add_argument("--write", action="store_true", help="Regenerate every snapshot file.")
    write = parser.parse_args().write

    descriptions = {
        SDK_SNAPSHOT: describe_sdk(), CLI_SNAPSHOT: describe_cli(), MODEL_SNAPSHOT: describe_model_dicts(),
        CODEC_SNAPSHOT: describe_codecs(), MCP_SNAPSHOT: describe_mcp_tools(),
    }
    outputs = describe_cli_output()
    if write:
        for path, description in descriptions.items():
            _write_snapshot(path, description)
            print(f"Wrote {path}")
        _write_cli_output(outputs)
        print(f"Wrote {len(outputs)} files to {cli_output.OUTPUT_DIR}")
        return 0

    differences = {
        path: (diff_model_dicts if path == MODEL_SNAPSHOT else diff)(load_snapshot(path), description)
        for path, description in descriptions.items()
    }
    for path, output in outputs.items():
        differences[path] = diff_output(cli_output.load_snapshot(path) if path.exists() else {}, output)
    for path, lines in differences.items():
        if lines:
            print(f"{path.name}:\n{format_diff(lines)}")
    return 1 if any(differences.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
