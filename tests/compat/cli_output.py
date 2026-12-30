"""What the CLI prints for the representative models, command by command.

``COVERED`` holds the commands that print data; ``cli_actions.py`` adds the ones that do something
instead. A command is run once per mode against a client double, and everything it prints is
recorded. The modes of a command in ``COVERED`` follow from its own options (``_common_modes()``),
so an added output format or ``--verbose`` flag is run without a change here.

The double's lists return the representative instances of the listed class. A detail command given
a NAME shows the first instance of its class; ``--id`` takes the name of any other one.
"""
from __future__ import annotations

import contextlib
import dataclasses
import functools
import json
import os
import shlex
import sys
import tempfile
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager
from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import patch

import synology_apm.sdk.config
from synology_apm.sdk import (
    APMActivityLogType,
    AppConfig,
    BackupActivityStatus,
    BackupScope,
    BackupServerRole,
    CopyReason,
    FileServerType,
    GFSRetention,
    GWSWorkloadType,
    HypervisorType,
    ListResult,
    LogLevel,
    M365ExportStatus,
    M365WorkloadType,
    MachineWorkloadType,
    PasswordStorage,
    PlanBackupCopyStatus,
    ProfileConfig,
    ProtectionPlanPolicy,
    ProtectionRetentionPolicy,
    RemoteStorageStatus,
    RemoteStorageType,
    RestoreActivityStatus,
    RestoreType,
    RetentionType,
    RetirementRetentionPolicy,
    ServerStatus,
    TieringStatus,
    VerifyStatus,
    VersionCopyStatus,
    VersionStatus,
    WorkloadCategory,
    WorkloadStatus,
    save_config,
)
from tests.compat import representatives as models
from tests.unit.cli.conftest import invoke_cli
from tests.unit.client_double import make_mock_client
from tests.unit.factories import make_gws_domain_info, make_m365_tenant_info

OUTPUT_DIR = Path(__file__).with_name("cli_output")

# Wide enough for every table at its natural width, so that no cell wraps.
_WIDTH = 400
# UTC+05:30 in POSIX notation: needs no timezone database, and is neither UTC nor a whole hour away.
_TIMEZONE = "XST-05:30"

M365_TYPES = {
    "exchange": M365WorkloadType.EXCHANGE,
    "onedrive": M365WorkloadType.ONEDRIVE,
    "chat": M365WorkloadType.CHAT,
    "group": M365WorkloadType.GROUP,
    "sharepoint": M365WorkloadType.SHAREPOINT,
    "teams": M365WorkloadType.TEAMS,
}
GWS_TYPES = {
    "mail": GWSWorkloadType.MAIL,
    "calendar": GWSWorkloadType.CALENDAR,
    "contact": GWSWorkloadType.CONTACT,
    "drive": GWSWorkloadType.DRIVE,
    "shared-drive": GWSWorkloadType.SHARED_DRIVE,
}
EXPORT_GROUPS = ("m365 exchange export", "m365 group export")


# ── One instance per enum member ──────────────────────────────────────────────
# Lists for the mode "every label": each member that has a display label appears in one of them.


def _each(base: Any, field: str, values: Iterable[Any]) -> list[Any]:
    return [dataclasses.replace(base, **{field: value}) for value in values]


def _workload_labels(base: Any) -> list[Any]:
    return _each(dataclasses.replace(base, items_backed_up=None), "status", WorkloadStatus)


def _machine_workload_labels() -> list[Any]:
    vm, file_server = models.MACHINE_WORKLOADS["vm"], models.MACHINE_WORKLOADS["file server"]
    configs = _each(models.FILE_SERVER_CONFIG, "server_type", FileServerType)
    return [
        *_workload_labels(dataclasses.replace(vm, backup_progress=None)),
        *_each(vm, "workload_type", MachineWorkloadType),
        *_each(vm, "verify_status", VerifyStatus),
        *_each(file_server, "fs_config", configs),
    ]


