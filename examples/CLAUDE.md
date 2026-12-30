# CLAUDE.md — APM Examples Development Guide

This file provides context for Claude Code when helping write scripts that use the APM Python SDK (`synology_apm.sdk`).

---

## Script Skeleton

Every script follows this shape: build the client with `make_client()` — which resolves
connection settings the same way `synology-apm-cli` and `synology-apm-mcp` do: an explicit
keyword argument (`make_client(host=..., profile=...)`, etc.) takes priority, then
`APM_HOST` / `APM_USERNAME` / `APM_PASSWORD` / `APM_NO_VERIFY_SSL` / `APM_PROFILE` environment
variables, then a profile configured via `synology-apm-cli config set`
(`~/.config/synology-apm/config.toml`) — and hand an async entry coroutine to `run_main()`.
Credentials: see the root `CLAUDE.md`'s "APM Test Environment". Run scripts via `uv run
--env-file .env python examples/<script>.py ...` to load `.env`; otherwise export real
environment variables directly, or configure a profile.

Every script also takes `add_profile_arg(parser)`'s standard `--profile` flag (same flag/help
text as `synology-apm-cli`/`synology-apm-mcp`) and threads `args.profile` through its `run()`
coroutine into `make_client(profile=...)`, so `--profile lab` overrides `APM_PROFILE` the same
way it does for the CLI and MCP server. Add it to every new script, even if the script has no
other reason to touch connection settings.

Start a new script from `examples/_template.py` rather than writing this shape from scratch.

> **Note:** `APMClient` takes a scheme-less `host[:port]` — the SDK prepends `https://`
> internally.

---

## Shared helpers (`_common.py`)

Example scripts must reuse `_common.py` instead of re-implementing boilerplate; read the file directly to see what's available. Add new helpers there rather than copying into individual scripts.

`list()` returns a single page of `(items, total)`; the default page size varies by collection. Use `paginate()` or the `collect_*` helpers from `_common.py` to retrieve all records.

---

## Scripts larger than one module

A script that outgrows one file keeps its docstring and `main()` in `examples/<script>.py` and
holds the rest in the package `examples/_<script>/`, so that the documented command stays the same.
`apm_import_export.py` is built this way; the docstring of `_apm_import_export/__init__.py` lists
its modules.

To import and export another kind of resource there, implement `ImportKind` (or `ItemKind`, when
each entry is applied on its own) from `kind.py` in a new module and add the class to `STAGES` in
`registry.py`, after the kinds whose resources it refers to. A third set of auto-backup rules is a
`Suite` for `auto_backup_rules.py`.

---

## Finding SDK Entry Points and Types

- For the access-path overview (`apm.machine.workloads`, `apm.activities.backup`, ...), see
  the **Collection Map** in `packages/synology-apm-sdk/src/synology_apm/sdk/BEHAVIOR_REFERENCE.md` —
  the authoritative list.
- For field names, method signatures, or enum values, look them up in the installed source
  rather than guessing — find the path, then use the Read tool on any `.py` file
  (`enums.py`, `models/*.py`, `collections/*.py`):

```bash
python -c "import synology_apm.sdk, os; print(os.path.dirname(synology_apm.sdk.__file__))"
```

---

## Script Design Guidelines

Read the existing scripts as concrete examples; the guidelines below describe the patterns they all follow.

### stdout / stderr discipline

Progress messages, status and summary lines, prompts, and dry-run output go to `stderr`. Only the data a script is documented to emit goes to `stdout`: its `-o table|csv|json` report, or a generated file such as `billing_report.py --dump-config-template`. This lets operators redirect output without losing visibility: `script -o csv > out.csv` shows progress in the terminal while capturing data cleanly.

### Output formats

Use `add_output_arg(parser)` from `_common.py` to add the standard `-o table|csv|json` flag. CSV columns must match table columns in the same order. JSON includes `null` for optional fields rather than omitting them. Table output uses dynamic column widths calculated from data.

### Confirmation before mutating state

Operations that trigger actions on the backend must support `--dry-run` and `--yes / -y`:

