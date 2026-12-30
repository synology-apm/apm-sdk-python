"""Shared Typer option and argument declarations reused across command modules.

Each constant is a typer.Option or typer.Argument metadata object; commands reference it as the
parameter default (e.g. ``limit: int = LIMIT_OPTION``) so option names, defaults,
and help text stay identical everywhere they appear. A declaration used by one command only
stays in that command.

Short flags currently in use across the CLI (check here before adding a new one, to
avoid an accidental collision in some future command):

- ``-s`` search (this module's SEARCH_OPTION)
- ``-n`` namespace (this module's NAMESPACE_*OPTION; per-command where the help text differs)
- ``-v`` verbose (this module's VERBOSE_*OPTION; per-command where the help text differs)
- ``-o`` output (this module's OUTPUT_OPTION / LIST_OUTPUT_OPTION)
- ``-y`` yes (this module's YES_*OPTION; per-command where the help text differs)
- ``-q`` quiet (this module's QUIET_OPTION; per-command where the help text differs)
- ``-c`` category (``plan.py``)
- ``-d`` domain (``gws.py``)
- ``-f`` filename (``m365_export.py``, ``machine_sandbox.py``)
- ``-t`` tenant-id (``m365_export.py``)
- ``-u`` / ``-p`` / ``-h`` (root-level: username / password / help)
"""
from __future__ import annotations

import typer

from synology_apm.cli._validate import VERSION_STATUS_ARGS
from synology_apm.cli.output import ListOutputFormat, OutputFormat

# ── Listings ──────────────────────────────────────────────────────────────

SEARCH_OPTION = typer.Option(None, "--search", "-s", help="Keyword search")
LIMIT_OPTION = typer.Option(25, "--limit", min=1, help="Maximum records to show")
VERSION_LIMIT_OPTION = typer.Option(25, "--limit", min=1, help="Maximum versions to show")
VERSION_STATUS_OPTION = typer.Option(
    None, "--status", help="Version status filter, repeatable: " + " / ".join(VERSION_STATUS_ARGS),
)
OFFSET_OPTION = typer.Option(0, "--offset", min=0, help="Pagination start offset (default 0)")
PAGE_ALL_OPTION = typer.Option(
    False, "--page-all",
    help="Fetch all pages automatically, starting from --offset, using --limit as the page size",
)
LIST_OUTPUT_OPTION = typer.Option(ListOutputFormat.TABLE, "--output", "-o", help="Output format")
OUTPUT_OPTION = typer.Option(OutputFormat.TABLE, "--output", "-o", help="Output format")
SINCE_OPTION = typer.Option(
    None, "--since",
    help="Start time: 30m / 1h / 24h / 7d or ISO 8601 (e.g. 2026-04-01T00:00:00)",
)
UNTIL_OPTION = typer.Option(
    None, "--until",
    help="End time: 30m / 1h / 24h / 7d or ISO 8601 (e.g. 2026-04-20T23:59:59)",
)
RETIRED_FILTER_OPTION = typer.Option(
    False, "--retired", help="Show only retired workloads (default: show protected only)",
)
NAMESPACE_FILTER_OPTION = typer.Option(
    None, "--namespace", "-n",
    help=(
        "Show only workloads on the given backup server(s), repeatable "
        "(get namespace from synology-apm-cli infra server list --verbose)"
    ),
)
PLAN_FILTER_OPTION = typer.Option(
    None, "--plan",
    help=(
        "Plan name or ID (repeatable). Resolved against Protection Plans, or Retirement "
        "Plans if --retired is set."
    ),
)
WORKLOAD_STATUS_FILTER_OPTION = typer.Option(
    None, "--status",
    help=(
        "Backup status filter, repeatable: queuing / backing_up / success / failed / "
        "partial / canceled / no_backups / deleting"
    ),
)
HISTORY_OPTION = typer.Option(False, "--history", help="Show completed activities instead of ongoing activities")
VERBOSE_OPTION = typer.Option(False, "--verbose", "-v", help="Verbose mode")
VERBOSE_PLAN_ID_OPTION = typer.Option(False, "--verbose", "-v", help="Verbose mode (shows Plan ID)")

# ── Addressing one resource ───────────────────────────────────────────────
# Search mode takes a NAME argument, direct mode an ID. ``--id`` names the resource the command is
# about; where that is a version, ``--workload-id`` names the workload it belongs to.

WORKLOAD_NAME_ARGUMENT = typer.Argument(None, help="Workload name (search mode)")
WORKLOAD_ID_OPTION = typer.Option(None, "--id", help="Workload ID (direct mode)")
WORKLOAD_ID_WITH_NAMESPACE_OPTION = typer.Option(
    None, "--id", help="Workload ID (direct mode; requires --namespace)",
)
OWNER_WORKLOAD_ID_OPTION = typer.Option(None, "--workload-id", help="Workload ID (direct mode)")
NAMESPACE_OPTION = typer.Option(None, "--namespace", "-n", help="Backup server namespace (direct mode)")
NAMESPACE_WITH_ID_OPTION = typer.Option(
    None, "--namespace", "-n", help="Backup server namespace (direct mode; requires --id)",
)
RETIRED_OPTION = typer.Option(False, "--retired", help="Search in retired workloads (search mode)")
VERSION_ID_OPTION = typer.Option(None, "--id", help="Version ID (from version list)")
VERSION_ID_OR_LATEST_OPTION = typer.Option(
    None, "--id", help="Version ID (from version list; omit to get the latest)",
)
LATEST_BY_WORKLOAD_NAME_ARGUMENT = typer.Argument(None, help="Workload name (search mode; returns the latest)")
ACTIVITY_ID_OPTION = typer.Option(None, "--id", help="Activity ID (direct mode)")
PLAN_NAME_ARGUMENT = typer.Argument(None, metavar="NAME", help="Plan name (search mode)")
PLAN_ID_OPTION = typer.Option(None, "--id", help="Plan ID (direct mode)")
SERVER_NAME_ARGUMENT = typer.Argument(None, help="Server name or hostname (search mode)")
SERVER_ID_OPTION = typer.Option(
    None, "--id", help="Backup Server ID (direct mode; from synology-apm-cli infra server list --verbose)",
)

# ── Actions ───────────────────────────────────────────────────────────────

RETIREMENT_PLAN_OPTION = typer.Option(
    None, "--plan", help="Retirement Plan name or ID (required). Resolved against Retirement Plans.",
)
NEW_PLAN_OPTION = typer.Option(
    None, "--plan",
    help="Plan name or ID (required); see the command description for how the plan type is resolved.",
)
YES_OPTION = typer.Option(False, "--yes", "-y", help="Skip confirmation prompt")
YES_IRREVERSIBLE_OPTION = typer.Option(
    False, "--yes", "-y", help="Skip confirmation prompt (destructive, irreversible)",
)
QUIET_OPTION = typer.Option(False, "--quiet", "-q", help="Suppress output; suitable for scripting")