def _version_labels() -> list[Any]:
    base = models.VERSIONS["failed without locations"]
    return [
        *_each(base, "status", VersionStatus),
        *_each(base, "verify_status", VerifyStatus),
        *_each(base, "copy_status", VersionCopyStatus),
    ]


def _protection_plan_labels() -> list[Any]:
    base = models.PROTECTION_PLANS["saas without backup copy"]
    daily = models.SCHEDULES["daily"]
    return [
        *_each(base, "category", WorkloadCategory),
        *_each(base, "policy", [ProtectionPlanPolicy(r, daily) for r in models.RETENTIONS.values()]),
        *_each(base, "policy", [
            ProtectionPlanPolicy(models.RETENTIONS["all"], schedule) for schedule in models.SCHEDULES.values()
        ]),
        *_each(base, "backup_copy_status", [PlanBackupCopyStatus(s, None) for s in VersionCopyStatus]),
        *_each(base, "backup_copy_status", models.COPY_STATUSES.values()),
    ]


def _backup_server_labels() -> list[Any]:
    base = models.BACKUP_SERVERS["nearly full without version or role"]
    return [
        *_each(base, "status", ServerStatus),
        *_each(base, "role", BackupServerRole),
        *_each(base, "tiering_status", [TieringStatus(s, None) for s in VersionCopyStatus]),
        *_each(base, "storage_used_bytes", [0, 8_500_000_000, 9_500_000_000]),
        dataclasses.replace(base, storage_total_bytes=3 * 1024**5, storage_used_bytes=2 * 1024**4),
    ]


def _retirement_plan_labels() -> list[Any]:
    return _each(models.RETIREMENT_PLANS["every field"], "retention", [
        RetirementRetentionPolicy(days=days, keep_latest_version=keep_latest)
        for days in (None, 1, 90) for keep_latest in (False, True)
    ])


def _backup_activity_labels() -> list[Any]:
    base = models.BACKUP_ACTIVITIES["ongoing"]
    return [
        *_each(base, "status", BackupActivityStatus),
        *_each(base, "verify_status", VerifyStatus),
        dataclasses.replace(base, processed_success_count=5),
        dataclasses.replace(base, finished_at=models.at(3, 1, 5), duration_seconds=65),
    ]


def _restore_activity_labels() -> list[Any]:
    base = models.RESTORE_ACTIVITIES["ongoing"]
    return [
        *_each(base, "status", RestoreActivityStatus),
        *_each(base, "restore_type", RestoreType),
        dataclasses.replace(base, processed_success_count=5),
        dataclasses.replace(base, finished_at=models.at(3, 1, 5), duration_seconds=65),
    ]


# ── Client double ─────────────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class _Listing:
    """What one list returns, by the kind of items a mode asks for."""

    items: Sequence[Any]
    labels: Sequence[Any] = ()
    reports_total: bool = True

    def page(self, kind: str, *, limit: int, offset: int) -> ListResult[Any]:
        items = {"items": self.items, "labels": self.labels, "none": ()}[kind]
        return ListResult(list(items[offset:offset + limit]), len(items) if self.reports_total else None)


def _values(instances: Mapping[str, Any]) -> list[Any]:
    return list(instances.values())


_SHORTEST_RULES = ProtectionRetentionPolicy(
    RetentionType.KEEP_ADVANCED, days=1, versions=1,
    gfs=GFSRetention(daily_versions=1, weekly_versions=1, monthly_versions=1, yearly_versions=0),
)


# The versions a detail command can show.
_VERSIONS = {
    **models.VERSIONS,
    "copied": dataclasses.replace(
        models.VERSIONS["locked with failed copy"], copy_status=VersionCopyStatus.COMPLETED, copy_reason=None,
    ),
}


