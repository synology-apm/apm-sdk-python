# CLAUDE.md — Testing Standards

This file provides testing conventions for Claude Code when writing or reviewing tests under `tests/`. It is the detailed companion to the root `CLAUDE.md`'s Post-change Checklist.

One theme recurs throughout: an assertion must be capable of failing on a real defect, not just
raise the coverage percentage (see root `CLAUDE.md`'s Post-change Checklist note on the shared
coverage floor).

---

## Test scope: behavior vs. implementation

Tests must verify **observable behavior**, not internal implementation. The rule of thumb: a pure internal refactor that does not change public behavior or API contracts must not break any test.

| What to test | How |
|---|---|
| SDK → REST API request contract (URL, method, body, params, headers) | `aiointercept` URL interception; or `patch.object(session, "get/post")` + `call_args` inspection |
| API response → SDK model field parsing | Provide a complete raw API response fixture; assert model attribute values |
| Error handling | Provide an error response; assert the exception type and attributes (e.g. `.resource_id`) |
| Observable side effects | e.g. verify the logout endpoint was called after disconnect: `assert ("GET", URL(logout_url)) in m.requests` |

Do not test: `_private` **symbols** (leading-underscore functions, constants, attributes), internal call counts or arguments between methods of the same object, or private state fields. This applies to the SDK, the CLI, and the MCP server.

> **Note:** a private function may be tested directly, as a narrow exception, when it
> encapsulates non-trivial, branch-heavy pure logic that is impractical to exercise
> exhaustively through its public caller alone (e.g. `cli/commands/config.py`'s
> `_resolve_password_decision` and `_verify_connection_and_register_device`) — provided at
> least one test also exercises it through its public caller, to confirm the wiring itself
> (right function called, right arguments) rather than only the private function's own logic
> in isolation.

> **Note:** isinstance-only assertions are acceptable solely for facade property wiring tests
> (e.g. asserting `client.machine` returns `MachineCollection`) — there the returned collection
> type is the property's entire contract. Everywhere else, isinstance is not a meaningful
> assertion on its own.

> **Note:** When a test's own fake constructs and raises the exception, re-asserting the
> exception's fields is tautological and not required — the `assert_resource_error` rule below
> applies to exceptions raised by SDK code paths, not to pass-through fakes.

> **Note:** A leading underscore on a *module* marks it as not-for-end-users, not as
> untestable — the **public-named** functions inside these shared modules are that layer's
> internal contract and should have direct unit tests. The `_`-prefixed display dicts
> themselves are tested only two ways: through their public `fmt_*` wrapper, and via
> set-equality enum-exhaustiveness checks in `test_display.py`.

