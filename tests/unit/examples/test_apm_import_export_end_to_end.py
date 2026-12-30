"""End-to-end tests of examples/apm_import_export.py: its command line, files, messages and calls.

Each case runs the script's own ``main()`` against the strict client double and compares all that a
user or an APM can observe with a file under ``import_export_golden/``: exit code, stdout, stderr,
the files written, and the calls the script made. ``export.yaml`` there is an exported document, and
is what the import cases read, so the cases together are a round trip.

An intended change rewrites the files; the commit message justifies it:
``APM_WRITE_GOLDEN=1 uv run pytest tests/unit/examples/test_apm_import_export_end_to_end.py``
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import _common
import apm_import_export
import pytest
import yaml

from synology_apm.sdk import APMError, RemoteStorageType, ResolvedConnection, ScheduleFrequency
from tests.unit.examples._import_export_site import (
    WRITES,
    describe_calls,
    machine_plan,
    method,
    source_client,
    target_client,
)

_GOLDEN = Path(__file__).parent / "import_export_golden"
_SCRIPT = Path(__file__).resolve().parents[3] / "examples" / "apm_import_export.py"
_STORAGE_CREDENTIALS = "config.storage-credentials.csv"
_FS_CREDENTIALS = "config.fs-credentials.csv"

Run = Callable[..., str]


def _check(name: str, actual: str) -> None:
    path = _GOLDEN / name
    if os.environ.get("APM_WRITE_GOLDEN"):
        path.write_bytes(actual.encode())
    assert actual == path.read_bytes().decode()


@pytest.fixture
def run(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path) -> Run:
    """Run the script in an empty directory and return the transcript of the run."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(_common, "resolve_connection", lambda **settings: ResolvedConnection(
        host="apm.corp.com", username="admin", password="placeholder", verify_ssl=True,
    ))

    def run_script(apm: Any, *arguments: str) -> str:
        monkeypatch.setattr(_common, "APMClient", lambda *args, **kwargs: apm)
        monkeypatch.setattr(sys, "argv", ["apm_import_export.py", *arguments])
        capsys.readouterr()
        with pytest.raises(SystemExit) as exit_info:
            apm_import_export.main()
        out, err = capsys.readouterr()
        reads, writes = describe_calls(apm)
        return _transcript({
            f"$ apm_import_export.py {' '.join(arguments)}": f"exit code {exit_info.value.code}\n",
            "stdout": out,
            "stderr": _settle(err),
            "reads": "".join(f"{line}\n" for line in reads),
            "writes": "".join(f"{line}\n" for line in writes),
        })

    return run_script


def _transcript(sections: dict[str, str]) -> str:
    return "".join(f"=== {title}\n{text}" for title, text in sections.items())


def _settle(stderr: str) -> str:
    """Replace the time in the name of a backup file, and sort the lines that report a finished fetch.

    The fetches run concurrently, and each reports as it finishes.
    """
    stderr = re.sub(r"\d{8}T\d{6}Z", "<time>", stderr)
    return re.sub(
        r"(?:^  [^\n]+: \d+ found\.\n)+", lambda m: "".join(sorted(m[0].splitlines(True))), stderr, flags=re.MULTILINE,
    )


def _shown(path: str | Path) -> str:
    """A file's text with its CR characters visible."""
    return Path(path).read_bytes().decode().replace("\r", "\\r")


def _use(document: str) -> None:
    """Put a golden document in the working directory as config.yaml."""
    Path("config.yaml").write_bytes((_GOLDEN / document).read_bytes())


def _write_private(path: str, text: str) -> None:
    Path(path).write_text(text, encoding="utf-8")
    Path(path).chmod(0o600)


def _write_credentials() -> None:
    """The credential files of the exported document, filled in."""
    _write_private(_FS_CREDENTIALS, "endpoint,login_user,password\n10.0.0.10,admin,fs-password\n")
    _write_private(_STORAGE_CREDENTIALS, (
        "storage_type,endpoint,vault_name,access_key,secret_key,relink_encryption_key,tenant_id,client_id,secret\n"
        "active_protect_vault,apv.example.com:8444,my-vault,AK1,SK1,,,,\n"
        "amazon_s3,,my-bucket,AK2,SK2,,,,\n"
        "amazon_s3_china,,my-bucket,AK3,SK3,,,,\n"
        "azure_blob,,my-container,,,,123e4567-e89b-12d3-a456-426614174060,"
        "123e4567-e89b-12d3-a456-426614174062,azure-secret-01\n"
        "azure_blob_china,,my-container,,,,123e4567-e89b-12d3-a456-426614174060,"
        "123e4567-e89b-12d3-a456-426614174062,azure-secret-01\n"
        "c2_object_storage,,my-bucket,AK4,SK4,,,,\n"
        "s3_compatible,https://s3.example.com:443,my-bucket,AK5,SK5,OLDKEY,,,\n"
        "wasabi,,my-bucket,AK6,SK6,,,,\n"
    ))