def _detail_labels() -> dict[str, dict[str, Any]]:
    """Further instances for detail commands, for labels that no list shows; by class name."""
    protection_plan = models.PROTECTION_PLANS["machine with backup copy"]
    tiering_plan = models.TIERING_PLANS["every field"]
    backup_activity = models.BACKUP_ACTIVITIES["ongoing"]
    copying = VersionCopyStatus.IN_PROGRESS
    server = models.BACKUP_SERVERS["primary with tiering plan"]
    return {
        "BackupServer": {
            "copying without details": dataclasses.replace(server, tiering_status=TieringStatus(copying, None)),
            "copying": dataclasses.replace(server, tiering_status=models.TIERING_STATUSES["in progress"]),
        },
        "ProtectionPlan": {
            "copying with shortest rules": dataclasses.replace(
                protection_plan,
                policy=ProtectionPlanPolicy(_SHORTEST_RULES, models.SCHEDULES["manual"]),
                backup_copy_status=PlanBackupCopyStatus(copying, None),
            ),
            "copying with versions only": dataclasses.replace(
                protection_plan,
                policy=ProtectionPlanPolicy(
                    ProtectionRetentionPolicy(RetentionType.KEEP_ADVANCED, versions=5), models.SCHEDULES["daily"],
                ),
                backup_copy_status=models.COPY_STATUSES["waiting"],
            ),
        },
        "TieringPlan": {
            f"reason {reason.value}": dataclasses.replace(
                tiering_plan, tiering_status=TieringStatus(VersionCopyStatus.FAILED, reason),
            )
            for reason in CopyReason
        },
        "BackupActivity": {
            f"scope {scope.value}": dataclasses.replace(backup_activity, backup_scope=scope) for scope in BackupScope
        },
    }