| Layer | Module | Public contract | Test file |
|---|---|---|---|
| CLI | `cli/_display.py` | `fmt_*` | `test_display.py` |
| CLI | `cli/_labels.py` | every label table covers its enum | `test_display.py` |
| CLI | `cli/_render.py` | `Column` / `Field`, `build_table`, `csv_row_function`, `without`, `field_rows` / `print_rows` / `print_fields` | `test_render.py` |
| CLI | `cli/_columns.py` | `*_to_csv_row` | `test_serializers.py` |
| CLI | `cli/_serializers.py` | `*_to_dict` | `test_serializers.py` |
| CLI | `cli/_prompt.py` | `confirm` / `prompt` / `confirm_action` / `confirm_overwrite` / `confirm_or_no` | `test_prompt.py` |
| CLI | `cli/output.py` | output dispatch, `print_*`, `cell` | `test_output.py` |
| CLI | `cli/errors.py` | `handle_apm_error`, `apm_error_handler`, `missing_config_hint` | `test_errors.py` |
| CLI | `cli/_helpers.py` | `get_client`, `poll_until`, `wait_for_interrupt`, `abort_on_interrupt` | `test_helpers.py` |
| CLI | `cli/_paging.py` | `iter_pages`, `find_item` | `test_paging.py` |
| CLI | `cli/_lazy.py` | `add_lazy_group` | `test_lazy.py` |
| CLI | `cli/_validate.py` | validators | `test_arg_validation.py` |
| MCP | `mcp/_helpers.py` | `list_result` / `get_result`, `is_given`, `parse_dt_optional`, `to_enum_list`, `coerce_json_encoded_list`, `map_bounded`, `resolve_*`, `unknown_owner_named` (through the tools, in `test_tool_errors.py`) | `test_helpers.py` |
| MCP | `mcp/_security.py` | `mode_allows`, `audit_log`, `audit_params`, `run_audited_tool`, `confirm_or_preview`, `destructive_tool` | `test_security.py` |
| MCP | `mcp/_enums.py` | the accepted enum values against the SDK's | `test_enums.py` |
| MCP | `mcp/_errors.py` | `sdk_error_to_dict`, `invalid_argument_from` | `test_errors.py` |
| MCP | `mcp/_models.py` | the input models, `changes_of` | `test_models.py` |
| MCP | `mcp/_requests.py` | `overlay`, the request converters | `test_requests.py` |
| MCP | `mcp/_workloads.py` | `key_of`, `fetch_workload` | `test_workloads.py` |
| MCP | `mcp/_registrar.py` | `ToolRegistrar` | `test_registrar.py` |
| MCP | `mcp/_config.py` | `resolve_mode`, `load_credentials`, `resolve_startup_state` | `test_config.py` |
| MCP | `mcp/_server.py` | `create_server`, `build_lifespan` (through which `mcp/_connection.py` is tested) | `test_server.py` |
| SDK | `sdk/models/_base.py` | `to_dict()` of a `_Model` subclass | `models/test_base.py` |
| SDK | `sdk/_transport/` | the session: login, requests, errors, downloads | `test_http*.py` |
| SDK | `sdk/_codec.py` | `EnumCodec` / `FallbackEnumCodec` | `test_codec.py` |
| SDK | `sdk/_vnc.py` | `RfbClient` | `test_vnc.py` |
| SDK | `sdk/_console.py` | `SandboxConsoles` / `SandboxConsole` | `test_console.py` |
| SDK | `sdk/_relay.py` | `serve_relay` | `test_relay.py` |

(CLI paths under `tests/unit/cli/`, MCP paths under `tests/unit/mcp/`, SDK paths under `tests/unit/sdk/`.)

## Testing purpose by layer

Each layer verifies a different contract, and must not re-verify a layer beneath it:

- **SDK tests** verify the REST request/response contract itself — this is the primary subject
  of the table above (request shape, response field parsing, error mapping, observable side
  effects), plus the sandbox console protocols (`_vnc`, `_relay`).
- **CLI tests** verify only that the command *wires into* the SDK correctly (right method,
  right arguments) and *presents/dispatches* the result correctly (exit code, output format) —
  see "CLI test layering" below. They must not re-assert SDK-level behavior (request bodies,
  field parsing) already covered by SDK tests.
- **MCP tests** verify the same wiring contract as CLI (right SDK method, right arguments), plus
  the tool's JSON result shape, mode gating, and the destructive preview/confirm contract — see
  "MCP test layering" below. They must not re-assert SDK-level behavior, and must not assert
  FastMCP's own dispatch/validation machinery (that's the library's own test suite, not this
  project's).

## CLI test layering

CLI tests split responsibilities across two layers — do not duplicate one layer's checks in the other:

- **Command-level tests** (`tests/unit/cli/commands/`, via `invoke_cli` + a mocked APM client) verify that the command is wired to the SDK correctly: the right SDK method is called with the right arguments, exit codes are correct, and output dispatch/confirmation flow behaves as specified.
- **Shared-module tests** (the CLI rows of the table above) verify display formatting, dict serialization, output dispatch and argument validation contracts directly. Command-level tests should not re-assert per-field formatting/serialization details that a shared-module test already covers.

