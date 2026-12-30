"""Tests for scripts/check_version_consistency.py."""
from __future__ import annotations

from pathlib import Path

import check_version_consistency
import pytest

_SDK = """
[project]
name = "synology-apm-sdk"
version = "1.2.3"
dependencies = []
"""


def _cli_toml(version: str, pin: str) -> str:
    return f"""
[project]
name = "synology-apm-cli"
version = "{version}"
dependencies = ["synology-apm-sdk=={pin}", "typer>=0.12,<0.26"]
"""


def _mcp_toml(version: str, pin: str) -> str:
    return f"""
[project]
name = "synology-apm-mcp"
version = "{version}"
dependencies = ["synology-apm-sdk=={pin}", "fastmcp>=2.0"]
"""


def _write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, sdk: str, cli: str, mcp: str) -> None:
    """Make tmp_path the repository: these three packages, and no manifest unless a test adds one."""
    paths = {}
    for name, text in (("synology-apm-sdk", sdk), ("synology-apm-cli", cli), ("synology-apm-mcp", mcp)):
        path = tmp_path / name / "pyproject.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        paths[name] = path
    monkeypatch.setattr(check_version_consistency, "PYPROJECT_PATHS", paths)
    monkeypatch.setattr(check_version_consistency, "ROOT", tmp_path)


def _write_consistent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write(tmp_path, monkeypatch, sdk=_SDK, cli=_cli_toml("1.2.3", "1.2.3"), mcp=_mcp_toml("1.2.3", "1.2.3"))