@functools.cache  # The commands only read from it, and building one is slow.
def _make_client(kind: str, site: str, scenario: Callable[[Any], None] | None) -> Any:
    """A double whose lists return the ``kind`` of items: "items", "labels" or "none".

    ``scenario`` then changes what it answers.
    """
    client = make_mock_client()
    detail_labels = _detail_labels()

    def set_list(method: Any, listing: _Listing) -> None:
        def _list(*_args: Any, limit: int = 500, offset: int = 0, **_kwargs: Any) -> ListResult[Any]:
            return listing.page(kind, limit=limit, offset=offset)
        method.side_effect = _list

    def set_details(by_id: Any, by_name: Any, instances: Mapping[str, Any], extra: Mapping[str, Any]) -> None:
        by_id.side_effect = lambda name, **_kwargs: {**instances, **extra}[name]
        by_name.return_value = next(iter(instances.values()))

    # Infrastructure
    client.get_site_info.return_value = models.SITES[site]
    servers = models.BACKUP_SERVERS
    set_list(client.backup_servers.list, _Listing(_values(servers), _backup_server_labels()))
    set_details(client.backup_servers.get, client.backup_servers.get_by_name, servers, detail_labels["BackupServer"])
    storages = models.REMOTE_STORAGES
    set_list(client.remote_storages.list, _Listing(_values(storages), [
        *_each(storages["vault without usage"], "status", RemoteStorageStatus),
        *_each(storages["vault without usage"], "storage_type", RemoteStorageType),
    ]))
    set_details(client.remote_storages.get, client.remote_storages.get_by_name, storages, {})
    hypervisors = models.HYPERVISORS
    set_list(client.hypervisors.list, _Listing(
        _values(hypervisors), _each(hypervisors["every field"], "host_type", HypervisorType),
    ))
    set_details(client.hypervisors.get, client.hypervisors.get_by_name, hypervisors, {})

    # Plans
    set_list(client.plans.list, _Listing(_values(models.PROTECTION_PLANS), _protection_plan_labels()))
    set_details(
        client.plans.get, client.plans.get_by_name, models.PROTECTION_PLANS, detail_labels["ProtectionPlan"],
    )
    set_list(client.retirement_plans.list, _Listing(_values(models.RETIREMENT_PLANS), _retirement_plan_labels()))
    set_details(client.retirement_plans.get, client.retirement_plans.get_by_name, models.RETIREMENT_PLANS, {})
    tiering_plans = models.TIERING_PLANS
    set_list(client.tiering_plans.list, _Listing(_values(tiering_plans), _each(
        tiering_plans["every field"], "tiering_status", [TieringStatus(s, None) for s in VersionCopyStatus],
    )))
    set_details(
        client.tiering_plans.get, client.tiering_plans.get_by_name, tiering_plans, detail_labels["TieringPlan"],
    )

    # Activities and logs
    backups, restores = client.activities.backup, client.activities.restore
    set_list(backups.list, _Listing(_values(models.BACKUP_ACTIVITIES), _backup_activity_labels()))
    set_details(
        backups.get, backups.get_latest_by_workload_name, models.BACKUP_ACTIVITIES, detail_labels["BackupActivity"],
    )
    set_list(restores.list, _Listing(_values(models.RESTORE_ACTIVITIES), _restore_activity_labels()))
    set_details(restores.get, restores.get_latest_by_workload_name, models.RESTORE_ACTIVITIES, {})
    activity_log = models.ACTIVITY_LOGS["every field"]
    for method, logs, labels in (
        (client.logs.list_activity, models.ACTIVITY_LOGS, _each(activity_log, "log_type", APMActivityLogType)),
        (client.logs.list_drive, models.DRIVE_LOGS, []),
        (client.logs.list_connection, models.CONNECTION_LOGS, []),
        (client.logs.list_system, models.SYSTEM_LOGS, []),
    ):
        set_list(method, _Listing(
            _values(logs), [*_each(logs["every field"], "level", LogLevel), *labels],
            reports_total=method is not client.logs.list_activity,
        ))

    # Workloads
    tenant, domain = make_m365_tenant_info(tenant_id=models.uuid(92)), make_gws_domain_info()
    set_list(client.saas.list, _Listing([tenant, domain], [tenant, domain]))
    client.saas.get_m365_tenant.return_value = tenant
    client.saas.get_gws_domain.return_value = domain
    _set_workloads(client.machine.workloads, kind, lambda _type: {
        **models.MACHINE_WORKLOADS, "retired": models.RETIRED_MACHINE_WORKLOAD,
    }, lambda _type: _machine_workload_labels())
    _set_workloads(client.m365.workloads, kind, models.m365_workloads, lambda type_: _workload_labels(
        models.m365_workloads(type_)["backing up"],
    ))
    _set_workloads(client.gws.workloads, kind, models.gws_workloads, lambda type_: _workload_labels(
        models.gws_workloads(type_)["backing up"],
    ))
    backups.get_by_version.side_effect = _activity_of_version
    exports = _Listing(
        _values(models.EXPORT_ACTIVITIES), _each(models.EXPORT_ACTIVITIES["finished"], "status", M365ExportStatus),
    )
    set_list(client.m365.exchange_export.list, exports)
    set_list(client.m365.group_export.list, exports)

    # Sandboxes
    sandboxes = client.machine.sandboxes
    sandboxes.get_latest_version.return_value = models.VERSIONS["locked with failed copy"]
    sandboxes.get_resources.return_value = models.SANDBOX_RESOURCES["two locations"]
    sandboxes.get_default_settings.return_value = models.SANDBOX_SETTINGS["adapters and disks"]
    sandboxes.validate_settings.return_value = None
    if scenario is not None:
        scenario(client)
    return client