## MCP test layering

MCP tool tests split responsibilities the same way — do not duplicate one layer's checks in the other:

- **Tool-level tests** (`tests/unit/mcp/tools/`, via `call_tool()` + a mocked APM client) verify
  that the tool is wired to the SDK correctly: the right SDK collection method is called with the
  right resolved arguments, and the JSON result contains the right fields — not just that the call
  succeeds.
- **Shared-module tests** (the MCP rows of the table above) verify pagination, error-dict,
  mode-gating and input-model contracts directly.
  Tool-level tests should not re-assert those shared-module contracts.
- The tools for workloads of any category (`mcp/tools/workload.py`) are tested once in
  `test_workload.py`, parametrized over the three categories — do not hand-duplicate the same
  assertions per category across `test_machine.py`/`test_m365.py`/`test_gws.py`/`test_workload.py`.

## Output assertion conventions (CLI)

- Output assertions must anchor a value to its label/context — assert the label+value pair or
  the full rendered line (e.g. assert that the line containing `Pending versions:` also contains
  `5`). Standalone single-character, single-digit, or common-word substring assertions
  (`assert "5" in result.output`, `assert "-" in result.output`) are not meaningful: they pass
  on virtually any output.
- Output-dispatch tests (`--output json` / `yaml` / `csv`) must assert at least one field of the
  emitted document (parse it and check a value, or `== []` for an empty listing), not just
  `exit_code == 0`.

## `list()` test conventions

A `list()` test that verifies field parsing (e.g., `test_list_parses_backup_server_fields`) is
sufficient — do not add a separate `test_list_returns_X` that only checks the return type and
count. If you want to verify `total`, add `assert total == N` to the parse test, not a standalone
test. `isinstance` checks and bare `len` comparisons are not meaningful assertions on their own.

`assert X is not None` is permitted as a **type-narrowing guard** when it is immediately followed
by field-value assertions on `X` (e.g. `assert X.field == value`). Standalone `assert X is not
None` with no follow-up assertions on `X` is not a meaningful test on its own. Do not use truthy
guards (`assert X`) in place of `assert X is not None` — use the explicit form.

## `create()` / `update()` / `delete()` test conventions

`create()`, `update()`, and `delete()` tests must always assert:

1. **The full request body** — assert every field the request object populates (e.g.
   `body["plan"]["serviceType"]`, `body["plan"]["retention"]["keepDays"]`).
2. **Key fields on the returned model** — for `create()`/`update()`, assert at least the
   `*_id` field and one identifying field (e.g. `plan.plan_id`, `plan.name`); `isinstance`
   alone is not sufficient. (`delete()` methods that return `None` are exempt from this
   sub-point.)

## Exception attribute conventions

For exceptions that extend `_ResourceError` (i.e., expose `.resource_type` and `.resource_id`
— covers `ResourceNotFoundError`, `InvalidOperationError`, `PlanNameConflictError`,
`PlanInUseError`, and similar), always capture `exc_info` and assert both `.resource_type` and
`.resource_id` using the shared `assert_resource_error` helper from `tests/unit/sdk/conftest.py`.
This applies to **integration tests as well as unit tests** — a bare `pytest.raises(...)` passes
even when the exception carries placeholder resource fields, which is exactly the defect class
cassette replay would otherwise catch for free.

When a unit test mocks an error response, base the fixture on the **observed API behavior**
(cassettes under `tests/cassettes/`, or a live run) rather than an assumed one — e.g. lookups
for a missing resource answer HTTP 404 with an empty body, not 200 with an empty JSON object.
Keep a separate test for any defensive code path that handles a different response shape.

> **Note:** `ResourceNotReadyError` extends bare `APMError`, not `_ResourceError` — it has no
> `.resource_type` / `.resource_id`, so only the bare `pytest.raises` check is needed for it.

## Test File Organization

