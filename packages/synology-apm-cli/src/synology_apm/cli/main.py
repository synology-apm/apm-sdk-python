"""synology-apm-cli — Typer root entry point."""
from __future__ import annotations

import typer

from synology_apm.cli._context import AppContext
from synology_apm.cli._lazy import add_lazy_group

app = typer.Typer(
    name="synology-apm-cli",
    help="""Synology ActiveProtect Manager CLI.

\b
Connection settings (priority: high → low):
  1. CLI flags     --profile / --host / --username / --password / --no-verify-ssl
  2. Env vars      APM_PROFILE, APM_HOST, APM_USERNAME, APM_PASSWORD, APM_NO_VERIFY_SSL
  3. Config file   $XDG_CONFIG_HOME/synology-apm/config.toml if that variable is set, else
                   ~/.config/synology-apm/config.toml (set with synology-apm-cli config set)

\b
Examples:
  synology-apm-cli config set
  synology-apm-cli --host apm.corp.com --username admin machine list
  synology-apm-cli --host apm.corp.com:10443 --username admin machine list

\b
Output format (-o / --output):
  table   Rich table (default)
  json    JSON; pipe to jq: synology-apm-cli machine list -o json | jq '.[].name'
  yaml    YAML format
  csv     CSV (list commands only)

\b
Exit codes:
  0  Success
  1  General error (API error, failed operation)
  2  Usage error (missing, unknown or invalid input), or authentication failure
  3  Connection failure (host unreachable, TLS error)
  4  User cancelled (answered no to a confirmation prompt)
  5  Feature not supported by this APM version
""",
    no_args_is_help=True,
    context_settings={"help_option_names": ["-h", "--help"]},
)


@app.callback()
def _root_callback(
    ctx: typer.Context,
    host: str | None = typer.Option(None, "--host", help="APM hostname or IP, supports host:port (env: APM_HOST)"),
    username: str | None = typer.Option(None, "--username", "-u", help="Login account (env: APM_USERNAME)"),
    password: str | None = typer.Option(None, "--password", "-p", help="Password (env: APM_PASSWORD)"),
    profile: str | None = typer.Option(None, "--profile", help="Config profile name (env: APM_PROFILE)"),
    no_verify_ssl: bool | None = typer.Option(
        None, "--no-verify-ssl", help="Skip SSL verification (env: APM_NO_VERIFY_SSL)"
    ),
    no_input: bool = typer.Option(
        False, "--no-input",
        help="Disable all interactive prompts; exit with an error if required input is missing.",
    ),
    debug: bool = typer.Option(False, "--debug", hidden=True, help="Print API requests/responses to stderr."),
) -> None:
    ctx.obj = AppContext(
        host=host,
        username=username,
        password=password,
        profile=profile,
        no_verify_ssl=no_verify_ssl,
        no_input=no_input,
        debug=debug,
    )


# A group's module is imported when its commands are needed, so its help text is here, where `--help`
# finds it without the import.
add_lazy_group(app, "config", help=(
    "Manage APM connection settings ($XDG_CONFIG_HOME/synology-apm/config.toml if that variable is set, "
    "else ~/.config/synology-apm/config.toml)."
))
add_lazy_group(app, "machine", help="Manage Machine Workloads (PC / PS / VM / FS).")
add_lazy_group(app, "saas", help="List connected SaaS applications (M365 / GWS).")
add_lazy_group(app, "m365", help="Manage Microsoft 365 backup resources.")
add_lazy_group(app, "gws", help="Manage Google Workspace backup resources.")
add_lazy_group(app, "plan", help="Manage Protection Plans, Retirement Plans, and Tiering Plans.")
add_lazy_group(app, "activity", help="Query activity records.")
add_lazy_group(app, "infra", help="Show APM infrastructure information (Management Server and Backup Server).")
add_lazy_group(app, "log", help="Query backup server logs.")


def main() -> None:
    app()


if __name__ == "__main__":  # pragma: no cover
    main()
