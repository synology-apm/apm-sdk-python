"""MCP coverage check: SDK methods <-> mcp_coverage.toml <-> registered tools.

Pass 1 — manifest internal consistency: every sdk_path listed in the manifest
         (across [[mapping]] and [[not_exposed]]) must appear only once.

Pass 2 — manifest -> SDK: every sdk_path in the manifest must resolve to a real
         public async method or async context manager on APMClient (catches
         typos and renamed/removed SDK methods).

Pass 3 — SDK -> manifest: every public async method (or async context manager)
         reachable from APMClient
         (walking collection properties, excluding session-lifecycle methods
         connect()/disconnect()) must appear in at least one manifest entry
         (catches new SDK methods added without a coverage decision).

Pass 4 — manifest -> registered tools: every [[mapping]] mcp_tool must appear
         in tool_required_modes()'s tool names (every tool the server can
         register, regardless of which mode would actually enable it).

Pass 5 — registered tools -> manifest: every registered tool must have at
         least one [[mapping]] entry.

Pass 6 — manifest mode -> actual registration mode: every [[mapping]] `mode`
         must match the tool's actual required mode, as recorded by
         ToolRegistrar during registration (catches a tool's inline mode_allows()
         gate drifting out of sync with the manifest's declared mode).

Exit code 0 = clean; non-zero = errors printed to stderr.
"""
from __future__ import annotations

import inspect
import sys
import tomllib
from pathlib import Path
from typing import Any

from synology_apm.sdk import APMError

MANIFEST = Path(__file__).parent / "mcp_coverage.toml"

# Session lifecycle methods, not domain operations — excluded from SDK surface walk.
_TOP_LEVEL_EXCLUDE = {"connect", "disconnect"}


def _load_manifest() -> dict[str, Any]:
    with open(MANIFEST, "rb") as f:
        return tomllib.load(f)


def _is_async_api(obj: Any) -> bool:
    """An async method, or an @asynccontextmanager method (used as `async with`)."""
    return inspect.iscoroutinefunction(obj) or inspect.isasyncgenfunction(getattr(obj, "__wrapped__", None))


def _resolve_sdk_path(client: Any, path: str) -> bool:
    """Return True if the dotted path resolves to a real async method or async context manager on client."""
    obj: Any = client
    for segment in path.split("."):
        try:
            obj = getattr(obj, segment)
        except (AttributeError, APMError):
            return False
    return _is_async_api(obj)


def _walk_sdk_surface(obj: Any, prefix: str = "") -> set[str]:
    """Return the dotted paths of every public async method (or async context manager) reachable from obj.

    Recurses into properties/attributes that are themselves SDK collection
    instances (identified by their module living under synology_apm.sdk.collections);
    a try/except around each getattr skips properties that raise an APMError before
    connect() (e.g. APMClient.my_server) without needing to special-case them.
    """
    paths: set[str] = set()
    for name in dir(obj):
        if name.startswith("_"):
            continue
        try:
            member = getattr(obj, name)
        except APMError:
            continue
        path = f"{prefix}.{name}" if prefix else name
        if _is_async_api(member):
            paths.add(path)
        elif type(member).__module__.startswith("synology_apm.sdk.collections"):
            paths |= _walk_sdk_surface(member, path)
    return paths


def main() -> int:
    data = _load_manifest()
    mappings = data.get("mapping", [])
    not_exposed = data.get("not_exposed", [])

    errors: list[str] = []

    # ── Pass 1: manifest internal consistency ─────────────────────────────────
    mapped_tools = {m["mcp_tool"] for m in mappings}
    all_sdk_paths = [m["sdk_path"] for m in mappings] + [n["sdk_path"] for n in not_exposed]
    seen: set[str] = set()
    for path in all_sdk_paths:
        if path in seen:
            errors.append(f"duplicate sdk_path in manifest: {path!r}")
        seen.add(path)

    # ── Pass 2: manifest → SDK ─────────────────────────────────────────────────
    from synology_apm.sdk import APMClient

    client = APMClient("check-mcp-coverage", "x", "x")

    unresolved = [path for path in all_sdk_paths if not _resolve_sdk_path(client, path)]
    if unresolved:
        errors.append("manifest sdk_path entries that do not resolve to a real SDK method:")
        errors.extend(f"  {path}" for path in unresolved)

    # ── Pass 3: SDK → manifest ─────────────────────────────────────────────────
    sdk_surface = _walk_sdk_surface(client) - _TOP_LEVEL_EXCLUDE
    unmapped_sdk = sorted(sdk_surface - set(all_sdk_paths))
    if unmapped_sdk:
        errors.append("SDK methods with no [[mapping]] or [[not_exposed]] manifest entry:")
        errors.extend(f"  {path}" for path in unmapped_sdk)

    # ── Pass 4/5/6: manifest ↔ registered tools ─────────────────────────────────
    from synology_apm.mcp._server import tool_required_modes

    try:
        required_modes = tool_required_modes()
    except Exception as exc:  # noqa: BLE001 -- reported as a finding of this check
        errors.append(f"failed to instantiate MCP server: {exc}")
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    registered = set(required_modes)

    # Every [[mapping]] mcp_tool must be registered
    stale: list[str] = [
        f"  manifest claims tool {m['mcp_tool']!r} (sdk: {m['sdk_path']!r}) but it is not registered"
        for m in mappings
        if m["mcp_tool"] not in registered
    ]
    if stale:
        errors.append("stale [[mapping]] entries — tool not registered in admin mode:")
        errors.extend(stale)

    # Every registered tool must appear in at least one [[mapping]] entry
    unmapped = sorted(registered - mapped_tools)
    if unmapped:
        errors.append("registered tools missing from mcp_coverage.toml [[mapping]]:")
        errors.extend(f"  {t}" for t in unmapped)

    # Every [[mapping]] `mode` must match the tool's actual required mode
    mode_mismatches: list[str] = []
    for m in mappings:
        tool, declared_mode = m["mcp_tool"], m["mode"]
        actual_mode = required_modes.get(tool)
        if actual_mode is not None and actual_mode != declared_mode:
            mode_mismatches.append(
                f"  {tool}: manifest declares mode={declared_mode!r} but is actually "
                f"gated at mode={actual_mode!r}"
            )
    if mode_mismatches:
        errors.append("manifest mode does not match actual tool registration mode:")
        errors.extend(mode_mismatches)

    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    print(
        f"OK: {len(mappings)} mapped, {len(not_exposed)} excluded, "
        f"{len(registered)} registered tools all accounted for."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