def test_export(run: Run) -> None:
    transcript = run(source_client(), "export", "config.yaml")

    _check("export.yaml", Path("config.yaml").read_bytes().decode())
    _check("export.txt", transcript + _transcript({
        name: _shown(name) for name in (_FS_CREDENTIALS, _STORAGE_CREDENTIALS)
    }))
    assert {Path(name).stat().st_mode & 0o777 for name in (_FS_CREDENTIALS, _STORAGE_CREDENTIALS)} == {0o600}


def test_export_of_an_empty_site(run: Run) -> None:
    apm = target_client()
    apm.backup_servers.list.return_value = ([], 0)
    apm.saas.list.return_value = ([], 0)

    transcript = run(apm, "export", "config.yaml", "--no-credentials-template")

    assert not Path(_FS_CREDENTIALS).exists()
    _check("export_empty.txt", transcript + _transcript({"config.yaml": _shown("config.yaml")}))


def test_export_with_failing_lookups(run: Run) -> None:
    """What cannot be read is reported and left out of the file."""
    apm = source_client()
    for path in ("machine.plans.get", "m365.auto_backup_rules.list", "gws.auto_backup_rules.list"):
        method(apm, path).side_effect = APMError("busy")
    Path("config.yaml").touch()

    _check("export_failing.txt", run(apm, "export", "config.yaml", "--yes", "--concurrency", "1"))


@pytest.mark.parametrize("on_conflict", ["skip", "overwrite"])
@pytest.mark.parametrize("target", ["new", "same"])
def test_import(run: Run, target: str, on_conflict: str) -> None:
    """The exported file into an APM with only what it refers to, and into one that has it all."""
    _use("export.yaml")
    _write_credentials()

    transcript = run(
        target_client(populated=target == "same"), "import", "config.yaml", "--yes", "--on-conflict", on_conflict,
    )

    backups = sorted(Path().glob("*.bak"))
    _check(f"import_{target}_{on_conflict}.txt", transcript + _transcript({
        _STORAGE_CREDENTIALS: _shown(_STORAGE_CREDENTIALS),
        "backups": "".join(_shown(path) for path in backups),
    }))


@pytest.mark.parametrize("import_type", [
    "all", "remote-storage", "protection-plan", "retirement-plan", "tiering-plan", "file-server",
    "m365-auto-backup-rule", "gws-auto-backup-rule",
])
def test_import_dry_run_of_one_type(run: Run, import_type: str) -> None:
    _use("export.yaml")
    _write_credentials()
    apm = target_client(populated=True)

    transcript = run(apm, "import", "config.yaml", "--dry-run", "--type", import_type)

    assert transcript.endswith("=== writes\n")
    _check(f"dry_run_{import_type}.txt", transcript)


@pytest.mark.parametrize("on_conflict", ["skip", "overwrite"])
def test_import_with_problems(run: Run, on_conflict: str) -> None:
    """Every kind of entry that cannot be imported is reported, and the others are imported."""
    _use("problems.yaml")
    _write_private(_FS_CREDENTIALS, (
        "endpoint,login_user,password\n10.0.0.12,admin,fs-password\n10.0.0.13,admin,\n10.0.0.14,admin,fs-password\n"
    ))
    _write_private(_STORAGE_CREDENTIALS, (
        "storage_type,endpoint,vault_name,access_key,secret_key\n"
        "s3_compatible,https://s3.example.com:443,my-bucket,AK,SK\n"
        "floppy,,my-floppy,AK,SK\n"
        "unknown,,my-unknown,AK,SK\n"
    ))

    transcript = run(target_client(populated=True), "import", "config.yaml", "-y", "--on-conflict", on_conflict)

    _check(f"problems_{on_conflict}.txt", transcript)


@pytest.mark.parametrize("target", ["new", "same"])
def test_import_refused_by_the_target(run: Run, target: str) -> None:
    """Each refusal is reported against its own entry, and the exit code says that some failed."""
    _use("export.yaml")
    _write_credentials()
    apm = target_client(populated=target == "same")
    for path in WRITES:
        method(apm, path).side_effect = APMError("refused")

    _check(f"refused_{target}.txt", run(apm, "import", "config.yaml", "--yes", "--on-conflict", "overwrite"))