- One `test_<module>.py` per source module by default; split into `test_<module>_<subtopic>.py` when a
  file would exceed ~1000-1500 lines — e.g. `collections/machine.py` →
  `test_machine_workloads.py` / `test_machine_versions.py` / `test_machine_file_server.py`.
- When a source module is tested at two layers (collection class vs. client facade), use
  `test_<module>.py` (collection layer) and `test_<module>_facade.py` (facade layer) — e.g.
  `test_protection_plans.py` / `test_protection_plans_facade.py` for `collections/protection_plans.py`.
- CLI command modules with multiple Typer sub-app groups split by group, named for the subcommand —
  e.g. `cli/commands/infra.py` → `test_infra_backup_server.py`, `test_infra_remote_storage.py`,
  `test_infra_hypervisor.py`, `test_infra_system.py`.
- `tests/unit/` subdirectories use empty `__init__.py`; `tests/integration/` subdirectories do not
  (uses `--import-mode=importlib`).

## Public surface guard

`tests/unit/compat/` keeps what callers of the SDK, CLI and MCP server see unchanged, so
internal refactoring leaves them unaffected. It compares what the modules in `tests/compat/`
produce with the snapshots beside them:

| Guarded | Produced by | Snapshot |
|---|---|---|
| SDK public interface, CLI command tree | `describe.py` | `sdk_api.json`, `cli_tree.json` |
| `to_dict()` of every exported SDK class | `representatives.py` | `model_dicts.json` |
| Output of every CLI command that prints data | `cli_output.py` | `cli_output/<command>.txt` |
| Prompts, results and failure messages of every CLI command that does something | `cli_actions.py` | `cli_output/<command>.txt` |
| MCP tools (mode, description, annotations, schemas), resources and resource templates | `mcp_tools.py` | `mcp_tools.json` |

The description of the MCP schemas leaves out what varies with the FastMCP and pydantic versions:
`title` keywords, the names and inlining of `$defs`, `additionalProperties: true`, and the order of
`required` and of object keys.

A new SDK class or field needs a representative instance in `representatives.py`; a new command
needs an entry in `COVERED` in `cli_output.py` or, if it performs an action, `ACTIONS` in
`cli_actions.py`. The modes a command shares with others follow from its options; a branch of its
own, such as a failure message, needs a mode in its entry. `EXEMPT` is for a command that cannot run
without a server, with the reason. The completeness tests name what is missing.

The order of the keys in a `to_dict()` output, at every level, is recorded and compared too.

Each mode records stdout, stderr and the exit code. What the guard does not notice: a change of
colour alone, the order of lines on stdout relative to those on stderr, and what is shown only on a
terminal (spinners, the download progress bar).

The commands run in a temporary working directory with a temporary config file; the user's own
config file and the OS keyring are refused to them (`fixed_environment()`). The recorded text has
`<config file>` for the config file's path and `<today>` for the date in a generated file name.

An intended change regenerates the snapshots in the same commit, and the commit message
justifies it: `uv run python -m tests.compat.describe --write`.

The same test and command cover `enum_codecs.json`, the raw API values of every enum codec under
`collections/`. Adding or correcting a codec entry regenerates it in the same commit;
`tests/unit/sdk/test_codec.py` checks the codecs' consistency and finds new ones by itself.

## Integration Tests (custom cassette system)

Integration tests use the custom cassette system in `tests/cassette_lib.py`; pytest-recording
supplies only the `--record-mode` option.
Use `--import-mode=importlib` to correctly resolve the `tests.cassette_lib` module path.
See the Makefile for cassette recording and replay commands (`make record-integration-cassettes`
records missing cassettes only; `uv run pytest tests/integration/ --record-mode=all
--import-mode=importlib -v` force-re-records everything).