def _set_workloads(
    workloads: Any,
    kind: str,
    instances_of: Callable[[Any], Mapping[str, Any]],
    labels_of: Callable[[Any], Sequence[Any]],
) -> None:
    """Configure a workload collection; ``instances_of(workload_type)`` includes one named "retired"."""
    def _list(
        *_args: Any, is_retired: bool, limit: int, offset: int, workload_type: Any = None, **_kwargs: Any,
    ) -> ListResult[Any]:
        items = [wl for wl in instances_of(workload_type).values() if wl.is_retired == is_retired]
        return _Listing(items, labels_of(workload_type)).page(kind, limit=limit, offset=offset)

    def _get(name: str, *_args: Any, workload_type: Any = None, **_kwargs: Any) -> Any:
        return instances_of(workload_type)[name]

    def _get_by_name(_name: str, *_args: Any, is_retired: bool, workload_type: Any = None, **_kwargs: Any) -> Any:
        return next(wl for wl in instances_of(workload_type).values() if wl.is_retired == is_retired)

    def _list_versions(_wl: Any, *, limit: int, offset: int, **_kwargs: Any) -> ListResult[Any]:
        return _Listing(_values(models.VERSIONS), _version_labels()).page(kind, limit=limit, offset=offset)

    workloads.list.side_effect = _list
    workloads.get.side_effect = _get
    workloads.get_by_name.side_effect = _get_by_name
    workloads.list_versions.side_effect = _list_versions
    workloads.get_version.side_effect = lambda _wl, name: _VERSIONS[name]
    workloads.get_latest_version.return_value = next(iter(models.VERSIONS.values()))


def _activity_of_version(version: Any) -> Any:
    finished = version == models.VERSIONS["locked with failed copy"]
    return models.BACKUP_ACTIVITIES["finished" if finished else "ongoing"]


# ── Commands and their modes ──────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class Mode:
    """One way to run a command: its arguments and what the client and config file hold.

    Attributes:
        root_args: Options given before the command, such as ``--no-input``.
        answers:   What the user types, one line per prompt; a prompt after the last line sees the
            end of the input.
        scenario:  Changes what the client double answers.
        context:   Makes the context manager the command runs in, with the working directory
            already a temporary one.
        width:     The terminal width.
    """

    args: tuple[str, ...] = ()
    lists: str = "items"
    site: str = "every field"
    profiles: str = "several"
    root_args: tuple[str, ...] = ()
    answers: str = ""
    scenario: Callable[[Any], None] | None = None
    context: Callable[[], AbstractContextManager[None]] = contextlib.nullcontext
    width: int = _WIDTH


@dataclasses.dataclass(frozen=True)
class Command:
    """A command that prints data.

    Attributes:
        args:       Arguments every mode has, such as the NAME of a detail command.
        instances:  Names of the further instances a detail command shows, one mode each.
        direct:     The options that select one of them, before and after its name.
        has_labels: Whether the double has a list with every enum member the command displays.
        modes:      Modes that do not follow from the command's options.
    """

    args: tuple[str, ...] = ()
    instances: tuple[str, ...] = ()
    direct: tuple[tuple[str, ...], tuple[str, ...]] = (("--id",), ())
    has_labels: bool = False
    modes: Mapping[str, Mode] = dataclasses.field(default_factory=dict)


NAMESPACE = ("--namespace", models.uuid(3))
_LISTED = Command(has_labels=True)


def _detail(name: str, instances: Iterable[str], options: tuple[str, ...] = ()) -> Command:
    """A detail command; NAME shows the first instance, ``--id`` with ``options`` each of the others."""
    return Command(args=(name,), instances=tuple(instances)[1:], direct=(("--id",), options))


def _workload_commands(group: str, name: str, instances: Iterable[str]) -> dict[str, Command]:
    version_direct = ("--workload-id", next(iter(instances)), *NAMESPACE)
    return {
        f"{group} list": _LISTED,
        f"{group} get": _detail(name, instances, NAMESPACE),
        f"{group} version list": Command(args=(name,), has_labels=True),
        f"{group} version get": Command(
            args=(name,), instances=tuple(_VERSIONS)[1:], direct=((*version_direct, "--id"), ()),
        ),
    }


_LOG_COMMAND = Command(
    args=("apm-server-01",),
    has_labels=True,
    modes={"nas server": Mode(("--id", "updating secondary nas without storage data"))},
)

