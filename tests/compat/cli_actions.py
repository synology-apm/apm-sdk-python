"""What the CLI's commands that do something print: prompts, results and failures.

``ACTIONS`` holds these commands. Together with ``cli_output.COVERED`` and ``EXEMPT`` they are every
command of the CLI; `machine sandbox start` is in both, as its ``--dry-run`` only prints. The modes
that every such command has follow from its options (``_common_modes()``): each answer to its
prompt, ``--yes``, ``--quiet``, the direct mode, the tenant or domain, and wrong ways to name the
workload. The branches of a single command are listed with it.

The failures are the ones the CLI words itself. Those it passes on from the SDK are left to the
tests of its error handling, apart from a retired or unknown workload in `retire`, which looks a
second time to tell the two apart.
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import errno
import functools
import signal
from collections.abc import AsyncIterator, Callable, Iterator, Mapping
from pathlib import Path
from typing import Any
from unittest.mock import patch

import keyring.errors

from synology_apm.sdk import (
    APIError,
    APMClient,
    AuthenticationError,
    ListResult,
    M365ExportStartResult,
    M365ExportStatus,
    OTPIncorrectError,
    OTPRequiredError,
    ResourceNotFoundError,
    RestoreActivity,
    RestoreType,
    SandboxSettingsError,
    SandboxVncEndpoint,
)
from tests.compat import cli_output
from tests.compat import representatives as models
from tests.compat.cli_output import EXPORT_GROUPS, GWS_TYPES, M365_TYPES, NAMESPACE, Mode
from tests.unit.sandbox_builders import make_sandbox_activity

# A usage error is drawn in a box as wide as the terminal.
_USAGE_WIDTH = 100

_SANDBOX = make_sandbox_activity()


# ── What the client double answers ────────────────────────────────────────────


def _set_plans(collection: Any, instances: Mapping[str, Any]) -> None:
    """Look up plans by their real ID and name, so that the assigned and the new plan can differ."""
    collection.get.side_effect = {plan.plan_id: plan for plan in instances.values()}.__getitem__
    collection.get_by_name.side_effect = {plan.name: plan for plan in instances.values()}.__getitem__


def _ready(client: Any) -> None:
    """Every action succeeds at once."""
    _set_plans(client.plans, models.PROTECTION_PLANS)
    _set_plans(client.retirement_plans, models.RETIREMENT_PLANS)
    _set_plans(client.tiering_plans, models.TIERING_PLANS)

    _set_ongoing_sandboxes(client, _SANDBOX)
    sandboxes = client.machine.sandboxes
    sandboxes.get_screenshot.return_value = b"image"
    sandboxes.get_console_link.return_value = "https://apm.corp.com/console?token=example"
    sandboxes.open_vnc_bridge.side_effect = _vnc_bridge_until_interrupted

    client.download_file.side_effect = _download
    for exports in (client.m365.exchange_export, client.m365.group_export):
        exports.start.side_effect = functools.partial(_start_export, ready=True)
        exports.get_activity_by_result.return_value = models.EXPORT_ACTIVITIES["finished"]
        exports.get_download_url_by_ready_result.return_value = "https://apm.corp.com/download/mailbox.pst"
        exports.get_download_url_by_activity.return_value = "https://apm.corp.com/download/mailbox.pst"


# Workloads


def _set_workload_lookup(client: Any, *, is_retired: bool) -> None:
    """Looking up a workload by name finds only retired ones, or none at all."""
    for collection in (client.machine, client.m365, client.gws):
        find: Any = collection.workloads.get_by_name.side_effect

        def get_by_name(name: str, *args: Any, find: Any = find, **kwargs: Any) -> Any:
            if is_retired and kwargs["is_retired"]:
                return find(name, *args, **kwargs)
            raise ResourceNotFoundError(f"Workload not found: {name}", "Workload", name)

        collection.workloads.get_by_name.side_effect = get_by_name


def _already_retired(client: Any) -> None:
    _ready(client)
    _set_workload_lookup(client, is_retired=True)


def _unknown_workload(client: Any) -> None:
    _ready(client)
    _set_workload_lookup(client, is_retired=False)


# Sandboxes


def _set_ongoing_sandboxes(client: Any, *activities: RestoreActivity) -> None:
    def _list(
        *, keyword: str, restore_types: list[RestoreType], limit: int, offset: int,
    ) -> ListResult[RestoreActivity]:
        found = [a for a in activities if keyword in a.workload_name and a.restore_type in restore_types]
        return ListResult(found[offset:offset + limit], len(found))

    find: Any = client.activities.restore.list.side_effect

    def list_restores(**kwargs: Any) -> Any:
        return _list(**kwargs) if "restore_types" in kwargs else find(**kwargs)

    client.activities.restore.list.side_effect = list_restores


def _several_sandboxes(client: Any) -> None:
    _ready(client)
    _set_ongoing_sandboxes(
        client, _SANDBOX, make_sandbox_activity(activity_id=models.uuid(96), restore_destination=None),
    )


def _setting_not_allowed(client: Any) -> None:
    _ready(client)
    client.machine.sandboxes.start.side_effect = SandboxSettingsError(
        "cpu_count must be between 1 and 8.", field="cpu_count",
    )


@contextlib.asynccontextmanager
async def _vnc_bridge_until_interrupted(
    _activity: RestoreActivity, *, port: int = 0,
) -> AsyncIterator[SandboxVncEndpoint]:
    """An address nothing listens on; Ctrl+C follows once the command waits for it."""
    loop = asyncio.get_running_loop()
    handler = signal.getsignal(signal.SIGINT)

    def interrupt(attempts: int) -> None:
        if signal.getsignal(signal.SIGINT) == handler and attempts:
            loop.call_later(0.001, interrupt, attempts - 1)
        else:
            signal.raise_signal(signal.SIGINT)

    loop.call_soon(interrupt, 1000)
    yield SandboxVncEndpoint(host="127.0.0.1", port=port or 50123)


@contextlib.asynccontextmanager
async def _vnc_port_in_use(_activity: RestoreActivity, *, port: int = 0) -> AsyncIterator[SandboxVncEndpoint]:
    raise OSError(errno.EADDRINUSE, "Address already in use")
    yield


def _vnc_unavailable(client: Any) -> None:
    _ready(client)
    client.machine.sandboxes.open_vnc_bridge.side_effect = _vnc_port_in_use


# Exports


def _start_export(
    workload: Any, version: Any, *, export_name: str, ready: bool, archive_mailbox: bool = False,
) -> M365ExportStartResult:
    return M365ExportStartResult(
        execution_id=models.uuid(87), ready_to_download=ready, export_name=export_name,
        location=models.VERSION_LOCATIONS["appliance"], workload=workload, version=version,
    )


def _download(_url: str, dest_path: str, on_progress: Callable[[int, int | None], None] | None = None) -> None:
    Path(dest_path).write_bytes(b"mailbox")
    if on_progress is not None:
        on_progress(7, 7)


def _exporting(activity: Any, client: Any) -> None:
    """A started export is not ready yet, and is ``activity`` when it is looked up."""
    _ready(client)
    for exports in (client.m365.exchange_export, client.m365.group_export):
        exports.start.side_effect = functools.partial(_start_export, ready=False)
        exports.get_activity_by_result.return_value = activity


def _exporting_interrupted(activity: Any, client: Any, *, then: Any = None) -> None:
    """Like ``_exporting()``, with Ctrl+C while the command waits; a lookup after that finds or raises ``then``."""
    _exporting(activity, client)
    waiting = False

    def start(*args: Any, **kwargs: Any) -> M365ExportStartResult:
        nonlocal waiting
        waiting = True
        return _start_export(*args, ready=False, **kwargs)

    def get_activity(_result: Any) -> Any:
        nonlocal waiting
        if not waiting:
            if isinstance(then, Exception):
                raise then
            return then
        waiting = False
        signal.raise_signal(signal.SIGINT)
        return activity

    for exports in (client.m365.exchange_export, client.m365.group_export):
        exports.start.side_effect = start
        exports.get_activity_by_result.side_effect = get_activity


def _canceling_interrupted(activity: Any, client: Any) -> None:
    """Like ``_exporting_interrupted()``, with Ctrl+C again while the request to cancel is on its way."""
    _exporting_interrupted(activity, client)

    async def cancel(_activity: Any) -> None:
        signal.raise_signal(signal.SIGINT)
        await asyncio.sleep(60)

    for exports in (client.m365.exchange_export, client.m365.group_export):
        exports.cancel.side_effect = cancel


def _disk_full(client: Any) -> None:
    _ready(client)
    client.download_file.side_effect = OSError(errno.ENOSPC, "No space left on device")


# ── What a command finds on this computer ─────────────────────────────────────


@contextlib.contextmanager
def _existing_file(name: str) -> Iterator[None]:
    Path(name).write_bytes(b"previous")
    yield


@contextlib.contextmanager
def _settings(*connections: str | Exception | None, keyring_works: bool = True) -> Iterator[None]:
    """Replace the connection attempts and the OS keyring, which holds the password of ``lab``.

    Each attempt to connect takes the next of ``connections``: an exception is raised, anything
    else is the ID of the trusted device. There must be exactly as many attempts.
    """
    outcomes = list(connections)
    device_id: str | None = None

    async def connect(_client: APMClient) -> None:
        nonlocal device_id
        if not outcomes:
            raise AssertionError("The command connected more often than expected.")
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        device_id = outcome

    async def disconnect(_client: APMClient) -> None:
        pass

    passwords = {("synology-apm-cli:lab", "admin"): "example-password"}

    def check_backend() -> None:
        if not keyring_works:
            raise keyring.errors.KeyringError("backend unavailable")

    def get_password(service: str, username: str) -> str | None:
        check_backend()
        return passwords.get((service, username))

    def set_password(service: str, username: str, password: str) -> None:
        check_backend()
        passwords[service, username] = password

    def delete_password(service: str, username: str) -> None:
        check_backend()
        if passwords.pop((service, username), None) is None:
            raise keyring.errors.PasswordDeleteError("not found")

    with (
        patch.object(APMClient, "connect", connect),
        patch.object(APMClient, "disconnect", disconnect),
        patch.object(APMClient, "device_id", property(lambda _client: device_id)),
        patch("keyring.get_password", get_password),
        patch("keyring.set_password", set_password),
        patch("keyring.delete_password", delete_password),
    ):
        yield
    if outcomes:
        raise AssertionError(f"The command did not make {len(outcomes)} of the expected connections.")


# ── Commands and their modes ──────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class Action:
    """A command that does something.

    Attributes:
        args:     Arguments that make the command succeed, naming the target by its name if it can.
        direct:   Arguments that name the target by its ID instead.
        confirms: Whether the command asks before acting. False where ``--yes`` is about something
            else, such as overwriting a file.
        modes:    Modes that do not follow from the command's options.
    """

    args: tuple[str, ...]
    direct: tuple[str, ...] = ()
    confirms: bool = True
    modes: Mapping[str, Mode] = dataclasses.field(default_factory=dict)


def _mode(*args: str, scenario: Callable[[Any], None] = _ready, **fields: Any) -> Mode:
    return Mode(args, scenario=scenario, **fields)


def _usage(*args: str) -> Mode:
    return _mode(*args, width=_USAGE_WIDTH)


def _common_modes(leaf: Mapping[str, Any], action: Action) -> dict[str, Mode]:
    """The modes that follow from the options a command has."""
    options = {option for parameter in leaf["parameters"] for option in parameter["opts"]}
    args = action.args
    modes = {}
    if "--yes" in options and action.confirms:
        modes["answered yes"] = _mode(*args, answers="y\n")
        modes["answered no"] = _mode(*args, answers="n\n")
        modes["no input"] = _mode(*args, root_args=("--no-input",))
        modes["yes"] = _mode(*args, "--yes")
        if "--quiet" in options:
            modes["quiet, answered yes"] = _mode(*args, "--quiet", answers="y\n")
            modes["yes quiet"] = _mode(*args, "--yes", "--quiet")
        direct_answers = "y\n"
    else:
        modes["default"] = _mode(*args)
        if "--quiet" in options:
            modes["quiet"] = _mode(*args, "--quiet")
        direct_answers = ""
    if action.direct:
        modes["direct"] = _mode(*action.direct, answers=direct_answers)
    if tenant := options & {"--tenant-id", "--domain"}:
        modes["given tenant"] = _mode(*args, *tenant, "example", answers=direct_answers)
        modes["no tenant"] = _mode(*args, lists="none")

    modes["no arguments"] = _usage()
    if "--namespace" in options:
        id_option = "--workload-id" if "--workload-id" in options else "--id"
        modes["name and id"] = _mode("vm-web-01", id_option, "vm", *NAMESPACE)
        modes["id without namespace"] = _mode(id_option, "vm")
        modes["namespace without id"] = _usage(*NAMESPACE)
    elif action.direct:
        modes["name and id"] = _mode("vm-web-01", "--id", "vm")
    return modes


def _workload_actions(group: str, name: str, other: str) -> dict[str, Action]:
    """The actions of one kind of workload; ``other`` is the ID of a workload besides ``name``."""
    by_id = ("--id", other, *NAMESPACE)
    retirement_plan = ("--plan", "Compliance Retention")
    other_retirement_plan = ("--plan", "Keep Forever")
    protection_plan = ("--plan", "M365 Daily")
    version = ("--id", "failed without locations")
    version_action = Action(
        args=(name, *version),
        direct=("--workload-id", other, *NAMESPACE, *version),
        modes={"no version": _usage(name)},
    )
    return {
        f"{group} backup": Action(args=(name,), direct=by_id),
        f"{group} cancel": Action(args=(name,), direct=by_id),
        f"{group} retire": Action(
            args=(name, *retirement_plan),
            direct=(*by_id, "--plan", models.RETIREMENT_PLANS["keep all"].plan_id),
            modes={
                "no plan": _usage(name),
                "already retired": _mode(name, *retirement_plan, scenario=_already_retired),
                "unknown workload": _mode(name, *retirement_plan, scenario=_unknown_workload),
            },
        ),
        f"{group} change-plan": Action(
            args=(name, *protection_plan),
            direct=(*by_id, "--plan", models.PROTECTION_PLANS["machine with backup copy"].plan_id),
            modes={
                "no plan": _usage(name),
                "retired": _mode(name, "--retired", *other_retirement_plan, answers="y\n"),
                "retired yes quiet": _mode(name, "--retired", *other_retirement_plan, "--yes", "--quiet"),
            },
        ),
        f"{group} version lock": version_action,
        f"{group} version unlock": version_action,
    }


def _activity_cancel(ongoing: str, with_items: str) -> Action:
    return Action(args=("--id", ongoing), modes={
        "with processed items": _mode("--id", with_items, answers="y\n"),
        "unknown activity": _mode("--id", models.uuid(97)),
    })


def _export_actions(group: str) -> dict[str, Action]:
    name = "alice@contoso.com"
    workload = ("--workload-id", "never backed up", *NAMESPACE)
    finished, preparing = models.EXPORT_ACTIVITIES["finished"], models.EXPORT_ACTIVITIES["not started"]
    exporting = functools.partial(_exporting, finished)
    interrupted = functools.partial(_exporting_interrupted, preparing)
    not_listed = functools.partial(_exporting, None)
    interrupted_listed_later = functools.partial(_exporting_interrupted, None, then=preparing)
    interrupted_finished = functools.partial(_exporting_interrupted, None, then=finished)
    interrupted_lookup_fails = functools.partial(
        _exporting_interrupted, None, then=APIError("Cannot connect to apm.corp.com"),
    )
    interrupted_unlisted = functools.partial(_exporting_interrupted, None)
    file = ("--filename", "mailbox.pst")
    file_exists = functools.partial(_existing_file, "mailbox.pst")
    return {
        f"{group} cancel": Action(
            args=(name, "--id", finished.activity_id),
            direct=(*workload, "--id", preparing.activity_id),
            modes={
                "no activity": _usage(name),
                "unknown activity": _mode(name, "--id", models.uuid(97)),
            },
        ),
        f"{group} download": Action(
            args=(name,),
            direct=workload,
            confirms=False,
            modes={
                "retired": _mode(name, "--retired"),
                "given version and file": _mode(
                    name, "--version-id", "failed without locations", "--export-name", "export.pst", *file,
                ),
                "archive mailbox": _mode(name, "--archive-mailbox", scenario=exporting),
                "waiting": _mode(name, scenario=exporting),
                "waiting quiet": _mode(name, "--quiet", scenario=exporting),
                "no wait": _mode(name, "--no-wait", scenario=exporting),
                "no wait quiet": _mode(name, "--no-wait", "--quiet", scenario=exporting),
                "no wait, not listed yet": _mode(name, "--no-wait", scenario=not_listed),
                **{
                    f"ended as {status.value}": _mode(name, scenario=functools.partial(
                        _exporting, dataclasses.replace(finished, status=status),
                    ))
                    for status in (
                        M365ExportStatus.DOWNLOADED, M365ExportStatus.FAILED, M365ExportStatus.CANCELED,
                        M365ExportStatus.EXPIRED,
                    )
                },
                "interrupted, cancel": _mode(name, scenario=interrupted, answers="y\n"),
                "interrupted, keep": _mode(name, scenario=interrupted, answers="n\n"),
                "interrupted, cancel interrupted": _mode(
                    name, scenario=functools.partial(_canceling_interrupted, preparing), answers="y\n",
                ),
                "interrupted, finished, cancel": _mode(name, scenario=interrupted_finished, answers="y\n"),
                "interrupted, lookup fails, cancel": _mode(name, scenario=interrupted_lookup_fails, answers="y\n"),
                "interrupted, end of input": _mode(name, scenario=interrupted),
                "interrupted, no input": _mode(name, scenario=interrupted, root_args=("--no-input",)),
                "interrupted, not listed yet, cancel": _mode(name, scenario=interrupted_unlisted, answers="y\n"),
                "interrupted, listed later, cancel": _mode(name, scenario=interrupted_listed_later, answers="y\n"),
                "interrupted, not listed yet, keep": _mode(name, scenario=interrupted_unlisted, answers="n\n"),
                "existing export": _mode(name, "--id", finished.activity_id),
                "existing export quiet": _mode(name, "--id", finished.activity_id, "--quiet"),
                "unknown activity": _mode(name, "--id", models.uuid(97)),
                "file exists, answered yes": _mode(name, *file, answers="y\n", context=file_exists),
                "file exists, answered no": _mode(name, *file, answers="n\n", context=file_exists),
                "file exists, no input": _mode(name, *file, root_args=("--no-input",), context=file_exists),
                "file exists, yes": _mode(name, *file, "--yes", context=file_exists),
                "file exists, existing export": _mode(
                    name, "--id", finished.activity_id, *file, answers="n\n", context=file_exists,
                ),
                "disk full": _mode(name, scenario=_disk_full),
            },
        ),
    }


def _console_modes(*args: str) -> dict[str, Mode]:
    """How a console command fails to find the one sandbox of a workload."""
    return {
        "no sandbox": _mode("vm-web-01", *args),
        "several sandboxes": _mode(_SANDBOX.workload_name, *args, scenario=_several_sandboxes),
    }


def _sandbox_actions() -> dict[str, Action]:
    name = "vm-web-01"
    by_name, by_id = (_SANDBOX.workload_name,), ("--id", "sandbox")
    file = ("--filename", "screen.png")
    file_exists = functools.partial(_existing_file, "screen.png")
    wrong_settings = {
        "--nic and --no-network": ("--nic", "net-1:e1000:on", "--no-network"),
        "--nic without model": ("--nic", "net-1"),
        "--nic with unknown model": ("--nic", "net-1:ne2000:on"),
        "--nic with unknown state": ("--nic", "net-1:e1000:yes"),
        "--disk without state": ("--disk", "sata"),
        "--disk with unknown controller": ("--disk", "nvme:on"),
        "--disk with unknown state": ("--disk", "sata:yes"),
        "unknown video card": ("--video-card", "matrox"),
        "unknown machine type": ("--machine-type", "mac"),
        "conflict with a default": ("--cpu-compatibility-mode",),
        "conflict between given settings": ("--cpu-compatibility-mode", "--hyperv"),
    }
    return {
        "machine sandbox start": Action(
            args=(name,),
            direct=("--workload-id", "vm", *NAMESPACE, "--version-id", "failed without locations"),
            modes={
                "json, answered yes": _mode(name, "-o", "json", answers="y\n"),
                "yaml, yes quiet": _mode(name, "-o", "yaml", "--yes", "--quiet"),
                "dry run quiet": _mode(name, "--dry-run", "--quiet"),
                "given settings": _mode(name, "--vm-name", "drill-02", "--no-network", answers="y\n"),
                "setting not allowed": _mode(name, "--cpu", "99", "--yes", scenario=_setting_not_allowed),
                **{mode: _mode(name, *options) for mode, options in wrong_settings.items()},
            },
        ),
        "machine sandbox screenshot": Action(
            args=(*by_name, *file),
            direct=(*by_id, *file),
            confirms=False,
            modes={
                **_console_modes(*file),
                "no file": _usage(*by_name),
                "keys and delay": _mode(*by_name, *file, "--press", "shift", "--press", "enter", "--delay", "5"),
                "unknown key": _mode(*by_name, *file, "--press", "hyper"),
                "delay without keys": _mode(*by_name, *file, "--delay", "5"),
                "file exists, answered yes": _mode(*by_name, *file, answers="y\n", context=file_exists),
                "file exists, answered no": _mode(*by_name, *file, answers="n\n", context=file_exists),
                "file exists, no input": _mode(*by_name, *file, root_args=("--no-input",), context=file_exists),
                "file exists, yes": _mode(*by_name, *file, "--yes", context=file_exists),
                "missing directory": _mode(*by_name, "--filename", "missing/screen.png"),
            },
        ),
        "machine sandbox connect": Action(args=by_name, direct=by_id, modes=_console_modes()),
        "machine sandbox vnc": Action(args=by_name, direct=(*by_id, "--port", "5901"), modes={
            **_console_modes(),
            "port in use": _mode(*by_name, "--port", "5901", scenario=_vnc_unavailable),
            "port out of range": _mode(*by_name, "--port", "65536"),
        }),
    }


_HOST, _ACCOUNT = ("--host", "apm.corp.com"), ("--username", "admin")
_NO_INPUT = ("--no-input",)
_UNREACHABLE = APIError("Cannot connect to apm.corp.com")
_REJECTED = AuthenticationError("Invalid username or password")
_WRONG_CODE = OTPIncorrectError("Incorrect code")
_CODE_NEEDED = OTPRequiredError("Code required")


def _set(
    *args: str, answers: str = "", connections: tuple[str | Exception | None, ...] = (), keyring_works: bool = True,
    **fields: Any,
) -> Mode:
    context = functools.partial(_settings, *connections, keyring_works=keyring_works)
    return Mode(args, answers=answers, context=context, **fields)


def _config_set_modes() -> dict[str, Mode]:
    """The answers are, as far as they are asked for: host, user, password, skip SSL verification, code."""
    lab, dr = ("--profile", "lab"), ("--profile", "dr")
    new = (*_HOST, *_ACCOUNT)
    return {
        # A profile that does not exist yet
        "first time": _set(answers="apm.corp.com\nadmin\nsecret\ny\n", connections=(None,), profiles="none"),
        "first time, password not saved": _set(*new, answers="\nn\n", profiles="none"),
        "first time, named profile": _set(*new, "--profile", "new", answers="secret\nn\n", connections=(None,)),
        "first time, credentials rejected": _set(
            *new, answers="secret\nn\n", connections=(_REJECTED,), profiles="none",
        ),
        "first time, unreachable": _set(*new, answers="secret\nn\n", connections=(_UNREACHABLE,), profiles="none"),
        **{
            f"first time, save password as {storage}": _set(
                *new, "--save-password", storage, answers="secret\nsecret\nn\n", connections=(None,), profiles="none",
            )
            for storage in ("plaintext", "keyring")
        },
        "first time, save password as none": _set(
            *new, "--save-password", "none", answers="secret\nn\n", connections=(None,), profiles="none",
        ),
        "passwords differ": _set(
            *new, "--save-password", "plaintext", answers="secret\nother\nsecret\nsecret\nn\n", connections=(None,),
            profiles="none",
        ),
        "global host": _set(*_ACCOUNT, root_args=_HOST, profiles="none", width=_USAGE_WIDTH),
        "input ends at host": _set(profiles="none"),
        "input ends at password": _set(*new, profiles="none"),
        "input ends at code": _set(*new, answers="secret\nn\n", connections=(_CODE_NEEDED,), profiles="none"),
        "invalid answer about SSL": _set(*new, answers="\nmaybe\nn\n", profiles="none"),

        # Two-factor authentication
        "code": _set(*new, answers="secret\nn\n123456\n", connections=(_CODE_NEEDED, "device-002"), profiles="none"),
        "code, second attempt": _set(
            *new, answers="secret\nn\n000000\n123456\n", connections=(_CODE_NEEDED, _WRONG_CODE, "device-002"),
            profiles="none",
        ),
        "code, three wrong attempts": _set(
            *new, answers="secret\nn\n000000\n000001\n000002\n", connections=(_CODE_NEEDED, *[_WRONG_CODE] * 3),
            profiles="none",
        ),
        "code, other failure": _set(
            *new, answers="secret\nn\n123456\n", connections=(_CODE_NEEDED, AuthenticationError("Account locked")),
            profiles="none",
        ),
        "code, device no longer trusted": _set(
            answers="\nn\n123456\n", connections=(_CODE_NEEDED, "device-002"),
        ),

        # A profile that exists
        "keep everything": _set(answers="\n\n", connections=("device-001",)),
        "keep everything, unreachable": _set(answers="\n\n", connections=(_UNREACHABLE,)),
        "keep everything, keyring": _set(*lab, answers="\n\n", connections=(None,)),
        "keep everything, keyring unavailable": _set(*lab, answers="\n\n", keyring_works=False),
        "keep everything, password not saved": _set(*dr, answers="\n\n"),
        "new password, keyring": _set(*lab, answers="secret\n\n", connections=(None,)),
        "new password, keyring unavailable": _set(
            *lab, answers="secret\n\n", connections=(None,), keyring_works=False,
        ),
        "other user, keyring": _set(*lab, "--username", "operator", answers="\n"),
        "other user and password, keyring": _set(
            *lab, "--username", "operator", answers="secret\n\n", connections=(None,),
        ),
        "from keyring to plaintext": _set(
            *lab, "--save-password", "plaintext", answers="secret\nsecret\n\n", connections=(None,),
        ),
        "from keyring to plaintext, keyring unavailable": _set(
            *lab, "--save-password", "plaintext", answers="secret\nsecret\n\n", connections=(None,),
            keyring_works=False,
        ),

        # --no-input
        "no input": _set(*new, root_args=_NO_INPUT, profiles="none"),
        "no input, existing profile": _set(root_args=_NO_INPUT),
        "no input, global profile": _set(root_args=(*_NO_INPUT, *dr)),
        "no input, no host": _set(*_ACCOUNT, root_args=_NO_INPUT, profiles="none"),
        "no input, no user": _set(*_HOST, root_args=_NO_INPUT, profiles="none"),
        "no input, save password": _set(*new, "--save-password", "keyring", root_args=_NO_INPUT, profiles="none"),
    }


def _config_clear_modes() -> dict[str, Mode]:
    modes: dict[str, Mode] = {}
    for target, args in {
        "default": (), "keyring": ("--profile", "lab"), "all": ("--all",), "unknown": ("--profile", "unknown"),
    }.items():
        modes |= {
            f"{target}, answered yes": _set(*args, answers="y\n"),
            f"{target}, answered no": _set(*args, answers="n\n"),
            f"{target}, no input": _set(*args, root_args=_NO_INPUT),
            f"{target}, yes": _set(*args, "--yes"),
            f"{target}, quiet, answered yes": _set(*args, "--quiet", answers="y\n"),
            f"{target}, yes quiet": _set(*args, "--yes", "--quiet"),
        }
    forget = "--forget-device"
    return modes | {
        "global profile": _set("--yes", root_args=("--profile", "dr")),
        "keyring unavailable": _set("--profile", "lab", "--yes", keyring_works=False),
        "all, keyring unavailable": _set("--all", "--yes", "--quiet", keyring_works=False),
        "forget device": _set(forget),
        "forget device quiet": _set(forget, "--quiet"),
        "forget device, never registered": _set(forget, "--profile", "dr"),
        "forget device, unknown": _set(forget, "--profile", "unknown"),
        "forget device, unknown quiet": _set(forget, "--profile", "unknown", "--quiet"),
        "forget device, all": _set(forget, "--all"),
    }


def _change_tiering_plan() -> Action:
    name, plan = "apm-server-01", ("--plan", "Unused Tiering")
    return Action(
        args=(name, *plan),
        direct=(
            "--id", "nearly full without version or role",
            "--plan", models.TIERING_PLANS["every field"].plan_id,
        ),
        modes={
            "server without plan": _mode("--id", "updating secondary nas without storage data", *plan, answers="y\n"),
            "remove, answered yes": _mode(name, "--remove", answers="y\n"),
            "remove, answered no": _mode(name, "--remove", answers="n\n"),
            "remove yes quiet": _mode(name, "--remove", "--yes", "--quiet"),
            "plan and remove": _mode(name, *plan, "--remove"),
            "no plan or remove": _usage(name),
        },
    )


ACTIONS: dict[str, Action | Mapping[str, Mode]] = {
    "activity backup cancel": _activity_cancel(
        models.BACKUP_ACTIVITIES["ongoing"].activity_id, models.BACKUP_ACTIVITIES["finished"].activity_id,
    ),
    "activity restore cancel": _activity_cancel(
        models.RESTORE_ACTIVITIES["ongoing"].activity_id, models.RESTORE_ACTIVITIES["finished"].activity_id,
    ),
    "config clear": _config_clear_modes(),
    "config set": _config_set_modes(),
    "infra server change-plan": _change_tiering_plan(),
    **_sandbox_actions(),
    **_workload_actions("machine", "vm-web-01", "never backed up pc"),
    **{
        path: action
        for name in M365_TYPES
        for path, action in _workload_actions(f"m365 {name}", "alice@contoso.com", "never backed up").items()
    },
    **{
        path: action
        for name in GWS_TYPES
        for path, action in _workload_actions(f"gws {name}", "alice@gwsdemo.example.com", "never backed up").items()
    },
    **{path: action for group in EXPORT_GROUPS for path, action in _export_actions(group).items()},
}
"""The commands that do something; the modes of `config` commands have nothing in common to derive."""

EXEMPT: dict[str, str] = {}
"""Commands that cannot run without a server, each with the reason. A last resort."""


def covered_commands() -> list[str]:
    """Every command with recorded output."""
    return sorted(cli_output.COVERED.keys() | ACTIONS.keys())


def modes_of(path: str, leaf: Mapping[str, Any]) -> dict[str, Mode]:
    """Every mode to run a covered command in; ``leaf`` is its description by ``describe_cli()``."""
    modes = cli_output.modes_of(path, leaf) if path in cli_output.COVERED else {}
    action = ACTIONS.get(path, {})
    action_modes = {**_common_modes(leaf, action), **action.modes} if isinstance(action, Action) else action
    if repeated := modes.keys() & action_modes.keys():
        raise ValueError(f"`{path}` has two modes named {', '.join(sorted(repeated))}")
    return {**modes, **action_modes}