> **Note:** `tests/cassettes/` is gitignored — cassettes are recorded locally by each developer against their own `.env`-configured APM (`--record-mode=new_episodes`) and replayed offline thereafter (`--record-mode=none`, the default). They are not committed or shared; on a fresh clone with no cassettes, `--record-mode=none` skips every integration test (`pytest.skip`) rather than failing.

> **Note:** After renaming or removing an integration test, delete its cassette from
> `tests/cassettes/` (local-only, no commit impact). A replay of the whole suite fails and lists
> the cassettes that no test owns; a run of selected tests, a recording run and a parallel run
> (`-n`) do not check.

> **Note:** SDK collection `list()` methods return `(items, total)` tuples (see `packages/synology-apm-sdk/src/synology_apm/sdk/BEHAVIOR_REFERENCE.md` "Collection Behavior Rules") — unpack both in integration tests.

### Recording

A cassette is saved only when the test passed. A test that fails, errors or skips while recording
leaves its previous cassette as it was, or stays without one, so `--record-mode=new_episodes` runs
it live again.

### Replay matching

Replay is strict: each request must match a recorded entry with the same method, path, params,
body and headers, or the test fails with an `AssertionError` naming the differing parts. Two
exceptions:

- An entry recorded without a `headers` key matches any headers.
- Query params listed in `cassette_lib.VOLATILE_PARAMS` (time-dependent values) are ignored.
  Add a key there only when its value legitimately changes between runs.

Concurrent requests may replay out of recorded order; identical requests replay in recorded
order.

A recorded SDK exception replays as the same class with the same attributes. This covers every
`APMError` class of `synology_apm.sdk.exceptions` without registration; a recorded class that
cannot be rebuilt fails the test with its name.

A test that passes without making every recorded request fails at teardown with the list of unused
requests. Two kinds of leftovers are accepted: a login repeated after an expired session, and any
request of a test that takes the `live` fixture, because its live-only steps are recorded but not
replayed.

A mismatch or an unused request after an SDK change means the cassette is stale: re-record it
(delete the cassette and run `make record-integration-cassettes`, or `--record-mode=all` for
everything) rather than editing it by hand or loosening the matching.

### Live-only steps and timeouts

- The `live` fixture is `True` when the test runs against the live APM and `False` when it
  replays its cassette. Use it to skip waits while replaying (polling loops) and to run steps a
  cassette cannot hold, such as WebSocket traffic. Take it only in such a test: it turns off the
  check for unused recorded requests.
- `@pytest.mark.apm_timeout(seconds)` sets the live client's request timeout for a test whose
  calls take longer than the SDK default. Replay ignores it.

## Shared test builders

Reuse these instead of hand-building the same values in each test file:

- `tests/unit/client_double.py` — `make_mock_client()`, the `APMClient` double of the CLI and MCP
  unit tests, behind their `mock_apm` fixtures. It takes its attributes and signatures from the
  real SDK classes; its docstring says what it rejects.
- `tests/unit/factories.py` — complete, valid models used by more than one layer (backup server,
  remote storage, SaaS tenant and domain, plans, ...). Override only the fields a test cares about;
  a layer that needs other defaults wraps the builder with its overrides, as
  `tests/unit/examples/_fixtures.py` does.
- `tests/unit/sandbox_builders.py` — complete, valid sandbox models (`make_sandbox_settings()`,
  `make_sandbox_location()`, `make_sandbox_resources()`, `make_sandbox_activity()`) and the IDs
  they use, for the SDK, CLI and MCP unit tests. Override only the fields a test cares about.
- `tests/sandbox_checks.py` — sandbox predicates and assertions against a live APM (restorable
  version, defaults within resources), shared by the integration test and the SDK/CLI smoke
  phases. Unit tests do not use it.
- `tests/unit/sdk/collections/_sandbox_fixtures.py` — raw API payloads and the `FakeVmm` fake
  session behind the `env` fixture, for the SDK sandbox collection tests only.

When another domain's builders are shared across layers, follow the same split: model builders
under `tests/unit/`, live-APM checks at `tests/`.