COVERED: dict[str, Command] = {
    "activity backup list": _LISTED,
    "activity backup get": _detail("vm-web-01", [*models.BACKUP_ACTIVITIES, *_detail_labels()["BackupActivity"]]),
    "activity restore list": _LISTED,
    "activity restore get": _detail("vm-web-01", models.RESTORE_ACTIVITIES),
    "config show": Command(modes={
        **{f"profile {name}": Mode(("--profile", name)) for name in ("lab", "dr", "unknown")},
        "global profile": Mode(root_args=("--profile", "lab")),
        "one profile": Mode(profiles="one"),
        "not configured": Mode(profiles="none"),
    }),
    "infra info": Command(modes={
        f"{output or 'table'}: {site}": Mode(("-o", output) if output else (), site=site)
        for site in tuple(models.SITES)[1:] for output in ("", "json")
    }),
    "infra hypervisor list": _LISTED,
    "infra hypervisor get": _detail("esxi1.example.com", models.HYPERVISORS),
    "infra server list": _LISTED,
    "infra server get": _detail("apm-server-01", [*models.BACKUP_SERVERS, *_detail_labels()["BackupServer"]]),
    "infra storage list": _LISTED,
    "infra storage get": _detail("my-container", models.REMOTE_STORAGES),
    **{f"log {kind} list": _LOG_COMMAND for kind in ("activity", "connection", "drive", "system")},
    **_workload_commands("machine", "vm-web-01", [*models.MACHINE_WORKLOADS, "retired"]),
    "machine sandbox resources": Command(args=("vm-web-01",), modes={
        "direct": Mode((
            "--workload-id", "vm", *NAMESPACE, "--version-id", "failed without locations",
        )),
    }),
    # A dry run only prints: the settings to stderr, and the result of checking them.
    "machine sandbox start": Command(args=("vm-web-01", "--dry-run"), modes={
        "every setting given": Mode((
            "vm-web-01", "--dry-run", "--location-id", models.uuid(90), "--vm-name", "drill-02", "--cpu", "2",
            "--memory", "2048", "--cpu-compatibility-mode", "--no-hyperv", "--video-card", "cirrus",
            "--machine-type", "pc", "--nic", "net-1:e1000:off", "--nic", "net-2:virtio:on",
            "--disk", "ide:on", "--disk", "sata:off", "--disk", "scsi:on",
        )),
        "no network": Mode(("vm-web-01", "--dry-run", "--no-network", "--video-card", "vmvga")),
    }),
    **{
        path: command
        for name, m365_type in M365_TYPES.items()
        for path, command in _workload_commands(
            f"m365 {name}", "alice@contoso.com", models.m365_workloads(m365_type),
        ).items()
    },
    **{f"{group} list": Command(args=("alice@contoso.com",), has_labels=True) for group in EXPORT_GROUPS},
    **{
        path: command
        for name, gws_type in GWS_TYPES.items()
        for path, command in _workload_commands(
            f"gws {name}", "alice@gwsdemo.example.com", models.gws_workloads(gws_type),
        ).items()
    },
    "plan protection list": Command(has_labels=True, modes={"one category": Mode(("--category", "machine"))}),
    "plan protection get": _detail(
        "Daily Backup", [*models.PROTECTION_PLANS, *_detail_labels()["ProtectionPlan"]],
    ),
    "plan retirement list": _LISTED,
    "plan retirement get": _detail("Compliance Retention", models.RETIREMENT_PLANS),
    "plan tiering list": _LISTED,
    "plan tiering get": _detail("30-Day Tiering", [*models.TIERING_PLANS, *_detail_labels()["TieringPlan"]]),
    "saas list": Command(),
}


def leaf_commands(tree: Mapping[str, Any], path: str = "") -> dict[str, dict[str, Any]]:
    """The commands without subcommands in a ``describe_cli()`` tree, by their full path."""
    if "commands" not in tree:
        return {path: dict(tree)}
    return {
        leaf_path: leaf
        for name, subtree in tree["commands"].items()
        for leaf_path, leaf in leaf_commands(subtree, f"{path} {name}".strip()).items()
    }


def modes_of(path: str, leaf: Mapping[str, Any]) -> dict[str, Mode]:
    """Every mode to run a covered command in; ``leaf`` is its description by ``describe_cli()``."""
    command = COVERED[path]
    return {**_common_modes(path, leaf, command), **command.modes}


