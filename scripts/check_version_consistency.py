"""Version consistency check: synology-apm-sdk / -cli / -mcp share one lockstep version.

Pass 1 — every package's `project.version` in its own pyproject.toml must equal
         synology-apm-sdk's version (the three packages are released together; see
         CLAUDE.md "Release / Version Bump").

Pass 2 — the `synology-apm-sdk==X.Y.Z` pin in synology-apm-cli's and
         synology-apm-mcp's `project.dependencies` must equal synology-apm-sdk's
         version (catches a version bump that updated a package's own `version`
         field but left its dependency pin on the SDK stale).

Pass 3 — a version in a plugin manifest (`.*-plugin/*.json`, also of a plugin that a
         marketplace lists) or in the front matter of a `skills/*/SKILL.md` must equal
         synology-apm-sdk's version. A manifest without a version is left alone.

Pass 4 — a plugin manifest's MCP server that runs synology-apm-mcp must bound it with `<=`
         to that version: the server is never newer than the plugin's skills, and until PyPI has
         that version the plugin starts the previous one.

`--write` first sets those manifest versions and bounds to synology-apm-sdk's version, then runs the
passes. It never changes a pyproject.toml.

Exit code 0 = clean; non-zero = errors printed to stderr.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).parent.parent
PACKAGES = ("synology-apm-sdk", "synology-apm-cli", "synology-apm-mcp")
PYPROJECT_PATHS = {name: ROOT / "packages" / name / "pyproject.toml" for name in PACKAGES}
_SERVER_BOUND = "synology-apm-mcp<="


def _load(name: str) -> dict[str, Any]:
    with open(PYPROJECT_PATHS[name], "rb") as f:
        return tomllib.load(f)


def _sdk_pin(dependencies: list[str]) -> str | None:
    for dep in dependencies:
        if dep.startswith("synology-apm-sdk=="):
            return dep.split("==", 1)[1]
    return None


def _manifest_versions() -> Iterator[tuple[str, str]]:
    """Yield (where, version) for each version that a plugin or skill manifest carries."""
    for path in sorted(ROOT.glob(".*-plugin/*.json")):
        where = path.relative_to(ROOT).as_posix()
        manifest = json.loads(path.read_text(encoding="utf-8"))
        if "version" in manifest:
            yield where, manifest["version"]
        for plugin in manifest.get("plugins", []):
            if "version" in plugin:
                yield f"{where} plugin {plugin['name']!r}", plugin["version"]
    for path in sorted(ROOT.glob("skills/*/SKILL.md")):
        front_matter = yaml.safe_load(path.read_text(encoding="utf-8").split("---\n")[1])
        if "version" in front_matter:
            yield path.relative_to(ROOT).as_posix(), str(front_matter["version"])


def _server_args(manifest: dict[str, Any]) -> Iterator[tuple[str, list[str]]]:
    """Yield (server name, args) for each MCP server that a plugin manifest starts."""
    for server, config in manifest.get("mcpServers", {}).items():
        yield server, config.get("args", [])


def _server_requirements() -> Iterator[tuple[str, str]]:
    """Yield (where, requirement) for each synology-apm-mcp that a plugin manifest runs."""
    for path in sorted(ROOT.glob(".*-plugin/*.json")):
        for server, args in _server_args(json.loads(path.read_text(encoding="utf-8"))):
            for arg in args:
                if re.split(r"[=<>~!@\[]", arg)[0] == "synology-apm-mcp":
                    yield f"{path.relative_to(ROOT).as_posix()} server {server!r}", arg


def _rewrite_plugin_manifest(text: str, version: str) -> str:
    """Set each version that _manifest_versions() reads and each server bound, keeping the formatting.

    Returns the text unchanged when that would also change another field.
    """
    manifest = json.loads(text)
    carriers = [entry for entry in (manifest, *manifest.get("plugins", [])) if "version" in entry]
    new_text = text
    for old in {entry["version"] for entry in carriers}:
        new_text = re.sub(rf'("version"\s*:\s*)"{re.escape(old)}"', rf'\g<1>"{version}"', new_text)
    for entry in carriers:
        entry["version"] = version
    new_text = re.sub(rf'"{_SERVER_BOUND}[^"]*"', f'"{_SERVER_BOUND}{version}"', new_text)
    for _, args in _server_args(manifest):
        args[:] = [f"{_SERVER_BOUND}{version}" if arg.startswith(_SERVER_BOUND) else arg for arg in args]
    return new_text if json.loads(new_text) == manifest else text


def _rewrite_skill(text: str, version: str) -> str:
    """Set the front matter's version, if it has one."""
    start, front_matter, body = text.split("---\n", 2)
    front_matter = re.sub(r"""(?m)^(version:\s*)(["']?)[^"'\s#]+\2""", rf"\g<1>\g<2>{version}\g<2>", front_matter)
    return "---\n".join((start, front_matter, body))


def _write_manifest_versions(version: str) -> None:
    for pattern, rewrite in ((".*-plugin/*.json", _rewrite_plugin_manifest), ("skills/*/SKILL.md", _rewrite_skill)):
        for path in sorted(ROOT.glob(pattern)):
            text = path.read_text(encoding="utf-8")
            new_text = rewrite(text, version)
            if new_text != text:
                path.write_text(new_text, encoding="utf-8")
                print(f"Set version {version} in {path.relative_to(ROOT).as_posix()}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--write", action="store_true",
                        help="Set the plugin and skill manifest versions to the packages' version before checking.")
    args = parser.parse_args(argv)

    data = {name: _load(name) for name in PACKAGES}
    versions = {name: data[name]["project"]["version"] for name in PACKAGES}
    sdk_version = versions["synology-apm-sdk"]

    if args.write:
        _write_manifest_versions(sdk_version)

    errors: list[str] = []
    for name in ("synology-apm-cli", "synology-apm-mcp"):
        if versions[name] != sdk_version:
            errors.append(
                f"{name}/pyproject.toml version={versions[name]!r} does not match "
                f"synology-apm-sdk version={sdk_version!r}"
            )

        pin = _sdk_pin(data[name]["project"]["dependencies"])
        if pin is None:
            errors.append(f"{name}/pyproject.toml is missing a synology-apm-sdk== dependency pin")
        elif pin != sdk_version:
            errors.append(
                f"{name}/pyproject.toml pins synology-apm-sdk=={pin}, but "
                f"synology-apm-sdk version={sdk_version!r}"
            )

    for where, version in _manifest_versions():
        if version != sdk_version:
            errors.append(f"{where} version={version!r} does not match synology-apm-sdk version={sdk_version!r}")

    for where, requirement in _server_requirements():
        if not requirement.startswith(_SERVER_BOUND):
            errors.append(f"{where} runs {requirement} without a <= version bound")
        elif requirement != f"{_SERVER_BOUND}{sdk_version}":
            errors.append(f"{where} runs {requirement}, but synology-apm-sdk version={sdk_version!r}")

    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    print(f"OK: all packages at version {sdk_version!r}; dependency pins and manifests consistent.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
