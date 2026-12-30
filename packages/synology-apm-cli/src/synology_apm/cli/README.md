# APM CLI — Design Contract

> Corresponding product: Synology ActiveProtect Manager

**Purpose of this document**: A design contract for CLI implementers (human developers or AI
sessions) — command structure, development conventions, and the recipes for changing the CLI. It
is a guide for maintaining consistency, not a copy of `--help` output: exact option lists live in
each command's Typer decorators; exact display strings and table-column definitions live in the
code (`_labels.py`, `_columns.py`, `_display.py`, `_serializers.py`, `commands/*.py`).

---

## Table of Contents

- [Purpose and Design Principles](#purpose-and-design-principles)
- [Adding a New Command](#adding-a-new-command)
   - [Renaming or Moving a Command](#renaming-or-moving-a-command)
   - [Renaming or Changing an Option](#renaming-or-changing-an-option)
- [Package Structure](#package-structure)
- [Authentication Configuration](#authentication-configuration)
- [Global Options](#global-options)
- [Command Overview](#command-overview)

For output-format rendering, the per-command behavior contract, status/color conventions, and
error handling, see the companion [`COMMAND_REFERENCE.md`](COMMAND_REFERENCE.md) — read it
per-command as needed, not cover to cover.

---

## Purpose and Design Principles

### Purpose

See the root `CLAUDE.md`'s Project Background for what `synology-apm-cli` is. For implementers: the
CLI reaches APM solely through the SDK and never calls the REST API directly.

### Design Principles

- **Domain-oriented command structure**: `synology-apm-cli machine` manages device backups, `synology-apm-cli saas` shows the SaaS application overview, `synology-apm-cli m365` manages M365 backups — aligned with the SDK's `apm.machine` / `apm.m365` object model
- **Resource-oriented addressing**: every resource-addressed command accepts either a positional `<NAME>` (search) or `--id` (+ `--namespace` for workloads) for direct lookup — see [Search / Direct mode](COMMAND_REFERENCE.md#search--direct-mode)
- **Progressive disclosure**: the most commonly used fields are shown by default; `--verbose` shows full information
- **Scriptable**: `--output json` outputs JSON for use with jq; the exit code reflects success/failure (see [Exit Codes](COMMAND_REFERENCE.md#exit-codes))
- **Friendly terminal UX**: Rich colorized output, progress bars, clear error messages
- **Consistency**: options with the same semantics keep the same name across all commands (`--output`, `--since`)

### Development Conventions

When adding or modifying commands, follow the conventions of existing commands (actual signatures and details are in each module's docstrings and existing command examples):

- **Error handling / session setup**: SDK calls run inside `async with apm_session(ctx) as apm:` (`synology_apm.cli._helpers`), which stacks `apm_error_handler()` → optional `api_spinner` → `get_client()` in one context manager. List commands pass `spinner="Fetching ..."`; destructive commands pass `abortable=True` so a declined confirmation exits cleanly with `EXIT_CANCEL`. Do not hand-nest them in commands.
- **Output dispatch**: non-table output is dispatched via `dispatch_list_output()` / `dispatch_output()` (`synology_apm.cli.output`); returning `True` ends early. Only `output.py` writes data, always to the process's standard output, whatever is displayed on the terminal meanwhile: while a spinner runs, `sys.stdout` is an object of Rich's that writes to stderr. Do not use `sys.stdout` or `print()` in a command.
- **Spinner**: `api_spinner(message)` (`synology_apm.cli._spinner`) is the only spinner. What needs the terminal for itself while one can be displayed runs inside `without_spinner()`, as the output functions and `_prompt.py` do.
- **Listings**: the columns of a list command are declared once, in `synology_apm.cli._columns`, as a sequence of `Column` (`_render.py`). A column holds its header, the getter of its cell, Rich's column options, whether it needs `--verbose`, and its CSV key with the getter of the raw value. `build_table()` makes the table from the sequence and `csv_row_function()` the `*_to_csv_row` function. A key that no column of the table corresponds to, or that comes at another place, is a column with `None` as its header. A column that a command shows only sometimes is taken out with `without()`.
- **Detail views**: the `Label: value` lines of a `get` command are a sequence of `Field` (`_render.py`): the label, the getter of the value, and when the line is shown. `print_fields()` prints one or more blocks of them. A view whose lines depend on each other (a status with a line of details below it, a value that takes several lines) prints those by hand.
- **Workload resolution and argument validation**: when the search (`<NAME>`) and direct (`--id` / `--namespace`) modes are mutually exclusive, use `validate_*()` from `synology_apm.cli._validate` along with `WorkloadRef.resolve_machine()` / `.resolve_m365()` / `.resolve_gws()` — do not hand-roll the dispatch (see their docstrings for the resolution details). Any value the CLI auto-fills on the user's behalf (the M365 tenant when `--tenant-id` is omitted; the GWS domain when `--domain` is omitted; the version when `--id`/`--version-id` is omitted) must be reported back to the user via `print_resolved_saas_tenant()` (pass `label="domain"` for GWS) / `print_resolved_version()`.
- **Plan resolution (`--plan`)**: any `--plan <id or name>` option is resolved via the shared `_resolve_plan()` helper in `synology_apm.cli._validate` (see its docstring for the id-vs-name dispatch) — do not reimplement this inline. Which plan type it targets follows the operation, not user input: always a Retirement Plan for `retire` (retiring a workload always assigns one, regardless of its current state), the resolved workload's current state for `change-plan`, and the command's `--retired` flag for list filters. The repeatable `--plan` filter on `machine list` / `m365 <scope> list` / `gws <scope> list` maps the same helper over every value via `_resolve_plans()`. **Exception**: `infra server change-plan --plan` resolves against Tiering Plans through the separate `_resolve_tiering_plan()` helper, not `_resolve_plan()` — always use the domain-appropriate helper.
- **Stderr**: always use `err_console` (`synology_apm.cli.errors`); do not create a separate `Console(stderr=True)`. A command's own argument error is reported with `fail(message, code=EXIT_USAGE)` (`✗ message`, exit 2), any other failure with `fail(message)` (exit 1); `message` is Rich markup, see the next rule.
- **Escaping**: Rich reads `[...]` in printed text as styling, so every value from the API, the config file or the command line goes through `esc()` (`synology_apm.cli._console`), or `cell()` (`synology_apm.cli.output`) when it can be missing, at the place where it enters markup: an f-string given to `console.print()`, a table cell, an argument of `fail()`. Text the CLI styles itself is annotated `Markup`: a `fmt_*` function returning `Markup` is used as it is, one returning `str` is escaped by its caller. A `Column` or `Field` escapes what its `text` getter returns, and takes what its `markup` getter returns as it is. Escape a value last: changing the case of escaped text, taking a part of it or giving it a width in a format can break the escape; pad markup with `pad()`. Questions, `typer.echo()` and `ctx.fail()` print text as it is: do not escape for them, but pass a value from the API or the command line through `printable()`, which only shows control characters as escapes. Create consoles with `make_console()` only. `tests/unit/cli/test_markup_convention.py` checks these places and annotations, and `test_literal_values.py` runs every command with values that look like markup.
- **Missing required arguments**: declare as `Optional` at the Typer layer; the function checks for `None` through `validate_*()` / `require_input()` (`synology_apm.cli._validate`), or calls `ctx.fail(message)` for a condition specific to the command. The resulting usage error goes to stderr with exit code 2, and its message names the missing input (`Missing NAME or --id.`). Call `ctx.fail()` rather than raising `click.UsageError`: Typer may carry its own copy of Click, and it handles only that copy's exceptions.
- **Global connection options that feed `resolve_connection()`'s priority cascade** (`--host`/`--username`/`--password`/`--profile`/`--no-verify-ssl`): declare with a `None` default, never a concrete value. `None` means "not given" and lets the environment variable or config file take effect; a concrete default (e.g. `False`) would count as given and always win over them.
- **Reading a global option**: the root callback puts the parsed global options into one frozen `AppContext` (`synology_apm.cli._context`) in `ctx.obj`. Commands and helpers read them with `app_context(ctx)`, or take the `AppContext` as a parameter; no module keeps a copy.
- **Asking the user**: every question goes through `synology_apm.cli._prompt`, whose docstrings define what happens on Ctrl+C, with `--no-input` and while a spinner runs. `confirm()` / `prompt()` take the arguments of `typer.confirm()` / `typer.prompt()` after the `AppContext`, and their caller handles `--no-input` before it asks. A question that `--yes` skips is asked with `confirm_action()`, or `confirm_overwrite()` (`synology_apm.cli._helpers`) for an existing file; both end the command with `--no-input`. `confirm_or_no()` takes every answer but yes, the end of the input, and `--no-input` as no. Questions are asked on stdout, except where stdout must hold only the command's output (`get_client()`'s password, `machine sandbox start`): pass `err=True` there. `tests/unit/cli/test_prompt_convention.py` checks that no other module asks, and that a confirmation to go on is asked with `confirm_action()`.
- **Command groups load on demand**: `main.py` registers each top-level group with `add_lazy_group(app, name, help=...)` (`synology_apm.cli._lazy`), which imports `commands/<name>.py` and takes its `app` when a command of the group is needed. The group's help text is in that registration. `main.py` and what it imports stay free of the SDK and the command modules, so that `--help` needs neither (`tests/unit/cli/test_lazy.py`).
- **Shared option constants**: an option or argument that more than one command declares with the same name, flags, default and help text is declared once in `synology_apm.cli._options` and referenced as the parameter default (e.g. `limit: int = LIMIT_OPTION`, `quiet: bool = QUIET_OPTION`); `--since`/`--until` values are parsed with `parse_time_range(since, until)` from `synology_apm.cli._validate`. Only declare an option inline when its default or help text genuinely differs.
- **Destructive operations** (`retire`, overwrite-style `change-plan`): require interactive confirmation unless `--yes` is given, and refuse to run with `--no-input` alone; their summary is printed even with `--yes`.
- **Lookups in a listing**: to find an item the SDK has no `get()` for, use `find_item()` (`synology_apm.cli._paging`), which reads pages until the item is found, so that "not found" means it is on none of them. Do not search a single `list()` result.
- **Enum display text**: all enum → display-string mapping tables live in `_labels.py` (e.g. `_SERVER_STATUS_DISPLAY`, `_FILE_SERVER_TYPE_DISPLAY`, `_RESTORE_TYPE_DISPLAY`); command modules import and use them — they do not define their own. Most tables have a public `fmt_*` wrapper in `_display.py` (e.g. `fmt_server_status`, `fmt_export_status`) that owns the fallback for unmapped values: call the wrapper where there is one. `test_display.py` finds every table there and checks that it covers its enum. Display maps must always contain final display strings — no intermediate empty-string sentinels requiring call-site post-processing.
- **Counts in text**: a printed count with its noun goes through `fmt_count()` (`_display.py`), which makes the noun agree in number (`1 version`, `2 versions`).
- **Datetime precision**: use `fmt_datetime()` for table/text output and `fmt_datetime_iso()` / `to_local_iso()` for JSON/CSV — see [`COMMAND_REFERENCE.md`'s Output Formats](COMMAND_REFERENCE.md#output-formats) for the resulting precision/format per mode. **Exception**: schedule time-of-day fields (`schedule.start_time`, `daily_check_time`) are always `HH:MM` (no seconds, no timezone) in every output format, since APM schedules only support minute granularity.
- **External non-SDK dependencies** (e.g. the OS keyring): wrap calls in a narrow `try/except` for the SDK's `KeyringUnavailableError` and pass it to `handle_keyring_error()` (`errors.py`); it is not an `APMError`, so `apm_error_handler()` re-raises it.
- **Two-factor authentication (TOTP)**: `config set` (`commands/config.py`) is the *only* place this CLI ever handles a two-factor code: `_verify_connection_and_register_device()` registers a trusted device and saves its `device_id` in the profile. Every other command's `get_client()` (`_helpers.py`) only supplies that `device_id`, and ends with a "run `config set`" message when APM asks for a code. Do not add interactive OTP handling anywhere else; there is deliberately no `--otp-code` global flag.
- **Shared workload commands**: `machine`, `m365` and `gws` have the same commands on one workload. `backup`, `cancel`, `retire`, `change-plan` and `version get` / `lock` / `unlock` are declared and implemented once, in `commands/_workload.py`; `get` and `version list` have their body there and are declared per category, because their options differ. What differs between categories is data in a `WorkloadKind`: help texts, the SDK collection, how a workload is resolved, its type label, and the scope option (`--tenant-id` / `--domain`; `machine` has none). A shared command takes the scope option's value as `scope`; `workload_command()` gives the parameter its name and declaration on the command line. `commands/_saas_workload.py` builds the kinds of `m365` and `gws` from a `SaasCategory` and a `SaasService` and adds their `list`; `machine list` has its own filters, columns and implementation. Express a new difference as a field of the description, not as a test for the category in a shared command. See [`COMMAND_REFERENCE.md`'s Action confirmation flow](COMMAND_REFERENCE.md#action-confirmation-flow) for the confirmation output.

### Flag Arity Reference

Two flag families are deliberately reused across many commands with more than one meaning
or arity. Both are correctly-applied conventions, not inconsistencies — read the specific
command's `--help` when in doubt.

**`--namespace`** — arity depends on context:

| Context | Arity | Notes |
|---|---|---|
| List-filter — `machine`/`m365`/`gws list --namespace`, `activity backup list --namespace` | Repeatable (`list[str] \| None`) | Mirrors the underlying SDK method's own arity: `MachineWorkloadCollection.list()` / `M365WorkloadCollection.list()` / `GWSWorkloadCollection.list()` / `BackupActivityCollection.list()` all take `list[str] \| None` (OR logic) |
| Direct-mode companion to `--id`/`--workload-id` — `get`/`backup`/`cancel`/`retire`/`change-plan`/`version *`/`export *` on `machine`/`m365`/`gws`; `machine sandbox resources`/`start` | Scalar (`str \| None`) | A workload always has exactly one namespace; never co-occurs with the list-filter usage above in the same command |
| `log * list --id` | No `--namespace` at all | `--id` there names a *server* ID (a different resource than workload commands' `--id`) — a server's own namespace has no bearing on which server owns its logs |

**`--id`** — always names the current command's headline resource, with a resource-specific
companion flag used only when a second resource needs addressing in the same invocation:

| Commands | `--id` names | Companion flag |
|---|---|---|
| Workload `get`/`backup`/`cancel`/`retire`/`change-plan`; `plan */get`; `infra server/storage/hypervisor get`; `activity */get/cancel`; `log */list` | That command's one resource (workload, plan, server, storage, hypervisor, activity, or log server) | — |
| `version get`/`lock`/`unlock`; `export cancel` | The version/activity (the headline resource) | `--workload-id` names the owning workload |
| `machine sandbox screenshot`/`connect`/`vnc` | The sandbox's restore activity — see [Addressing](COMMAND_REFERENCE.md#addressing) | — |
| `machine sandbox resources`/`start` | Not used — see [Addressing](COMMAND_REFERENCE.md#addressing) | `--workload-id` names the workload; `--version-id` the backup version |
| `version list`; `export list` | Not used — lists every version/export of one workload, so there's no single one for `--id` to address | `--workload-id` names the workload |
| `export download`, `--id` given (direct-download mode) | The activity | `--workload-id` names the owning workload; `--version-id` is accepted but ignored in this mode |
| `export download`, `--id` omitted (auto-start mode) | Not used — providing it switches to direct-download mode above | `--workload-id` (workload) + `--version-id` (a *third* distinct meaning: the backup version to export from) |

### Serialization Convention

When a resource needs no CLI-specific transform before output, command modules call the SDK
model's `to_dict()` directly (or pass the unbound method, e.g. `Hypervisor.to_dict`, as a
`dispatch_output`/`dispatch_list_output` callback) — do not add a zero-transform wrapper to
`_serializers.py` just to route through it. When CLI-specific work *is* needed (local-time
conversion, field renaming/flattening such as `plan_name`/`plan_id`, computed labels such as
`schedule_label`/`info_label`), add a named function in `_serializers.py` (e.g.
`workload_to_dict`, `protection_plan_to_dict`) and have command modules import and call it.
The `*_to_csv_row` functions are made from the columns in `_columns.py`.
Command modules must not define their own `*_to_dict` / `*_to_csv_row` helpers (auditable via
`grep -r "def .*_to_dict" commands/` — expected empty). Do not call `print_json()` or
`dataclasses.asdict()` directly on an SDK model.

`_serializers.py`'s `*_to_dict` functions are built on `_dict_function()`, which takes what the CLI changes in
`obj.to_dict()`: the getters of the values it replaces or adds, by key, and the keys it removes (a
renamed key is removed and added). Never reconstruct the full dict field by field, since that
silently drops any field added to the SDK model later.

### Technology Choices

| Package | Purpose |
|------|------|
| **Typer** | CLI framework; type hints auto-generate parameters and `--help` |
| **Rich** | Colorized tables, progress bars, spinners |
| **PyYAML** | `--output yaml` |
| **synology-apm-sdk** | The sole dependency for APM operations; does not call the REST API directly |

---

## Adding a New Command

1. Implement it in `commands/<module>` — SDK calls only, never raw HTTP (see "Development Conventions" above). A new top-level group is a new module with an `app`, registered in `main.py` with `add_lazy_group()`.
2. Add a command-level unit test in `tests/unit/cli/commands/` (SDK wiring, exit codes, output dispatch — see `tests/CLAUDE.md` for the assertion conventions).
3. Update this README's [Command Overview](#command-overview) and `COMMAND_REFERENCE.md`'s [Detailed Command Specifications](COMMAND_REFERENCE.md#detailed-command-specifications) if the command surface changed.
4. Update `packages/synology-apm-cli/README.md` example blocks if user-facing usage changed.
5. Add the command to `COVERED` in `tests/compat/cli_output.py`, or to `ACTIONS` in `tests/compat/cli_actions.py` if it performs an action, and record the snapshots — see `tests/CLAUDE.md`'s "Public surface guard".
6. Consider a matching invocation in `tests/smoke/cli/phases/_<domain>.py`.
7. Run `make test`.

### Renaming or Moving a Command

- Command path changed (e.g. `synology-apm-cli infra backup-server` → `synology-apm-cli infra server`): update its `invoke_cli(...)` / `runner.invoke(app, [...])` paths in the tests and its key in `tests/compat/`, and this README's Command Overview and `COMMAND_REFERENCE.md`'s Detailed Command Specifications.
- Command moved to a different module (e.g. `backup_server.py` → `infra.py`): update every `patch("synology_apm.cli.commands.<old_module>....")` target in its tests to the new module path.
- Either case: update `packages/synology-apm-cli/README.md` example blocks if the change is user-facing, record the compat snapshots again (`tests/CLAUDE.md`, "Public surface guard"), and run `make test`.

### Renaming or Changing an Option

Applies when a flag's name or arity changes (e.g. `--id` → `--workload-id`, or a scalar
option becoming repeatable) — distinct from the command-level renames above:

- Update the command's own help text/examples (docstring and `--help` output).
- Update this README's Command Overview and `COMMAND_REFERENCE.md`'s Detailed Command
  Specifications, and `packages/synology-apm-cli/README.md`'s example blocks.
- Update the literal flag strings in every `invoke_cli(...)` / `runner.invoke(app, [...])` test
  call and `tests/compat/` entry that exercises the old flag, and record the compat snapshots again.
- Update the matching invocation in `tests/smoke/cli/phases/_<domain>.py`, if one exists —
  `make test` does not run the smoke suite (a separate `make smoke-test` target), so a clean
  `make test` will not catch a stale flag string there.
- Run `make test`.

---

## Package Structure

Each `commands/<name>.py` file implements the `synology-apm-cli <name> ...` top-level command
group named for the file; only files spanning multiple subcommand groups or with a
non-command role are annotated below.

Keep this tree in sync when a source file is added, renamed, or removed under
`synology_apm/cli/` — add an inline comment only when the file doesn't follow the naming
convention above.

```
synology_apm/cli/
├── __init__.py
├── main.py              # Typer app root entry point; registers every command group with its help text
├── output.py            # Formatted output (table/json/yaml/csv); shared console instance
├── _console.py          # make_console(); Markup, esc(), printable() and pad(), the escaping of values in text
├── errors.py            # SDK Exception → CLI error message mapping; err_console, fail()
├── _async.py            # asyncio.run() wrapper (Typer has no native async support)
├── _context.py          # AppContext: the parsed global options; app_context(ctx)
├── _helpers.py          # get_client(), apm_session(), poll_until() / PollResult, wait_for_interrupt(), abort_on_interrupt(), confirm_overwrite()
├── _labels.py           # Every enum → display-string table
├── _lazy.py             # add_lazy_group(): a command group whose module is imported when it is used
├── _options.py          # Shared typer.Option / typer.Argument constants (*_OPTION / *_ARGUMENT)
├── _display.py          # Formatting functions (fmt_*), the activity / version / workload detail views, list footer, activity log table
├── _render.py           # Column / Field: declared tables and detail views; build_table(), csv_row_function(), print_fields()
├── _columns.py          # The columns of every listing, and its `*_to_csv_row` function made from them
├── _prompt.py           # The only place that asks the user
├── _paging.py           # iter_pages() / find_item(): reading a listing page by page, for --page-all and lookups
├── _spinner.py          # api_spinner(), the spinner shown during API calls; without_spinner() takes it off the terminal
├── _serializers.py      # Model → dict functions (`*_to_dict`) of the resources whose JSON/YAML output differs from the SDK's to_dict()
├── _validate.py         # What commands do with their arguments: checks, enum and time parsing, resolving a workload, plan, tenant or version; print_resolved_*
└── commands/
    ├── __init__.py
    ├── _actions.py      # Activity cancel body (activity.py)
    ├── _workload.py     # WorkloadKind; the commands on one workload shared by machine / m365 / gws
    ├── _saas_workload.py  # SaasCategory / SaasService; make_service_app(), the sub-app of each m365 and gws service
    ├── config.py
    ├── machine.py
    ├── machine_sandbox.py  # synology-apm-cli machine sandbox ...; registered by machine.py
    ├── saas.py
    ├── m365.py          # The M365 SaasCategory and its services
    ├── m365_export.py   # Shared M365 export infrastructure (_TENANT_ID_OPTION, _make_export_app, etc.); consumed by m365.py
    ├── gws.py           # The GWS SaasCategory and its services
    ├── plan.py          # synology-apm-cli plan protection / synology-apm-cli plan retirement / synology-apm-cli plan tiering
    ├── activity.py
    ├── infra.py         # synology-apm-cli infra info / server / storage / hypervisor
    └── log.py           # synology-apm-cli log activity|drive|connection|system list
```

---

## Authentication Configuration

Connection settings are resolved by `synology_apm.sdk.resolve_connection()`. See
`packages/synology-apm-cli/README.md`'s "Authentication" section for the full flag/env-var list,
the priority order and the plaintext-vs-keyring tradeoff, and [`COMMAND_REFERENCE.md`'s config —
Configuration Management](COMMAND_REFERENCE.md#config--configuration-management) for what
`config set` stores where.

> **Note:** The config directory follows the XDG Base Directory Specification:
> `$XDG_CONFIG_HOME/synology-apm` when set to a non-empty absolute path, otherwise
> `~/.config/synology-apm` (the default shown throughout this document).

### Configuration File Format

```toml
# ~/.config/synology-apm/config.toml

[default]
host     = "apm.corp.com"
username = "admin"
# password = "..." and password_storage = "plaintext" when the password is kept here

[lab]
host     = "apm2.corp.com:10443"
username = "admin"
password_storage = "keyring"   # password itself lives in the OS keyring, not this file
device_id = "8nC0nhJjgi..."    # trusted-device token, registered by `config set`
```

---

## Global Options

`--host`, `--username`/`-u`, `--password`/`-p`, `--profile`, `--no-verify-ssl`, `--no-input`,
`--debug`, `--help`/`-h`. Their behavior, priority order and examples are in
`packages/synology-apm-cli/README.md`'s "Authentication" and "Debugging" sections.

The following options are **per-command**, not global — they are declared only on the commands that support them, but keep the same name, short flag, and semantics everywhere they appear. Run `synology-apm-cli <command> --help` to see exactly which options a given command accepts.

| Option | Short | Where | Description |
|------|--------|------|------|
| `--output` | `-o` | list / get / info commands, `machine sandbox resources` / `start` | Output format: `table` (default), `json`, `yaml`; list commands also support `csv` |
| `--verbose` | `-v` | list commands (and select others) | Show additional columns / fields |
| `--quiet` | `-q` | action commands (backup / cancel / retire / change-plan / lock / unlock / ...) | Suppress success messages (suitable for scripts) |
| `--yes` | `-y` | destructive commands | Skip the confirmation prompt (see [Action confirmation flow](COMMAND_REFERENCE.md#action-confirmation-flow)) |

---

## Command Overview

This tree shows command **structure** only — the group hierarchy and each command's
addressing mode. Filters and other options are in `synology-apm-cli <command> --help`.

```
synology-apm-cli
├── config
│   ├── set       Configure connection settings (interactive wizard)
│   ├── show      Show current configuration
│   └── clear     Clear configuration
│
├── machine                                 # Device Workloads (PC / Physical Server / VM / File Server)
│   ├── list         List device Workloads
│   ├── get          <NAME> | --id + --namespace          View Workload details
│   ├── backup       <NAME> | --id + --namespace          Trigger a manual backup
│   ├── cancel       <NAME> | --id + --namespace          Cancel an in-progress backup
│   ├── retire       <NAME> | --id + --namespace  --plan <PLAN>   Retire a Workload (irreversible)
│   ├── change-plan  <NAME> | --id + --namespace  --plan <PLAN>   Change the assigned Protection/Retirement Plan
│   ├── version
│   │   ├── list    List backup version history
│   │   ├── get     [--id <VERSION_ID>]   Version + activity detail (omit --id for the latest)
│   │   ├── lock    --id <VERSION_ID>     Lock a version (protects it from retention deletion)
│   │   └── unlock  --id <VERSION_ID>     Unlock a version
│   └── sandbox                             # PS / VM recovery drill on the built-in hypervisor
│       ├── resources  <NAME> | --workload-id + --namespace  [--version-id]   Allowed settings per location
│       ├── start      <NAME> | --workload-id + --namespace  [--version-id] [setting overrides]   Start a sandbox
│       ├── screenshot <NAME> | --id <ACTIVITY_ID>  -f <FILE> [--press KEY]   Save the screen as PNG
│       ├── connect    <NAME> | --id <ACTIVITY_ID>   Print a single-use web console URL
│       └── vnc        <NAME> | --id <ACTIVITY_ID>   Relay local VNC clients until Ctrl+C
│
├── saas                                    # SaaS Application Overview (M365 / GWS)
│   └── list         List all connected SaaS applications
│
├── m365                                    # Microsoft 365 Workload Management, grouped by service type:
│   │                                       #   exchange / onedrive / chat / group / sharepoint / teams
│   └── <scope>      # Each scope has the same subcommand set as `machine`, plus:
│       └── export   # exchange / group only — Mailbox PST export
│           ├── list      List export tasks for a Workload
│           ├── cancel    --id <ACTIVITY_ID>   Cancel an in-progress export
│           └── download  [--id <ACTIVITY_ID>]   Start a new export and download it (no --id), or download an existing one
│
├── gws                                      # Google Workspace Workload Management, grouped by service type:
│   │                                       #   mail / calendar / contact / drive / shared-drive
│   └── <scope>      # Each scope has the same subcommand set as `machine` (no `export`)
│
├── plan                                    # Protection, Retirement, and Tiering Plan Management
│   ├── protection   list / get    Backup protection plans
│   ├── retirement   list / get    Retirement plans (used by machine/m365/gws `retire`)
│   └── tiering      list / get    Tiering plans (applied to backup servers)
│
├── activity
│   ├── backup    list / get / cancel    Backup activity records
│   └── restore   list / get / cancel    Restore activity records
│
├── infra                                   # Infrastructure Information
│   ├── info         Management Server info + cluster storage statistics
│   ├── server       list / get / change-plan   Backup servers; change-plan applies/removes a Tiering Plan
│   ├── storage      list / get                 Remote storage devices (External Vault)
│   └── hypervisor   list / get                 Hypervisor Inventory servers
│
└── log                                      # Backup server logs (DP servers only)
    ├── activity     list   Activity logs (protection / system / data_access)
    ├── drive        list   Drive information logs
    ├── connection   list   Connection logs
    └── system       list   Advanced system logs
```

The `m365` and `gws` scopes share one command implementation (`commands/_saas_workload.py`); see `COMMAND_REFERENCE.md`'s
[m365 — M365 Workload Management](COMMAND_REFERENCE.md#m365--m365-workload-management) for the per-scope
differences (identifier field, which scopes support `export`).

### Known Gaps

SDK capabilities with no CLI command:

- **Plan CRUD** — `plan protection/retirement/tiering` are list/get only; the SDK also
  supports create/update/delete for all three plan types (plus per-domain create/update
  for Machine/M365/GWS Protection Plans), with no CLI command surfacing any of it.
- **Workload delete** — only `retire` is exposed for Machine/M365/GWS workloads; the SDK's
  `.delete()` methods have no CLI command.
- **File Server registration** — `machine.workloads.add_file_server()` /
  `.update_file_server()` have no CLI command; File Server workloads can be listed/backed
  up/retired via `machine`, but not registered or reconfigured.
- **Backup-verification video retrieval** — `machine.workloads.get_verification_video_url()`
  has no CLI command.
- **Remote Storage add/update/delete** — `infra storage` is list/get only; the SDK also
  supports registering, updating, and removing an external vault.
- **M365/GWS Auto Backup Rules** — `apm.m365.auto_backup_rules` / `apm.gws.auto_backup_rules`
  (list/create/update/delete/update_collab_settings, plus
  `update_protected_account_types` for GWS) have no CLI command group.
