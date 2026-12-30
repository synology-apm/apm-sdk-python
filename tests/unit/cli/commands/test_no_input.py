"""``--no-input`` without ``--yes``: a command that asks for a confirmation refuses, and changes nothing."""
from __future__ import annotations

from operator import attrgetter
from pathlib import Path

import pytest

from synology_apm.cli.main import app
from synology_apm.sdk import AppConfig, ProfileConfig, load_config, save_config
from tests.compat import cli_actions, cli_output
from tests.compat import representatives as models
from tests.unit.cli.conftest import invoke_cli, runner

_REFUSAL = "✗ Confirmation is required: pass --yes when using --no-input."
_NAME = "alice@contoso.com"
_PLAN = ("--plan", "M365 Daily")
_RETIREMENT_PLAN = ("--plan", "Compliance Retention")
_EXPORT = ("--id", models.EXPORT_ACTIVITIES["finished"].activity_id)


@pytest.mark.parametrize(("args", "change"), [
    (("machine", "cancel", "vm-web-01"), "machine.workloads.cancel_backup"),
    (("machine", "retire", "vm-web-01", *_RETIREMENT_PLAN), "machine.workloads.retire"),
    (("machine", "change-plan", "vm-web-01", *_PLAN), "machine.workloads.change_plan"),
    (("machine", "sandbox", "start", "vm-web-01"), "machine.sandboxes.start"),
    (("m365", "exchange", "retire", _NAME, *_RETIREMENT_PLAN), "m365.workloads.retire"),
    (("m365", "exchange", "export", "cancel", _NAME, *_EXPORT), "m365.exchange_export.cancel"),
    (("gws", "mail", "cancel", "alice@gwsdemo.example.com"), "gws.workloads.cancel_backup"),
    (("infra", "server", "change-plan", "apm-server-01", "--remove"), "backup_servers.change_tiering_plan"),
    (
        ("activity", "backup", "cancel", "--id", models.BACKUP_ACTIVITIES["ongoing"].activity_id),
        "activities.backup.cancel",
    ),
    (
        ("activity", "restore", "cancel", "--id", models.RESTORE_ACTIVITIES["ongoing"].activity_id),
        "activities.restore.cancel",
    ),
], ids=lambda value: value if isinstance(value, str) else None)
def test_action_is_refused_without_yes(args: tuple[str, ...], change: str) -> None:
    client = cli_output._make_client("items", "every field", cli_actions._ready)

    # A question would be answered with yes, so that asking it shows.
    result = invoke_cli(client, ["--no-input", *args], input="y\n")

    assert result.exit_code == 1, result.output
    assert result.stderr.splitlines()[-1] == _REFUSAL
    assert "[y/N]" not in result.output
    attrgetter(change)(client).assert_not_awaited()

    assert invoke_cli(client, ["--no-input", *args, "--yes"]).exit_code == 0
    attrgetter(change)(client).assert_awaited_once()


@pytest.mark.parametrize("args", [["--all"], ["--profile", "lab"]], ids=["all", "profile"])
def test_config_clear_is_refused_without_yes(args: list[str]) -> None:
    profiles = {"lab": ProfileConfig(host="apm.corp.com", username="admin")}
    with cli_output.fixed_environment():
        save_config(AppConfig(dict(profiles)))

        result = runner.invoke(app, ["--no-input", "config", "clear", *args], input="y\n")

        assert result.exit_code == 1, result.output
        assert result.stdout == ""
        assert result.stderr.splitlines() == [_REFUSAL]
        assert load_config().profiles == profiles


@pytest.mark.parametrize(("args", "change"), [
    (
        ("m365", "exchange", "export", "download", _NAME, "--filename", "old"),
        "m365.exchange_export.start",
    ),
    (("m365", "exchange", "export", "download", _NAME, *_EXPORT, "--filename", "old"), "download_file"),
    (("machine", "sandbox", "screenshot", "vm-web-01", "--filename", "old"), "machine.sandboxes.get_screenshot"),
], ids=["new export", "existing export", "screenshot"])
def test_existing_file_is_kept_without_yes(
    args: tuple[str, ...], change: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    Path("old").write_bytes(b"previous")
    client = cli_output._make_client("items", "every field", cli_actions._ready)

    result = invoke_cli(client, ["--no-input", *args], input="y\n")

    assert result.exit_code == 1, result.output
    assert result.stderr.splitlines()[-2:] == [
        "✗ File already exists: old", "  Pass --yes to overwrite it when using --no-input.",
    ]
    assert "Overwrite?" not in result.output
    assert Path("old").read_bytes() == b"previous"
    attrgetter(change)(client).assert_not_awaited()