def test_import_when_auto_backup_rules_cannot_be_read(run: Run) -> None:
    _use("export.yaml")
    apm = target_client(populated=True)
    apm.m365.auto_backup_rules.list.side_effect = APMError("tenant offline")
    apm.gws.auto_backup_rules.list.side_effect = APMError("domain offline")

    _check("rules_unreadable.txt", run(apm, "import", "config.yaml", "--yes", "--on-conflict", "overwrite"))


def test_import_into_an_apm_without_the_referenced_resources(run: Run) -> None:
    """Without storage credentials a missing storage is only a warning when storages are not imported."""
    _use("export.yaml")

    def without_storages() -> Any:
        apm = target_client()
        apm.remote_storages.list.return_value = ([], 0)
        return apm

    aborted = run(without_storages(), "import", "config.yaml", "--yes")
    continued = run(without_storages(), "import", "config.yaml", "--yes", "--type", "protection-plan")
    without_servers = target_client()
    without_servers.backup_servers.list.return_value = ([], 0)
    no_servers = run(without_servers, "import", "config.yaml", "--yes")

    _check("unresolved.txt", aborted + continued + no_servers)


@pytest.mark.parametrize("frequency", [ScheduleFrequency.MANUAL, ScheduleFrequency.HOURLY])
def test_plan_whose_backup_copy_schedule_cannot_be_imported(run: Run, frequency: ScheduleFrequency) -> None:
    """The export records the schedule; the import reports the plan before it changes anything."""
    source = source_client()
    plans, _ = source.machine.plans.list.return_value
    plans[0] = machine_plan(plans[0].plan_id, copy_frequency=frequency)
    name = plans[0].name

    assert "exit code 0\n" in run(source, "export", "config.yaml")
    exported = yaml.safe_load(Path("config.yaml").read_text())["protection_plans"][0]
    assert (exported["name_or_id"], exported["backup_copy"]["schedule"]["frequency"]) == (name, frequency.value)

    # The storage that the plan is copied to does not exist yet, either.
    _write_credentials()
    error = (
        f"  [protection-plan] {name!r}: Backup Copy schedule {frequency.value!r} cannot be imported; "
        "set it to after_backup, daily or weekly\n"
    )

    def without_storages() -> Any:
        apm = target_client()
        storages, _ = apm.remote_storages.list.return_value
        others = [storage for storage in storages if storage.storage_type is RemoteStorageType.UNKNOWN]
        apm.remote_storages.list.return_value = (others, len(others))
        return apm

    dry_run = run(without_storages(), "import", "config.yaml", "--dry-run")
    assert error in dry_run
    assert re.search(rf"^{name} +machine +error *$", dry_run, re.MULTILINE)

    target = without_storages()
    transcript = run(target, "import", "config.yaml", "--yes")
    assert "exit code 1\n" in transcript
    assert error in transcript
    assert [call.args[0].name for call in target.machine.plans.create.await_args_list] == [
        plan.name for plan in plans[1:]
    ]
    assert target.m365.plans.create.await_count
    assert target.remote_storages.add.await_count


def _run_process(directory: Path, arguments: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Run the documented command line itself, away from the user's configuration."""
    environment = {name: value for name, value in os.environ.items() if not name.startswith("APM_")}
    return subprocess.run(
        [sys.executable, str(_SCRIPT), *arguments],
        cwd=directory, env={**environment, "HOME": str(directory), "COLUMNS": "100", "NO_COLOR": "1"},
        capture_output=True, text=True, check=False,
    )


@pytest.mark.parametrize("command", [(), ("export",), ("import",)], ids=["top", "export", "import"])
def test_help(tmp_path: Path, command: tuple[str, ...]) -> None:
    process = _run_process(tmp_path, [*command, "--help"])

    assert (process.returncode, process.stderr) == (0, "")
    # Python 3.13 names the value once for an option with two spellings, which moves line breaks too.
    text = re.sub(r"(--[a-z-]+) FILE, (-\w) FILE", r"\1, \2 FILE", process.stdout)
    _check(f"help_{'_'.join(command) or 'top'}.txt", text if not command else " ".join(text.split()) + "\n")


def test_script_exit_code_and_message(tmp_path: Path) -> None:
    process = _run_process(tmp_path, ["import", "missing.yaml"])

    assert (process.returncode, process.stdout) == (1, "")
    assert process.stderr.startswith("Error loading missing.yaml: ")