def _common_modes(path: str, leaf: Mapping[str, Any], command: Command) -> dict[str, Mode]:
    """The modes that follow from the options a command has."""
    choices = {option: p.get("choices", []) for p in leaf["parameters"] for option in p["opts"]}
    formats = [name for name in choices.get("--output", []) if name != "table"]
    args = command.args
    modes = {"table": Mode(args), **{name: Mode((*args, "-o", name)) for name in formats}}
    if "--verbose" in choices:
        modes["verbose"] = Mode((*args, "--verbose"))
    if "--retired" in choices:
        modes["retired"] = Mode((*args, "--retired"))
        if "--verbose" in choices:
            modes["retired verbose"] = Mode((*args, "--retired", "--verbose"))
    if "--page-all" in choices:
        for name in ("table", *formats):
            modes[f"page-all {name}"] = Mode((*args, "--limit", "1", "--page-all", "-o", name))
    if "--offset" in choices:
        modes["second page"] = Mode((*args, "--limit", "1", "--offset", "1"))
    if path.endswith(" list"):
        # An explicit tenant or domain, as an empty list of SaaS applications offers no default.
        tenant = next(((option, "example") for option in ("--tenant-id", "--domain") if option in choices), ())
        modes["no items"] = Mode((*args, *tenant), lists="none")
        if "--history" in choices:
            modes["no items in history"] = Mode((*args, "--history"), lists="none")
        if command.has_labels:
            limit = ("--limit", "100") if "--limit" in choices else ()
            modes["every label"] = Mode((*args, *limit), lists="labels")
    before, after = command.direct
    for name in command.instances:
        direct = (*before, name, *after)
        modes[f"table: {name}"] = Mode(direct)
        modes[f"json: {name}"] = Mode((*direct, "-o", "json"))
    return modes


# ── Running commands ──────────────────────────────────────────────────────────

_PROFILES = {
    "none": {},
    "one": {"default": ProfileConfig(host="apm.corp.com", username="admin")},
    "several": {
        "default": ProfileConfig(
            host="apm.corp.com", username="admin", password="example-password",
            password_storage=PasswordStorage.PLAINTEXT, device_id="device-001",
        ),
        "lab": ProfileConfig(
            host="192.0.2.10:10443", username="admin", no_verify_ssl=True, password_storage=PasswordStorage.KEYRING,
        ),
        "dr": ProfileConfig(host="apm2.corp.com", username="admin"),
    },
}


# The user's own config file, which no run may touch.
REAL_CONFIG_DIR = synology_apm.sdk.config.CONFIG_DIR
REAL_CONFIG_FILE = synology_apm.sdk.config.CONFIG_FILE


class _RealConfigGuard:
    """Refuses every file operation of this process in the user's config directory while active.

    An audit hook sees an operation whichever function it is called through. It cannot be removed,
    so one hook is installed at the first use and does nothing while inactive.
    """

    def __init__(self) -> None:
        self._installed = False
        self._active = False
        self._refused: list[str] = []

    @contextlib.contextmanager
    def active(self) -> Iterator[None]:
        if not self._installed:
            sys.addaudithook(self._audit)
            self._installed = True
        self._refused.clear()
        self._active = True
        try:
            yield
        finally:
            self._active = False
        if self._refused:  # The command may have caught the exception.
            raise AssertionError(f"The user's own config was used: {', '.join(self._refused)}")

    def _audit(self, event: str, args: tuple[Any, ...]) -> None:
        if not self._active or not (event == "open" or event.startswith("os.")):
            return
        for path in args[:2]:
            if isinstance(path, (str, bytes, os.PathLike)) and Path(os.fsdecode(path)).is_relative_to(REAL_CONFIG_DIR):
                self._refused.append(f"{event} {os.fsdecode(path)}")
                raise AssertionError(f"The user's own config was used: {self._refused[-1]}")


_real_config_guard = _RealConfigGuard()