def _write_file(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


class TestSdkPin:
    def test_extracts_pinned_version(self) -> None:
        assert check_version_consistency._sdk_pin(["synology-apm-sdk==1.2.3", "typer>=0.12"]) == "1.2.3"

    def test_returns_none_when_absent(self) -> None:
        assert check_version_consistency._sdk_pin(["typer>=0.12"]) is None


class TestMain:
    def test_matching_versions_and_pins_pass(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                              capsys: pytest.CaptureFixture[str]) -> None:
        _write(
            tmp_path, monkeypatch,
            sdk=_SDK,
            cli=_cli_toml("1.2.3", "1.2.3"),
            mcp=_mcp_toml("1.2.3", "1.2.3"),
        )

        assert check_version_consistency.main([]) == 0
        assert "OK: all packages at version '1.2.3'" in capsys.readouterr().out

    def test_mismatched_own_version_fails(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                           capsys: pytest.CaptureFixture[str]) -> None:
        _write(
            tmp_path, monkeypatch,
            sdk=_SDK,
            cli=_cli_toml("1.2.2", "1.2.3"),
            mcp=_mcp_toml("1.2.3", "1.2.3"),
        )

        assert check_version_consistency.main([]) == 1
        err = capsys.readouterr().err
        assert "synology-apm-cli/pyproject.toml version='1.2.2' does not match synology-apm-sdk version='1.2.3'" in err

    def test_stale_dependency_pin_fails(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                        capsys: pytest.CaptureFixture[str]) -> None:
        _write(
            tmp_path, monkeypatch,
            sdk=_SDK,
            cli=_cli_toml("1.2.3", "1.2.3"),
            mcp=_mcp_toml("1.2.3", "1.2.2"),
        )

        assert check_version_consistency.main([]) == 1
        err = capsys.readouterr().err
        assert "synology-apm-mcp/pyproject.toml pins synology-apm-sdk==1.2.2, but synology-apm-sdk version='1.2.3'" in err

    def test_missing_dependency_pin_fails(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                          capsys: pytest.CaptureFixture[str]) -> None:
        mcp = """
[project]
name = "synology-apm-mcp"
version = "1.2.3"
dependencies = ["fastmcp>=2.0"]
"""
        _write(tmp_path, monkeypatch, sdk=_SDK, cli=_cli_toml("1.2.3", "1.2.3"), mcp=mcp)

        assert check_version_consistency.main([]) == 1
        err = capsys.readouterr().err
        assert "synology-apm-mcp/pyproject.toml is missing a synology-apm-sdk== dependency pin" in err

    @pytest.mark.parametrize("name", [".codex-plugin/plugin.json", ".claude-plugin/plugin.json"])
    def test_stale_plugin_manifest_fails(self, name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                         capsys: pytest.CaptureFixture[str]) -> None:
        _write_consistent(tmp_path, monkeypatch)
        _write_file(tmp_path / name, '{"name": "synology-apm-mcp", "version": "0.1.0"}')

        assert check_version_consistency.main([]) == 1
        assert f"{name} version='0.1.0' does not match synology-apm-sdk version='1.2.3'" in capsys.readouterr().err

    @pytest.mark.parametrize(("requirement", "problem"), [
        ("synology-apm-mcp<=0.1.0", "runs synology-apm-mcp<=0.1.0, but synology-apm-sdk version='1.2.3'"),
        ("synology-apm-mcp==1.2.3", "runs synology-apm-mcp==1.2.3 without a <= version bound"),
        ("synology-apm-mcp", "runs synology-apm-mcp without a <= version bound"),
    ])
    def test_plugin_that_runs_another_server_version_fails(self, requirement: str, problem: str, tmp_path: Path,
                                                           monkeypatch: pytest.MonkeyPatch,
                                                           capsys: pytest.CaptureFixture[str]) -> None:
        _write_consistent(tmp_path, monkeypatch)
        _write_file(tmp_path / ".codex-plugin/plugin.json",
                    f'{{"name": "a", "mcpServers": {{"apm": {{"command": "uvx", "args": ["{requirement}"]}}}}}}')

        assert check_version_consistency.main([]) == 1
        assert f".codex-plugin/plugin.json server 'apm' {problem}" in capsys.readouterr().err

    def test_stale_version_of_a_marketplace_plugin_fails(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                         capsys: pytest.CaptureFixture[str]) -> None:
        _write_consistent(tmp_path, monkeypatch)
        _write_file(tmp_path / ".claude-plugin/marketplace.json",
                    '{"plugins": [{"name": "a", "version": "1.2.3"}, {"name": "b", "version": "1.2.2"}]}')

        assert check_version_consistency.main([]) == 1
        err = capsys.readouterr().err
        assert ".claude-plugin/marketplace.json plugin 'b' version='1.2.2' does not match" in err
        assert "plugin 'a'" not in err

    def test_stale_skill_version_fails(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                       capsys: pytest.CaptureFixture[str]) -> None:
        _write_consistent(tmp_path, monkeypatch)
        _write_file(tmp_path / "skills/drill/SKILL.md", '---\nname: drill\nversion: "1.2.2"\n---\n\n# Drill\n')

        assert check_version_consistency.main([]) == 1
        assert "skills/drill/SKILL.md version='1.2.2' does not match" in capsys.readouterr().err

    def test_manifests_with_the_version_or_without_one_pass(self, tmp_path: Path,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
        _write_consistent(tmp_path, monkeypatch)
        _write_file(tmp_path / ".codex-plugin/plugin.json", '{"name": "synology-apm-mcp", "version": "1.2.3"}')
        _write_file(tmp_path / ".claude-plugin/plugin.json", '{"name": "synology-apm-mcp"}')
        _write_file(tmp_path / ".claude-plugin/marketplace.json", '{"plugins": [{"name": "a"}]}')
        _write_file(tmp_path / "skills/drill/SKILL.md", "---\nname: drill\n---\n\nversion: 9.9.9 of the drill\n")

        assert check_version_consistency.main([]) == 0

    def test_real_repo_versions_pass_cleanly(self, capsys: pytest.CaptureFixture[str]) -> None:
        """Regression guard: the actual repo's pyproject.toml files and manifests must stay
        version-consistent (same contract as `make check-version-consistency`, run
        here so a pytest run also catches drift)."""
        assert check_version_consistency.main([]) == 0
        assert capsys.readouterr().out.startswith("OK:")


class TestWrite:
    def test_rewrites_only_the_versions_that_manifests_carry(self, tmp_path: Path,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
        """The rest of each file, formatting included, stays as it is."""
        _write_consistent(tmp_path, monkeypatch)
        files = {
            ".codex-plugin/plugin.json":
                '{\n  "name": "a",\n  "version": "@",\n  "keywords": ["x", "y"],\n  "description": "\u2014",\n'
                '  "mcpServers": {"apm": {"args": ["synology-apm-mcp<=@"]}, "other": {"args": ["tool==0.1.0"]}}\n}\n',
            ".claude-plugin/marketplace.json":
                '{\n  "plugins": [{"name": "a", "version": "@"}, {"name": "b"}]\n}\n',
            "skills/quoted/SKILL.md": '---\nname: quoted\nversion: "@"\n---\n\nversion: 0.1.0 of the drill\n',
            "skills/bare/SKILL.md": "---\nname: bare\nversion: @  # lockstep\n---\n",
            "skills/none/SKILL.md": "---\nname: none\n---\n\nversion: 0.1.0\n",
        }
        for name, text in files.items():
            _write_file(tmp_path / name, text.replace("@", "0.1.0"))

        assert check_version_consistency.main(["--write"]) == 0

        for name, text in files.items():
            assert (tmp_path / name).read_text() == text.replace("@", "1.2.3"), name

    def test_without_write_leaves_a_stale_manifest(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _write_consistent(tmp_path, monkeypatch)
        text = '{"name": "a", "version": "0.1.0"}'
        _write_file(tmp_path / ".codex-plugin/plugin.json", text)

        assert check_version_consistency.main([]) == 1
        assert (tmp_path / ".codex-plugin/plugin.json").read_text() == text

    def test_refuses_a_rewrite_that_would_change_another_field(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                               capsys: pytest.CaptureFixture[str]) -> None:
        _write_consistent(tmp_path, monkeypatch)
        text = '{"name": "a", "version": "0.1.0", "engine": {"version": "0.1.0"}}'
        _write_file(tmp_path / ".codex-plugin/plugin.json", text)

        assert check_version_consistency.main(["--write"]) == 1
        assert ".codex-plugin/plugin.json version='0.1.0' does not match" in capsys.readouterr().err
        assert (tmp_path / ".codex-plugin/plugin.json").read_text() == text

    def test_still_reports_a_stale_package(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                           capsys: pytest.CaptureFixture[str]) -> None:
        _write(tmp_path, monkeypatch, sdk=_SDK, cli=_cli_toml("1.2.3", "1.2.2"), mcp=_mcp_toml("1.2.3", "1.2.3"))

        assert check_version_consistency.main(["--write"]) == 1
        assert "pins synology-apm-sdk==1.2.2" in capsys.readouterr().err