- `--dry-run` — display the planned scope and return 0 without executing anything.
- Without `--yes` — display the planned scope, then prompt for confirmation with `prompt_yes_no()` from `_common.py`.
- `--yes` — skip the prompt; intended for automated or scripted contexts.

### Per-item error handling

One item failing must not abort the batch. Wrap per-item work in `try/except APMError` and record the error against that item. Use `asyncio.gather(*tasks)` to collect all results regardless of individual failures. Report per-item errors in the final summary or output CSV.

### Concurrency

Use `asyncio.Semaphore` to bound concurrent API calls; pass the semaphore into each task and acquire it at the start of work. Expose a `--concurrency` flag so operators can tune throughput. A default of 3–5 is typical. For pipelines with distinct phases (e.g. start export then download), use separate semaphores for each phase.

### Progress feedback for long-running operations

Use the `Progress` dataclass from `_common.py` together with a 1-second ticker task to print live status to `stderr`. Clear the progress line (`progress.clear_progress()`) before printing a per-item status message so output is not garbled. Polling loops print each iteration's status and remaining time to `stderr`.

### Graceful interruption

Before starting tasks, register a SIGINT handler with `register_interrupt()` from `_common.py`, which converts Ctrl+C into an `asyncio.Event` rather than raising `KeyboardInterrupt`. On interrupt: stop starting new work, offer to cancel any in-progress remote jobs on the APM server, then drain all asyncio tasks to completion before the APM session closes. Always write the final report even when interrupted.

### CSV report as recovery checkpoint

Large batch operations should write a CSV report recording the outcome of every item. Where feasible, support `--resume <report.csv>` to retry items in a resumable state, merging carried rows from the previous run into the new report to preserve history.

---

## Unit Tests

Example scripts are unit-tested in `tests/unit/examples/` (one `test_<module>*.py` family per
script). Test layering:

- A script's module-level `_`-prefixed helpers are its **internal contract** and may be unit
  tested directly (the same precedent as the CLI's `cli/_display.py` public-named functions).
  A pure re-decomposition of a script is expected to update these tests.
- Every script must also have **`run()`-level behavior tests as the primary layer**: inject a
  fake client with `make_fake_apm()` + `patch_make_client()` from
  `tests/unit/examples/_fixtures.py`, then assert output formats (parse csv/json; match table
  label+value on the same line), exit codes, and per-item error resilience.
- `apm_import_export.py` is also pinned end to end: `test_apm_import_export_end_to_end.py` compares
  the exit code, output, files and SDK calls of whole runs with `import_export_golden/`. An intended
  change regenerates those files in the same commit, as the module's docstring says.
- The resource kinds of `apm_import_export.py` are tested through their interface, with the helpers of
  `tests/unit/examples/_import_export_kinds.py`.
- Build SDK model values with the `make_*` builders in `tests/unit/examples/_fixtures.py`
  rather than hand-constructing dataclasses; test data follows the placeholder table in
  `CONTRIBUTING.md`.
- Tests must not hit the network, sleep for real, or read the developer's real
  `~/.config/synology-apm/config.toml` — mock `_common.resolve_connection` directly (see
  `test_common.py`'s `make_client` tests) rather than exercising the real config-file/keyring
  lookup.

> **Note:** `tests/unit/examples/conftest.py` inserts `examples/` into `sys.path`, so test
> modules import scripts flat (`from backup_catchup import ...`); shared test helpers use the
> full package path (`from tests.unit.examples._fixtures import ...`).

---

## Pre-commit Checks

Every example change must pass all three before committing:

```bash
uv run pytest tests/unit/examples/ -q
uv run ruff check examples tests
uv run mypy examples/ tests/
```

`mypy` runs in strict mode (`pyproject.toml`), so generic types carry full type arguments (e.g. `dict[str, Any]`, not bare `dict`).

---

## Adding a New Script

- Add it to the appropriate category table in `examples/README.md`.
- Add its `tests/unit/examples/test_<module>.py` (see the root `CLAUDE.md`'s Post-change
  Checklist note on the shared coverage floor — `examples/` is included in it).
- Dependencies are limited to the public SDK API and the existing dev dependencies
  (`pyyaml`, `openpyxl`); do not introduce new third-party packages.