@contextlib.contextmanager
def fixed_environment(profiles: str = "none", width: int = _WIDTH) -> Iterator[None]:
    """Pin what the output depends on besides the client: terminal width, timezone, config file.

    The config file and the working directory are temporary ones, using the user's own config file
    or the OS keyring fails, and --page-all does not wait between pages.
    """
    if sys.platform == "win32":
        raise RuntimeError("The local timezone of a process cannot be set on Windows.")
    keyring_used = AssertionError("The OS keyring was used.")
    with (
        tempfile.TemporaryDirectory() as directory,
        patch.object(synology_apm.sdk.config, "CONFIG_DIR", Path(directory, "config")),
        patch.object(synology_apm.sdk.config, "CONFIG_FILE", Path(directory, "config", "config.toml")),
        patch("keyring.core.get_keyring", side_effect=keyring_used),  # where every keyring function ends
        patch("keyring.get_password", side_effect=keyring_used),
        patch("synology_apm.cli.output._PAGE_FETCH_DELAY_SECONDS", 0),
        _real_config_guard.active(),
    ):
        save_config(AppConfig({name: dataclasses.replace(p) for name, p in _PROFILES[profiles].items()}))
        working_directory = Path(directory, "work")
        working_directory.mkdir()
        try:
            with (
                patch.dict(os.environ, {"COLUMNS": str(width), "TZ": _TIMEZONE}),
                contextlib.chdir(working_directory),
            ):
                time.tzset()
                yield
        finally:
            time.tzset()


def _run(path: str, mode: Mode) -> str:
    """Run a command and return its command line, input, exit code and output as text.

    Two values that differ between runs or machines are replaced: the path of the config file, and
    today's date where a file name has it between underscores.
    """
    args = [*mode.root_args, *path.split(), *mode.args]
    client = _make_client(mode.lists, mode.site, mode.scenario)
    with fixed_environment(mode.profiles, mode.width), mode.context():
        dates = {date.today()}
        result = invoke_cli(client, args, input=mode.answers)
        dates.add(date.today())  # another one when the run went past midnight
        config_files = (REAL_CONFIG_FILE, synology_apm.sdk.config.CONFIG_FILE)
    if result.exception is not None and not isinstance(result.exception, SystemExit):
        raise RuntimeError(f"`{shlex.join(args)}` raised an unexpected exception") from result.exception
    text = f"$ synology-apm-cli {shlex.join(args)}\n"
    if mode.answers:
        text += f"input: {json.dumps(mode.answers)}\n"
    text += f"exit code: {result.exit_code}\n"
    for stream, output in (("stdout", result.stdout), ("stderr", result.stderr)):
        if output:
            for config_file in config_files:
                output = output.replace(str(config_file), "<config file>")
            for day in dates:
                output = output.replace(f"_{day:%Y%m%d}_", "_<today>_")
            text += f"--- {stream}\n{output}" + ("" if output.endswith("\n") else "\n(no newline at end)\n")
    return text


def describe_output(path: str, modes: Mapping[str, Mode]) -> dict[str, str]:
    """What a command prints in each mode, by mode name."""
    return {name: _run(path, mode) for name, mode in modes.items()}


# ── Snapshot files ────────────────────────────────────────────────────────────

_HEADING = "=== "


def snapshot_path(path: str) -> Path:
    return OUTPUT_DIR / f"{path.replace(' ', '_')}.txt"


def format_snapshot(outputs: Mapping[str, str]) -> str:
    return "\n".join(f"{_HEADING}{name}\n{text}" for name, text in outputs.items())


def load_snapshot(path: Path) -> dict[str, str]:
    """The inverse of ``format_snapshot()``."""
    outputs = {}
    # newline="" keeps the line ends as they are in the file.
    with path.open(encoding="utf-8", newline="") as file:
        sections = f"\n{file.read()}".split(f"\n{_HEADING}")[1:]
    for section in sections:
        name, _, text = section.partition("\n")
        outputs[name] = text
    return outputs
