# synology-apm-mcp

MCP server for [Synology ActiveProtect Manager (APM)](https://www.synology.com/en-global/dsm/feature/active-protect-manager), built on the `synology-apm-sdk`. Exposes APM backup and restore operations, protection plans, M365 and GWS workloads, infrastructure, activities, and logs as [Model Context Protocol](https://modelcontextprotocol.io/) tools and resources for LLM agents.

## Installation

No separate install step is required — every setup below runs `synology-apm-mcp` on demand
via [`uv`](https://docs.astral.sh/uv/getting-started/installation/)'s `uvx` launcher
(`"command": "uvx", "args": ["synology-apm-mcp"]`), which provisions Python 3.11+ and the
package itself automatically. Install `uv` once for your platform (macOS, Windows, or Linux),
then follow one of the client setups below. You'll also need a running APM instance and a
valid account.

## Configure APM Credentials

The MCP server does not collect or store APM credentials itself — it connects using a
`synology-apm-cli` config profile. Configure the `default` profile once, before installing
the MCP server in any client; this does not need the CLI to be installed:

```bash
uvx synology-apm-cli config set
```

This walks through host/username/password and writes them to
`~/.config/synology-apm/config.toml`, with the password optionally stored in the OS keyring.
To use a name other than `default`, pass `--profile <name>` and select it with the
`APM_PROFILE` environment variable (see Environment Variables below) or `synology-apm-mcp
--profile <name>`.

If the account has two-factor authentication enabled, `config set` also prompts once for a
verification code and registers this device as trusted for the profile. The MCP server itself
never prompts for a code; it uses the trusted device registered for its profile.

## Claude Desktop App (plugin)

**Prerequisite:** the Claude desktop app. The plugin's MCP server runs locally, so it works in
desktop-app sessions, not in Claude on the web.

1. Open **Plugins** in the sidebar, click **Add → Add marketplace**, enter `synology-apm/apm-sdk-python` in **URL**, and click **Sync**. Optionally turn on **Sync automatically** to pick up new plugin releases.
2. In the marketplace's plugin list, click **+** next to **Synology APM MCP Server**. This installs the MCP server and its workflow skills together.

This plugin connects using the `default` `synology-apm-cli` profile and `operator` mode.
The Claude desktop app currently has no UI to change plugin settings after install. If you
need a different profile or mode, install manually instead (see Claude Desktop App (manual
config) below).

## Claude Desktop App (manual config)

Open **Settings → Developer**, click **Edit Config** to open `claude_desktop_config.json`,
add the following, then fully quit and restart the app:

```json
{
  "mcpServers": {
    "synology-apm": {
      "command": "uvx",
      "args": ["synology-apm-mcp"],
      "env": {
        "APM_PROFILE": "default",
        "APM_MCP_MODE": "operator"
      }
    }
  }
}
```

## ChatGPT Desktop App (plugin)

**Prerequisite:** the ChatGPT desktop app. The plugin's MCP server runs locally, so it is
available only in the desktop app.

1. Open **Plugins** in the sidebar, click **Add → Add a marketplace**, enter `synology-apm/apm-sdk-python` in **Source** (leave **Git ref** and **Sparse paths** empty), and click **Add marketplace**.
2. Under **Personal → synology-apm**, click **+** next to **synology-apm-mcp**. This installs the MCP server and its workflow skills together.

This plugin connects using the `default` `synology-apm-cli` profile and `operator` mode.
The ChatGPT desktop app currently has no UI to change plugin settings after install. If you
need a different profile or mode, install manually instead (see ChatGPT Desktop App (manual
config) below).

## ChatGPT Desktop App (manual config)

Open `~/.codex/config.toml` (shared by the ChatGPT desktop app, the Codex CLI, and the Codex
IDE extension) and add the following:

```toml
[mcp_servers.synology-apm]
command = "uvx"
args = ["synology-apm-mcp"]

[mcp_servers.synology-apm.env]
APM_PROFILE = "default"
APM_MCP_MODE = "operator"
```

## Environment Variables

Set these in the `env` block of the manual configs above.

`APM_PROFILE`/`APM_HOST`/`APM_USERNAME`/`APM_PASSWORD`/`APM_NO_VERIFY_SSL` are the same
connection settings `synology-apm-cli` resolves:

```bash
APM_PROFILE=lab              # synology-apm-cli config profile to connect with (default: "default")

# Or set connection details directly instead of using a profile:
APM_HOST=apm.corp.com        # Override the profile's host directly (set together with USERNAME/PASSWORD)
APM_USERNAME=admin           # Override the profile's username directly
APM_PASSWORD=secret          # Override the profile's password directly
APM_NO_VERIFY_SSL=true       # Skip SSL verification, overriding the profile's own setting in
                             # either direction (also accepts "false" to force verification
                             # back on over a profile that has it disabled)
```

MCP-specific settings, with no `synology-apm-cli` equivalent:

| Variable | Purpose |
|----------|---------|
| `APM_MCP_MODE` | Controls which tools are registered: `readonly`, `operator` (default), or `admin`. See Operation Modes below. |
| `APM_MCP_AUDIT_LOG` | Path to a JSON-lines audit log file. See Audit Log below. |

## Operation Modes

| Mode | Tools available |
|------|-----------------|
| `readonly` | Read-only queries: list/get workloads, plans, activities, mailbox exports, logs, site info |
| `operator` | Above + trigger backups, cancel activities, start, cancel and download M365 mailbox exports, start sandboxes, view their screens, and open their consoles |
| `admin` | Above + lock/unlock backup versions, retire and delete workloads and change their plans, manage file servers, plans, remote storage, assign tiering plans to backup servers, auto-backup rules, and collaboration settings |

Tools not available in the current mode are not registered: the agent neither sees them nor
can call them.

## Audit Log

To record every call that changes something, opens a sandbox's console or takes its screenshot, or
gets the download link of a mailbox export, set `APM_MCP_AUDIT_LOG` to a file path:

```json
"env": {
  "APM_MCP_AUDIT_LOG": "/var/log/apm-mcp-audit.jsonl",
  ...
}
```

Each line is a JSON object:
```json
{"ts": "2026-07-15T10:30:00Z", "tool": "backup_workload", "params": {"workload": {"category": "machine", "workload_id": "123e4567-e89b-12d3-a456-426614174001", "namespace": "123e4567-e89b-12d3-a456-426614174000"}}, "outcome": "ok"}
```

`params` holds the arguments that identify what was acted on, never passwords, access keys, other
secrets, or the link or image a call returns.

## Troubleshooting

The server starts whether or not it can connect to APM. Without a connection, each tool call
returns a JSON error describing the failure together with a hint. What the server does next
depends on the failure:

- **APM could not be reached** (unreachable host, timeout, a self-signed certificate without
  `APM_NO_VERIFY_SSL`): each tool call tries to connect again and proceeds as soon as it
  succeeds, so a problem on the APM side needs no restart of the MCP server.
- **APM rejected the settings** (wrong password, two-factor authentication without a valid
  trusted device, not the primary management server) or there are none: the server does not try
  again, because repeated rejected sign-ins can lock the account. Correct the settings and
  restart the MCP server.

The connection settings are read once, when the server starts. To correct them, re-run
`uvx synology-apm-cli config set` (with `--profile <name>` for a non-default profile), which also
registers a trusted device for two-factor authentication; or fix the environment variables; or
select a different configured profile via `APM_PROFILE`.

Missing settings are also reported on stderr at startup, visible when running `synology-apm-mcp`
directly, or in the host application's MCP server logs (e.g. the Claude desktop app's Developer
settings). `synology-apm-mcp --debug` prints every request to APM there too.

The server exits at startup only for an unrecognized `APM_MCP_MODE` value.

## Available Tools

The MCP server exposes tools across eight domains:

- **Infrastructure**: site info, backup servers, remote storage, hypervisors
- **Workloads** (machine, Microsoft 365, and Google Workspace): one list tool per category, then get, backup, cancel, versions, lock/unlock, change plan, retire, and delete through one set of tools, which take the `key` that every listed workload carries
- **Machine**: file servers, sandbox recovery drills (resources, start with an optional dry run, screenshot, console link), verification videos
- **M365**: mailbox exports, auto-backup rules, collaboration settings, tenant lookup
- **GWS**: auto-backup rules, collaboration settings, protected account types, domain lookup
- **Plans**: protection, retirement, and tiering plans — list, get, create, update, delete
- **Activities**: backup and restore activities — list, get, cancel (canceling a restore asks for confirmation first, since it deletes a sandbox)
- **Logs**: activity, drive, connection, and system logs (DP appliances only)

The tools that create or update a plan, a remote storage, a file server, an auto-backup rule or
collaboration settings take one object, in the shape the matching get or list tool returns. An
update holds only what changes: a setting that is left out keeps its current value. Credentials are
never returned, so updating a remote storage always needs them again, and for S3-compatible storage and
ActiveProtect Vault also whether to trust a self-signed certificate (`trust_self_signed`).

Small, stable reference data is also available as **MCP resources**: `apm://site` (site overview
including workload counts by type), `apm://servers`, `apm://plans/protection`,
`apm://plans/retirement`, `apm://plans/tiering`, `apm://saas-applications`, and the
`apm://server/{server_id}` resource template. A list resource holds at most 500 items and says
`"truncated": true` when there are more; the corresponding list tool returns the other pages.

> **Note:** The sandbox screenshot tool returns an image. The sandbox console link works once
> and must be opened in a browser that can reach the backup server running the sandbox.

## Workflow Skills

When installed as a plugin in the Claude or ChatGPT desktop app,
workflow skills are also available (a manually configured server does not get them):

- **daily-backup-report** — Status report for a time window
- **catch-up-overdue-backups** — Find and trigger catch-up for overdue/failed workloads
- **analyze-storage-capacity** — Capacity planning across all servers and remote storage
- **generate-billing-report** — Compute backup charges per plan, server, workload type, or tenant
- **analyze-restore-activities** — Summarize and investigate restore activity trends
- **workload-inventory** — Full inventory of protected workloads by type and status
- **export-apm-config** — Snapshot of all APM configuration objects
- **investigate-backup-failure** — Root cause analysis for backup failures
- **review-verification-videos** — Check backup-verification status and fetch video links for VM/PS workloads
- **export-m365-mailboxes** — Bulk PST export of Exchange or Group mailboxes
- **provision-apm-config** — Bulk-create or update APM infrastructure/plans from a config description
- **manage-apm-resource** — View, update, or remove a single existing resource
- **manage-running-jobs-and-version-locks** — Cancel a running backup/restore/export job, or lock/unlock a backup version
- **reassign-or-retire-workload** — Move a workload to a different plan, or retire/delete it
- **sandbox-recovery-drill** — Boot a PS/VM backup in the built-in sandbox, check its screen, then clean up
- **apm-mcp-conventions** — Shared reference (list-vs-get field completeness, pagination, permission modes, workload keys, update semantics, destructive action preview pattern) the other skills point to; not a task on its own

## Local Development

The setups above run the *published* `synology-apm-mcp` package. To point a client at your own
checkout instead, replace `command`/`args` in either manual config above with:

```json
"command": "uv",
"args": ["run", "--directory", "/path/to/apm-sdk-python", "synology-apm-mcp"]
```

(TOML: `command = "uv"` / `args = ["run", "--directory", "/path/to/apm-sdk-python", "synology-apm-mcp"]`.)
The `env` block is unchanged either way.
