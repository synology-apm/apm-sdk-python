# APM CLI — Command Behavior Reference

> Corresponding product: Synology ActiveProtect Manager

**Purpose of this document**: companion reference to [`README.md`](README.md) (the CLI design
contract) — the canonical output-format rendering, the per-command behavior contract (what
`--help` and those renders can't show), status/color conventions, and the SDK exception → CLI
error mapping. Read `README.md` first for conventions and the "Adding a New Command" recipe,
which points here only for the specific command a change actually touches. This is reference
material, not a document meant to be read cover to cover.

---

## Table of Contents

- [Output Formats](#output-formats)
- [Detailed Command Specifications](#detailed-command-specifications)
   - [config — Configuration Management](#config--configuration-management)
   - [machine — Device Workload Management](#machine--device-workload-management)
      - [machine sandbox — Sandbox Recovery Drill](#machine-sandbox--sandbox-recovery-drill)
   - [saas — SaaS Application Overview](#saas--saas-application-overview)
   - [m365 — M365 Workload Management](#m365--m365-workload-management)
   - [m365 exchange export / m365 group export — Mailbox PST Export](#m365-exchange-export--m365-group-export--mailbox-pst-export)
   - [gws — GWS Workload Management](#gws--gws-workload-management)
   - [plan protection / retirement / tiering — Plan Management](#plan-protection--retirement--tiering--plan-management)
   - [activity — Activity Log Queries](#activity--activity-log-queries)
   - [infra — Infrastructure Information](#infra--infrastructure-information)
   - [log — Backup Server Logs](#log--backup-server-logs)
- [Status and Color Conventions](#status-and-color-conventions)
- [Error Handling](#error-handling)

---

## Output Formats

This section is the canonical example library: each interaction pattern (list table, get detail block, action confirmation, irreversible warning) is rendered **once** here, using `machine` commands as the subject. Command sections in [Detailed Command Specifications](#detailed-command-specifications) do not repeat rendered output — they only note how their output differs from these patterns.

### Table (default)

Rendered with Rich, with status colors and icons. Canonical list example (`synology-apm-cli machine list` default columns):

```
$ synology-apm-cli machine list

 Name            Type             Status         Verification  Last Backup          Protected Size  Copy Size  Protection Plan  Backup Server  Copy Destination
 ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
 CORP-PC-001     PC/Mac           ✓ Success      -             2026-04-21 09:23:00  145.3 GB        -          Daily Backup     apm-server-01  -
 prod-server-01  Physical Server  ✓ Success      ✓ Success     2026-04-21 09:15:00  80.2 GB         12.4 GB    Daily Backup     apm-server-01  DSM-Storage (MyVault)
 vm-web-01       Virtual Machine  — No Backups   -             -                    0 B             -          Daily Backup     apm-server-01  -
 old-laptop      PC/Mac           ✗ Failed       -             2026-03-10 14:00:00  22.1 GB         -          Daily Backup     apm-server-01  -
Showing 4 of 4
```

> **Note (pagination summary):** table list output is followed by `Showing N of M` (number of results / total matching count). When `--offset` is used, it shows `Showing X–Y of M`. When the endpoint does not report a total count, only `Showing N` is printed.

Every list command's exact column set (and which extra columns `--verbose` adds) is declared
in `_columns.py` (`plan.py` and `machine_sandbox.py` hold those of their detail views).

> **Note (control characters):** in all output for people (tables, detail blocks, messages, questions) a control character in a value, line breaks and tabs included, is shown as an escape: `\x1b`, `\x0a`. JSON, YAML and CSV output keep the value as it is.

### JSON (`--output json`)

Outputs the SDK model's `to_dict()` fields (nested structure) with the CLI's own changes to them (`_serializers.py`), suitable for jq / script processing. datetime fields are output in local-timezone ISO 8601 (e.g. `2026-05-16T16:54:20+08:00`):

```bash
$ synology-apm-cli machine list --output json
```

```json
[
  {
    "workload_id": "123e4567-e89b-12d3-a456-426614174000",
    "name": "CORP-PC-001",
    "last_backup_at": "2026-04-21T09:23:00+08:00",
    "protected_data_bytes": 156014686208,
    "status": "success",
    "backup_server": { "name": "apm-server-01", "endpoint": "192.0.2.1", "..." : "..." },
    "workload_type": "pc",
    "plan_name": "Daily Backup",
    "plan_id": "123e4567-e89b-12d3-a456-426614174002"
  }
]
```

> **Note:** the example is shortened. Every field is always present; the SDK model's docstring
> says when each holds a value rather than `null` (e.g. `backup_progress`, `fs_config`).

### YAML (`--output yaml`)

Same fields as JSON, rendered as YAML — e.g. `synology-apm-cli machine get "CORP-PC-001" --output yaml`.

### CSV (`--output csv`)

**Supported only by list commands** (get commands do not offer this option). Outputs a flattened set of fields, suitable for importing into spreadsheets or pipeline processing:

```bash
$ synology-apm-cli machine list --output csv > machines.csv
```

Field policy:
- The field set aligns with table mode, `--verbose` columns included (not the full set of dataclass fields)
- Values are machine-readable raw values (datetime → local-timezone ISO 8601; bytes → integer; enum → semantic string)
- Nested objects are flattened into separate fields (e.g. `backup_server_name`, `retention_type`)
- A value that is missing, or does not apply to the item, is an empty string
- Every row of a command has the same columns, whichever items are listed

### Auto-pagination (`--page-all`)

`--limit` takes 1 or more and `--offset` 0 or more; another value is a usage error (exit 2).

All list commands that support `--limit` / `--offset` provide a `--page-all` flag: starting from `--offset`, using `--limit`
as the page size, it automatically fetches page by page until all data is retrieved (with a fixed internal delay between fetches).

| `--page-all` + `--output` | Actual output |
| --- | --- |
| `--page-all --output table` (default) | First fetches all pages, then renders a **single** merged table and footer, in the same format as a single-page output without `--page-all` |
| `--page-all --output json` | NDJSON: each record is output as one line of compact JSON, streamed page by page |
| `--page-all --output csv` | The first page outputs the header + data rows; subsequent pages output only data rows (same field order) |
| `--page-all --output yaml` | Each page is prefixed with `---`, forming a YAML multi-document stream |

`synology-apm-cli infra storage list` and `synology-apm-cli infra hypervisor list` do not support `--limit` / `--offset` (the API returns all data in one call), so `--page-all` is not provided.

### Search / Direct mode

Resource-addressed commands accept two mutually exclusive addressing modes; combining them is an argument error, and omitting both is a usage error (exit 2, see [Error Message Format](#error-message-format)):

- **Search mode** — positional `<NAME>`: case-insensitive exact match on the resource's name or, where it has one, its other identifier: UPN (M365 user) or email (M365 group, GWS user), endpoint (storage), hostname (backup server), hostname or address (hypervisor).
- **Direct mode** — `--id <ID>`: direct ID lookup. Workload commands additionally require `--namespace <NS>`; every `version` subcommand and the `export` subcommands use `--workload-id` instead — for `version get`/`lock`/`unlock` and `export cancel`/`download`, because `--id` there addresses the version/activity; for `version list`, because it lists every version of the workload, so there's no single version for `--id` to address. `machine sandbox` follows its own [Addressing](#addressing) rules.

M365 and GWS commands are scoped to one tenant (`-t/--tenant-id`) or domain (`-d/--domain`). When the option is omitted, in either mode, the first one is used and reported on stderr as `(Using tenant: <id>)` / `(Using domain: <id>)`.

### Get detail block

Canonical example (`synology-apm-cli machine get`, table mode). Workload get commands (`machine get` / `m365 <scope> get` / `gws <scope> get`) share this two-block layout; plan / infra get commands use a similar `Header: <name>` + `─` rule + `Label: value` section layout. The lines of each view are declared next to its command (the `Field` sequences). A field without a value prints `-`.

```
$ synology-apm-cli machine get "CORP-PC-001"

Workload: CORP-PC-001
── Workload Information
  ID:             123e4567-e89b-12d3-a456-426614174000
  Namespace:      123e4567-e89b-12d3-a456-426614174001
  Type:           Machine / PC/Mac
  Device UUID:    123e4567-e89b-12d3-a456-426614174006
  Agent:          1.2.0-71845
  IP:             192.0.2.30

── Backup Status
  Status:         ✓ Success
  Plan:           Daily Backup
  Plan ID:        123e4567-e89b-12d3-a456-426614174002
  Last Backup:    2026-04-21 09:23:00
  Protected Size: 145.3 GB
  Backup Server:  apm-server-01
  Copy Dest:      -
```

> - The Workload Information block always starts with ID / Namespace / Type; the rows after Type vary by workload type.
> - The Backup Status block ends with Plan / Plan ID / Last Backup / Protected Size / Backup Server / Copy Dest; a `Copy Size` row is inserted before Backup Server only when the workload has backup copy data (non-zero).
> - A `Verification` row follows Status when the workload has a verification status.
> - Retired workload: the Backup Status block does not show the Status line.

### Copy status detail lines

Wherever a backup-copy / tiering status is rendered in a detail view (`plan protection get` Copy Status, `plan tiering get` and `infra server get` Tiering Status — all via `fmt_copy_status` / `fmt_copy_reason`), the status line appears only when the status is set and not NOT_ENABLED, and is followed by up to two indented detail lines:

```
<formatted status>
<N versions pending, X remaining>     ← WAITING/SCHEDULED/IN_PROGRESS/RETRY/FAILED, when pending_version_count > 0;
                                         the ", X remaining" suffix is omitted when remaining_bytes is unavailable
<N workloads skipped.>                ← SKIPPED: skipped workload count (plan protection get only)
<error detail message>                ← RETRY/FAILED/SKIPPED: reason string (fmt_copy_reason)
```

### Action confirmation flow

Canonical example (`synology-apm-cli machine change-plan`). The plan and workload summary of `change-plan` is always printed (to stderr); `--yes` skips only the prompt. A declined confirmation prints `Cancelled.` and exits 4. With `--no-input` and without `--yes`, a command prints an error on stderr instead of the prompt, changes nothing and exits 1: `✗ Confirmation is required: pass --yes when using --no-input.` where it asks to confirm an action, and `✗ File already exists: <file>` with the detail line `Pass --yes to overwrite it when using --no-input.` where it asks to overwrite a file (`export download`, `machine sandbox screenshot`). Note the ASCII `->` arrow in the `Current plan:` line.

```
$ synology-apm-cli machine change-plan "CORP-PC-001" --plan "Daily Backup"

Applying protection plan:
  Plan:      Daily Backup (123e4567-e89b-12d3-a456-426614174002)
  Retention: 30 days
  Schedule:  Daily Backup
  Workload:  CORP-PC-001 (PC/Mac, ID: 123e4567-e89b-12d3-a456-426614174000)

⚠ Current plan: Old Plan -> Daily Backup

Confirm change plan? [y/N]: y
✓ Plan changed: CORP-PC-001
```

> - When the resolved plan is a Retirement Plan (retired workload), the header is `Updating retirement plan:` and the summary shows Plan / Retention only (no Schedule line).
> - The workload type label in parentheses is machine-only; M365 and GWS workloads show `<name> (ID: <workload-id>)` without a type label.
> - Simple cancel confirmations (`machine cancel` / `m365 <scope> cancel` / `gws <scope> cancel`) use a shorter variant: header `⚠ Confirm cancel backup?`, `  Workload:  <name> (<type label>)` (no type label for M365/GWS), prompt `  Confirm? [y/N]:`, success line `✓ Backup cancelled: <name>`. Their summary belongs to the question, so `--yes` skips it too.

### Irreversible-warning flow

Canonical example (`synology-apm-cli machine retire`). The warning summary is printed even with `--yes`, so that an irreversible action can be reviewed:

```
$ synology-apm-cli machine retire "old-laptop" --plan "Compliance Retention"

⚠ Warning: this action is irreversible!

  Workload:     old-laptop (PC/Mac)
  Retirement Plan: Compliance Retention (123e4567-e89b-12d3-a456-426614174003)
  Retention:    90 days
  The workload will be retired and no longer backed up.
  Existing backup versions will not be deleted immediately.

  Confirm retire? [y/N]: y
✓ Workload retired: old-laptop
```

> The M365/GWS variant is identical except the Workload line has no type label.

---

## Detailed Command Specifications

> This section records only what `--help` and the canonical [Output Formats](#output-formats)
> examples above can't show: Search/Direct mode deviations, cross-command behavioral rules,
> and non-obvious flow logic (e.g. how a value is auto-resolved, what triggers a specific
> error, an action's exact terminal states). Table columns, enum → display-string mappings and
> JSON shapes live in the code (`_columns.py`, `_labels.py`, `_display.py`, `_serializers.py`).

### config — Configuration Management

`set`, `show` and `clear` act on the profile named by the first of: their own `--profile`, the global
`--profile`, `APM_PROFILE`, `default`. `clear --all` ignores all of them.

`config set` is an interactive wizard (host → username → password → SSL verify); see its
`--help` for the `--no-input` behavior.

```
$ synology-apm-cli config set

APM host (e.g. apm.corp.com or apm.corp.com:10443): apm.corp.com
Username: admin
Password (leave blank to prompt each time, not saved):
Skip SSL verification? (choose y for self-signed certificates) [y/N]: y

✓ Settings saved to ~/.config/synology-apm/config.toml (profile: default)
```

`config set` saves only what it is given after its name or at its prompts. `--host` or `--username`
before it is a usage error (``Pass --host after `config set`, not before it.``, exit 2) before anything
is asked or saved. `APM_HOST`, `APM_USERNAME`, `APM_PASSWORD` and `APM_NO_VERIFY_SSL` are ignored, and
so are the global `--password` and `--no-verify-ssl`.

`config show` never displays the password itself; see its `--help`, and `config clear`'s,
for their keyring-interaction behavior. When `--profile` (its own or the global one) names a profile that is not
configured, it prints the [missing-settings hint](#hints-for-common-usage-issues) and exits 1; without
`--profile`, a profile that is not configured is shown with `(not set)` fields.

Without `--save-password`, a password typed at the prompt is kept where the profile already keeps
one, or in the config file (plaintext) when it keeps none; a blank one leaves what is stored
unchanged. Renaming the account of a profile whose password is in the keyring needs the password
again: left blank, it is an error (exit 1).

`--save-password none` asks for the password once, uses it to verify the connection and prints
`Password was not saved; it will be asked for on each command.`; `plaintext` and `keyring` ask for it
twice.

**OS Keyring Storage**: a profile's password is stored under a stable, documented
`service`/`username` pair — `synology-apm-cli:<profile>` / `<profile's APM account>` — which
lets a credential be pre-seeded directly (`keyring set synology-apm-cli:lab admin`) without
the interactive wizard; the config file still needs `password_storage = "keyring"` recorded
for the profile.

> **Warning:** if the OS keyring backend is unavailable (e.g. a headless Linux host with no
> Secret Service running), commands needing the password fail with a hint to use
> `APM_PASSWORD` instead. When `config set` cannot store the password there, it saves nothing and
> exits 1 with a hint to use another `--save-password` choice. When the config file cannot be written,
> it puts the keyring back as it was and exits 1. When the password prompt is left blank
> and the stored password cannot be read, or none is stored for the profile, it saves the other
> settings with a warning that the connection was not verified (exit 0).

**Two-factor authentication (TOTP)**: whenever a password is available to test with (and
`--no-input` is not given), `config set` also attempts a real connection; on success it prints
`✓ Connection verified.`. When APM refuses the login, for whatever reason (a wrong password, a locked
account, ...), it prints `✗ Authentication failed: <message>`, changes neither the config file nor the
OS keyring, and exits 2. When the connection fails in another way (the host cannot be reached, its
certificate is refused), or the two-factor registration below cannot be completed, it saves the
settings with a warning (exit 0). If the account requires a two-factor code, it prompts once (retrying
on an incorrect code, up to 3 attempts) and, on success, registers this device as trusted:

```
$ synology-apm-cli config set --host apm.corp.com --username admin --save-password keyring

...
Two-factor authentication code: 123456

✓ Settings saved to ~/.config/synology-apm/config.toml (profile: default)
✓ Password stored in the OS keyring.
✓ Registered a trusted device for two-factor authentication.
```

`config show` reports the trusted-device status as an additional `2FA device:` line
(`registered` or `(not registered)`). `config clear --forget-device [--profile <name>]`
clears only the registered device (host/username/password untouched, no confirmation prompt) —
use it to force re-verification, e.g. after revoking trusted devices in DSM. This is the *only*
place synology-apm-cli ever handles a two-factor code; every other command that finds no valid
trusted device on file fails with a message pointing back at `config set`, rather than
prompting.

---

### machine — Device Workload Management

Manages device backup Workloads (PC, Physical Server, VM, File Server).

The subcommands that take `--retired` (`get` / `change-plan` / `version list` / `version get` / `version lock` / `version unlock`) search only protected Workloads in search mode; `--retired` searches retired Workloads instead. In direct mode (`--id`/`--workload-id` + `--namespace`), `--retired` has no effect.

`retire`: in search mode, when the name is not found among protected workloads, the CLI
probes retired workloads; if the workload is already retired, the error is `Workload
'<name>' is already retired.` (exit 1) instead of a not-found error.

`change-plan`: see its `--help` for how the target plan type is auto-detected.

`version get`: `--id` (Version ID) is optional; the latest version is fetched automatically
if omitted (reported on stderr as `(Using version: <id>, created at <time>)`). Its detail
view reuses the same `Activity Detail` body as `synology-apm-cli activity backup get` (see
[activity backup get](#synology-apm-cli-activity-backup-get)).

#### machine sandbox — Sandbox Recovery Drill

Boots a PS or VM backup version as a sandbox VM on the appliance's built-in hypervisor.

##### Addressing

- `resources` / `start` take the workload in [search or direct mode](#search--direct-mode)
  (`--workload-id` + `--namespace`, since the sandbox does not exist yet). `--version-id`
  defaults to the latest successful or partially successful version, reported on stderr as
  `(Using version: <id>, created at <time>)`; a workload without one is an error (exit 1).
- `screenshot` / `connect` / `vnc` take the sandbox as `<NAME>` or `--id <ACTIVITY_ID>` (its
  restore activity; no `--namespace`); giving both is an error. `<NAME>` is the workload's
  whole name, in any case (a name in the same case wins), and picks its one ongoing
  sandbox. With none it fails (exit 1, `NAME has no ongoing sandbox.`); with several it fails
  (exit 1) and lists each one's activity ID and VM name, to pick one with `--id`.

##### Lifecycle and errors

A sandbox is a restore activity. Start it with `machine sandbox start`, follow it with
`activity restore list`/`get` (Restore Type `Instant Restore (Sandbox)`) until its status is
`● Ready`, and stop it with `activity restore cancel`, which also deletes the VM.

`screenshot` / `connect` / `vnc` power the sandbox on first if needed. They fail when:

- the sandbox is not ready: exit 1, with a message saying it is still starting, is no longer
  running, or is not a sandbox;
- the sandbox's console does not answer in time: exit 3;
- anything else goes wrong: the standard
  [SDK exception mapping](#sdk-exception--cli-error-mapping).

##### `synology-apm-cli machine sandbox resources`

One section per location the version can be restored from, the default first (`(default)`
after its name): location ID, CPU and memory limits, and a network table (with SR-IOV support).
A location without networks prints `none`; its default sandbox has no network
adapter.

##### `synology-apm-cli machine sandbox start`

Starts from the default settings of `--location-id` (or the default location), and each
setting flag given replaces its default. `--vm-name` sets the sandbox VM's name.

- `--nic` (repeatable) replaces the default adapters, and `--no-network` removes them; the two
  are mutually exclusive. `--disk` (once per backed-up disk, in order) replaces the default
  disks. Value formats are in `--help`; a malformed value is an error (exit 2) before connecting.
- A setting error is printed as `✗ <flag>: <message>` (exit 1), where `<flag>` is the flag
  that sets the setting. For a rule about two settings (`--cpu-compatibility-mode` requires
  `--no-hyperv`; `ide` disks are not available with machine type `q35`), it names both flags
  when both were given, otherwise the one given.
- A setting that breaks a rule of its own (name format, the two-setting rules above) fails
  before the settings are printed. Settings that pass these rules are printed to stderr under
  `Sandbox settings:`, with the flags given on the command line marked `(set)`, before the
  [confirmation](#action-confirmation-flow), which is asked on stderr too, so that stdout holds
  only the result. `-y` skips only the prompt and `-q` only the result message.
- The location's own limits are checked after the confirmation and before anything starts.
  An error about the location, CPU, memory, or network adapters is followed by
  `Allowed values: synology-apm-cli machine sandbox resources …` with the resolved workload and
  version. An unknown `--location-id` fails the same way before the settings are printed.
- `--dry-run` runs the location checks without a prompt, prints `✓ Settings are valid; nothing
  was started.`, and starts nothing.
- It returns once the sandbox is started: `✓ Sandbox started.`, the `Workload:` and `Sandbox:`
  (VM name) rows, then a pointer to `activity restore list`.
- `-o json` / `yaml` prints the settings document instead of the result message, with or
  without `--dry-run`.

##### `synology-apm-cli machine sandbox screenshot`

`screenshot -f FILE [--press KEY]... [--delay SECONDS]` writes the current screen as a PNG and
prints `✓ Screenshot saved: FILE`.

- An existing `FILE` is overwritten after a prompt (`-y` skips it; declined → exit 4; with
  `--no-input` and without `-y` → error naming the file, exit 1). Exit 1 when the file can't be
  written.
- `--press` (repeatable; choices in `--help`) presses the keys in order first, and the capture
  follows `--delay` seconds later (0-60, default 2). Without `--press` no input is sent to the
  sandbox, and `--delay` alone is an error (exit 2) before connecting.
- It can be repeated while the OS boots. Each run opens a new console access, which adds an
  entry to the activity's log.

##### `synology-apm-cli machine sandbox connect`

Prints the console URL alone on stdout (so it can be piped). On stderr it prints a notice (the
URL is single-use, needs no sign-in, and must not be shared). The URL opens on the backup
server that runs the sandbox. Request a new URL for every open.

##### `synology-apm-cli machine sandbox vnc`

`vnc [--port N]` listens on `127.0.0.1` (`--port 0`, the default, picks a free port), prints
`vnc://127.0.0.1:PORT` alone on stdout, and prints a notice on stderr: no password, any user of
this computer can connect, Ctrl+C closes it. Each VNC client gets its own connection to the
sandbox until Ctrl+C (exit 0, `VNC relay closed.` on stderr). Exit 1 when the port can't be
opened.

---

### saas — SaaS Application Overview

`synology-apm-cli saas list` lists all connected SaaS applications (M365 tenants + GWS
domains). Columns are shared across both categories: `ID` shows the M365 tenant UUID or the
GWS domain (GWS has no separate opaque ID); `Tenant / Domain` shows the M365 tenant's domain
or the GWS domain itself. `--verbose` adds a `Domain Admin` column (GWS only; `-` for M365 rows).

---

### m365 — M365 Workload Management

Manages Microsoft 365 SaaS backup Workloads, divided into six subcommand groups by service
type:

| Subcommand | Service Type | Identifier besides the name |
|--------|---------|---------|
| `exchange` | Mailbox (Exchange) | UPN |
| `onedrive` | OneDrive | UPN |
| `chat` | Teams Chat | UPN |
| `group` | Group Exchange | Group mailbox email |
| `sharepoint` | SharePoint Sites | — |
| `teams` | Teams Channels | — |

Only `exchange` and `group` support `export` (mailbox PST export; see the next section).

M365 workloads have no verification concept: `--verify-status` doesn't exist, and `get`/`version`
detail views never show a Verification line.

---

### m365 exchange export / m365 group export — Mailbox PST Export

Applies to the `exchange` and `group` subcommand groups, which share one implementation. Differences:

| Item | exchange | group |
|------|---------|-------|
| Identifier | UPN | Group email |
| `--archive-mailbox` | Supported | Hidden and silently ignored (no archive-mailbox concept for a group mailbox) |

`download`'s two modes (auto-start vs. direct) are described in its own `--help`; the internal
flow once auto-start begins:

1. Resolve the backup version (latest unless `--version-id`); if the local destination file already
   exists, ask to overwrite it (see [Action confirmation flow](#action-confirmation-flow)), then
   start the export. Direct mode asks before it looks up the export.
2. If immediately downloadable, download it.
3. Otherwise: with `--no-wait`, print the Activity ID (or a hint to run `export list`) and
   suggest re-running with `--id` to download (exit 0). Without `--no-wait`, poll until
   downloadable; on Ctrl+C, ask whether to cancel the server-side task, then **exit 4 either
   way**. After a yes, an export that no poll has found is looked up once more: when it is not
   listed yet or the lookup fails, an error says so and the task is left running; when it has
   already finished, the command says that instead. Ctrl+C while the task is looked up or canceled
   leaves it running. The end of the input at the question counts as no. A second Ctrl+C there
   leaves the task running (`Cancelled.`, exit 4), and with `--no-input` it is left running without
   the question. If the export reaches a non-downloadable terminal state (FAILED / CANCELED /
   EXPIRED / DOWNLOADED), print the status and exit 1.
4. Stream the file with a progress bar (stderr).

Local filenames are auto-generated when `--filename`/`-f` is omitted — see
`_auto_download_filename()` / `_auto_download_filename_by_id()` for the exact templates.

`cancel` asks for confirmation with the short variant of the
[Action confirmation flow](#action-confirmation-flow), as `activity backup/restore cancel` do.
`download --quiet` suppresses the progress bar as well as the success output.

---

### gws — GWS Workload Management

Manages Google Workspace SaaS backup Workloads, divided into five subcommand groups by service
type. They work as in [m365](#m365--m365-workload-management), with a domain in place of the tenant,
and have no verification concept either.

| Subcommand | Service Type | Identifier besides the name |
|--------|---------|---------|
| `mail` | Mail | Email |
| `calendar` | Calendar | Email |
| `contact` | Contact | Email |
| `drive` | Drive | Email |
| `shared-drive` | Shared Drive | — |

Two differences from M365: no scope has an `export` sub-app (GWS backups have no mailbox-export
operation), and `shared-drive`'s list/detail identifier column is "Backup User" (the account
currently used to back up the shared drive) instead of "Email".

---

### plan protection / retirement / tiering — Plan Management

Manages Protection Plans, Retirement Plans, and Tiering Plans. In search mode, `plan protection get`
looks through the plans of every category (machine, M365, GWS).

`plan retirement` is the source for the `--plan` parameter of `machine`/`m365 <scope>`/`gws
<scope> retire` and `change-plan` (on an already-retired Workload); `plan tiering` is the
source for `infra server change-plan`. `list --verbose` shows the plan IDs.

`plan protection get`'s detail view is a section-based text block (Backup Copy Policy /
Backup Policy / Backup Window / Custom Scopes & Schedules); the exact formatting rules for
retention text, the weekly Backup Window grid, and per-task workload-type/OS/scope labels
are defined next to the rendering code in `plan.py` / `_display.py`.

---

### activity — Activity Log Queries

Queries backup/restore activity records. `backup list` / `restore list` by default show only in-progress tasks (Ongoing); adding `--history` switches to showing completed historical records.

#### `synology-apm-cli activity backup list`

Values of one repeatable filter are combined with OR, different filters with AND. `--status` applies
to the records being listed, so a finished status (`failed`, `success`, ...) matches only with
`--history`. `restore list` has no namespace or workload sub-type filters (see
`RestoreActivityCollection.list()` in the SDK's `BEHAVIOR_REFERENCE.md`).

#### `synology-apm-cli activity backup get`

Search mode gets the latest entry of the workload with that name; `--id` is the Activity ID. The
detail body and its per-category fields are defined by `print_activity_detail()` (`_display.py`).

#### `synology-apm-cli activity restore list`

`--status ready_for_migrate` also lists sandboxes that are `sandbox_ready` (a sandbox is ready
for migration too); `sandbox_ready` can only be combined with `ready_for_migrate` (otherwise
exit code 1).

#### `synology-apm-cli activity backup cancel` / `activity restore cancel`

Exit code 1 if the activity is not found (or already completed); exit code 4 if the user
declines the confirmation prompt. For a sandbox, see
[Lifecycle and errors](#lifecycle-and-errors).

#### `synology-apm-cli activity restore get`

Same search/direct dispatch as `activity backup get`. Its detail body additionally shows
Restore Type / Version / Restore from / Destination / Destination path / Destination
hypervisor / Operator.

---

### infra — Infrastructure Information

Manages basic APM Management Server information, the backup server cluster, and remote storage devices.

`infra info` shows site identity, Management Center/Recovery Portal URLs, Primary/Secondary
Management Server health, site-wide storage statistics, and per-workload-type usage.

`infra server change-plan` applies or removes a Tiering Plan on a (DP-only) backup server;
exactly one of `--plan` or `--remove` is required. Follows the standard [action confirmation
flow](#action-confirmation-flow); `--remove` prints an extra warning paragraph about tiering
being stopped (ongoing operations continue; immutable-workload lock durations are adjusted).

---

### log — Backup Server Logs

Queries the system logs of a specified backup server; see `_run_log_list()`'s own docstring
(`log.py`) for the DP-only server requirement, shared by all four `log * list` commands.
`--verbose` adds the resolved server's raw `Server ID` and `Namespace` as trailing columns
(constant across every row, but useful for feeding into `--id`/direct-mode lookups elsewhere).

---

## Status and Color Conventions

### Status Icons

| Status | Icon | Color | Description |
|------|------|------|------|
| **Workload Backup Result** | | | |
| Success | `✓` | Green | The most recent backup succeeded |
| Failed | `✗` | Red | The most recent backup failed |
| Partial | `⚠` | Yellow | The most recent backup partially succeeded (including M365/GWS WARNING) |
| Canceled | `⊘` | Dim | The most recent backup was canceled |
| No Backups | `—` | Dim | Never backed up, or no backup status is available |
| Retired | `—` | Dim | Workload is under a Retirement Plan; new backups will no longer be created |
| Waiting for Backup | `⠸` (spinner) | Blue | Backup is queued, waiting to run |
| Backing up (n%) | `⠸` (spinner) | Blue | PC/PS/VM backup in progress (block level) |
| Backing up (n items) | `⠸` (spinner) | Blue | FS/M365/GWS backup in progress (file/item level; n = success + warning + error) |
| Deleting | `⟳` | Dim | Workload deletion is in progress (transient) |
| **Activity Status** (backup/restore activities, in addition to the result icons above) | | | |
| Preparing / Restoring | `⠸` | Blue | Restore activity in progress; `Restoring` shows `(n%)` or `(n items)` as `Backing up` does |
| Ready to migrate / Migrating | `⠸` | Blue | Restore activity: instant restore waiting for, or in, its migration |
| Manual migration required | `⚠` | Yellow | Restore activity: the VM has to be migrated manually |
| Canceling | `⊗` | Yellow | An in-progress backup/restore activity is being canceled |
| Ready | `●` | Blue | Restore activity: the sandbox is running and its console can be opened (`sandbox_ready`; see [Lifecycle and errors](#lifecycle-and-errors)) |
| **Version Status** (in addition to Success / Failed / Partial / Canceled above) | | | |
| Backing up | `⠸` | Blue | The backup producing this version is running |
| Paused | `‖` | Dim | The backup producing this version is paused |
| Delete Failed | — | Red | Deletion of this version failed |
| Deleting | — | Dim | This version is being deleted (no icon at version level) |
| **Copy / Tiering Status** | | | |
| Completed | — | Green | The copy finished |
| Waiting / Waiting for schedule / Copying | `⠸` | Blue | A copy is pending or running |
| Waiting for retry | `⠸` | Yellow | The copy failed and will be retried |
| Skipped | `⊘` | Yellow | The copy was skipped |
| Unable to perform | `✗` | Red | The copy cannot be performed |
| Not enabled | — | Dim | No copy is configured |
| **M365 Export Status** | | | |
| Ready to download | — | Green | The file can be downloaded |
| Preparing | — | Blue | The export is running |
| Expired / Warning | — | Yellow | The file has expired / APM reports a warning for the export |
| Failed | — | Red | The export failed |
| Downloaded / Canceled / Unknown | — | Dim | Already downloaded / canceled / status unknown |
| **Backup Server Status** | | | |
| Healthy | `●` | Green | Operating normally |
| Warning | `⚠` | Yellow | There is a warning that needs attention |
| Critical | `✗` | Red | A serious issue |
| Syncing... | `⟳` | Cyan | Joining the cluster |
| Disconnected | `○` | Dim | Disconnected, not initialized, or incompatible |
| **Remote Storage Status** | | | |
| Connected | `●` | Green | Connection normal |
| Authentication Failed | `✗` | Red | The storage refused the credentials |
| Disconnected | `○` | Dim | The storage cannot be reached |
| Unknown | `?` | Dim | Status unknown |
| Vault Not Mounted | `⚠` | Yellow | Vault not mounted |
| Vault Missing | `✗` | Red | Vault data corrupted or missing |
| Unmanaged Catalog | `⚠` | Yellow | Vault contains pre-existing catalogs not linked to any plan |
| **Backup Verification Status** | | | |
| Success | `✓` | Green | Backup verification succeeded |
| Failed | `✗` | Red | Backup verification failed |
| Partial | `⚠` | Yellow | Backup verification partially succeeded |
| Canceled | `⊘` | Dim | Backup verification was canceled |
| Verifying | `⠸` | Blue | Backup verification in progress |
| Waiting | `⠸` | Blue | Waiting for backup verification |
| Unable to perform | — | Dim | This workload does not support backup verification |
| Not enabled | — | Dim | Backup verification is not enabled |
| **Other** | | | |
| Locked | `🔒` | — | The version is locked |

The concrete raw-status → icon/color mapping for each row above lives in `_labels.py`'s
`*_DISPLAY` dicts — this table is the cross-cutting rendering *convention* new mappings must
follow (which icon/color means what across the whole CLI), not a duplicate of those dicts.

### Exit Codes

See `packages/synology-apm-cli/README.md`'s "Exit codes" section for the canonical table.

---

## Error Handling

### Error Message Format

Errors are printed to stderr; the exit code is returned to the shell (it is not printed):

```
✗ <Short description>
  <Detailed description or suggested action>     ← optional second line
```

An invalid value for an option that names enum members (`--status`, `--type`, `--level`,
`--video-card`, ...) is validated by the CLI itself, before any SDK call — `✗ Unsupported
--<option> value: <value> (available: <comma-separated valid values>)`, exit code `2`.
`--output` and `--save-password` are checked by Typer, with its own message and the same exit code.

A missing required input is a usage error, reported the same way as an unknown option: the
command's usage line and a message naming the input (`Missing NAME or --id.`, `Missing --plan.`,
`Specify --plan or --remove.`) on stderr, nothing on stdout, exit code `2`. A command group
invoked without a subcommand prints its help instead.

An invalid option value, or an invalid combination of options (such as `--id` with a name, or
`--plan` with `--remove`), is a usage error too: `✗ <message>` on stderr, exit code `2`, before
anything is requested from APM. What depends on the state of APM or of the saved profile exits `1`,
such as a name that does not exist, and so does a value that the SDK rejects: a
[sandbox setting](#synology-apm-cli-machine-sandbox-start),
`--delay` out of range, and `sandbox_ready` with another `--status`.

### SDK Exception → CLI Error Mapping

| SDK Exception | Exit Code | Output |
|---------------|-----------|---------|
| `AuthenticationError` | 2 | `✗ Authentication failed: <message>` |
| `OTPRequiredError` / `OTPIncorrectError` (outside `config set`) | 2 | `✗ Two-factor authentication is required and this profile has no valid trusted-device registration.` + the `config set` command to run |
| `NotManagementServerError` | 3 | `✗ <message>` |
| `BackupServerDisconnectedError` | 3 | `✗ Unable to perform this operation because the designated backup server is disconnected` |
| `ConnectionTimeoutError` | 3 | `✗ Connection timed out` + detail line with the SDK message |
| `ResourceNotFoundError` | 1 | `✗ <ResourceType> not found: <resource-id>` (falls back to the raw message when the resource type is unknown) |
| `InvalidOperationError` / `ResourceNotReadyError` / `PlanNameConflictError` / `PlanInUseError` / `DuplicateWorkloadError` / `RemoteStorageAuthenticationError` / `RemoteStorageConflictError` / `RemoteStorageEncryptionMismatchError` / `RemoteStorageInUseError` / `RemoteStorageUnmanagedCatalogError` | 1 | `✗ <message>` |
| `PermissionDeniedError` | 1 | `✗ Permission denied: <message>` |
| `NotSupportedError` | 5 | `✗ Not supported: <message>` |
| `APIError` (message starts with "SSL certificate verification failed") | 3 | `✗ SSL certificate verification failed` + hint suggesting `--no-verify-ssl` or skipping SSL verification in `config set` |
| `APIError` (message starts the way the SDK reports a connection failure, e.g. "Cannot connect to ", "The connection was refused") | 3 | `✗ <message>` |
| Any other `APMError` | 1 | `✗ API error: <message>` |

Additionally (non-`APMError` paths): a `ValueError` raised inside a command is printed as `✗ <message>` with exit 1; `KeyringUnavailableError` (OS keyring backend unavailable) is printed with exit 1; a declined confirmation prompt, or Ctrl+C at any question of a command that asks for confirmation, prints `Cancelled.` and exits 4; Ctrl+C at a prompt of another command (the password, the `config set` wizard) prints `Aborted.` and exits 1.

### Hints for Common Usage Issues

When connection settings can't be resolved (`missing_config_hint()` in `errors.py`), the
hint names the profile that was checked, points at the interactive wizard and the relevant
environment variables, and — when other profiles are already configured — lists them as a
faster fix:

```
✗ Connection settings not configured for profile 'default'

  Configured profiles found: prod
  Select one with --profile <name> or APM_PROFILE=<name>, or configure this one:

  Run first (interactive wizard):
    synology-apm-cli config set --profile default

  Or set environment variables:
    export APM_HOST=apm.corp.com
    export APM_USERNAME=admin
    export APM_PASSWORD=...
    export APM_NO_VERIFY_SSL=true   # only needed for self-signed certificates
```

The "Configured profiles found" block appears only when other profiles exist.
