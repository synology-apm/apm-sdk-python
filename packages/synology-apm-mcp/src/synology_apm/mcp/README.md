# APM MCP Server — Design Contract

> Corresponding product: Synology ActiveProtect Manager

**Purpose of this document**: the conventions and decisions a contribution to this package must follow —
not a restatement of what each function does. Mechanism-level rationale (why a helper is shaped the way it
is) lives in that function's own docstring/comments; this document only records the cross-cutting rule and
points at where to apply it. For end-user installation, client configuration, and environment variables,
see `packages/synology-apm-mcp/README.md`.

---

## Table of Contents

- [Purpose and Design Principles](#purpose-and-design-principles)
- [Adding a New Tool](#adding-a-new-tool)
   - [Renaming, Removing, or Re-gating a Tool](#renaming-removing-or-re-gating-a-tool)
- [Package Structure](#package-structure)
- [Tool and Resource Conventions](#tool-and-resource-conventions)
- [Shared Code Patterns](#shared-code-patterns)
- [SDK ↔ MCP Coverage Manifest](#sdk--mcp-coverage-manifest)
- [Testing Conventions](#testing-conventions)
- [Relationship to Workflow Skills](#relationship-to-workflow-skills)

---

## Purpose and Design Principles

See the root `CLAUDE.md`'s Project Background for what `synology-apm-mcp` is. It is built on
[FastMCP](https://gofastmcp.com/); the server depends solely on the SDK and never calls the
REST API directly.

```
LLM agent  →  MCP server (synology_apm.mcp)  →  APM SDK (synology_apm.sdk)  →  APM REST API
```

- **SDK-only, machine-facing output**: see CLAUDE.md's "Three-Layer Responsibility Separation".
- **Domain-oriented naming**: follows the SDK's object model, with one set of workload tools shared by the
  machine, M365 and GWS categories.
- **Progressive permission model**: `APM_MCP_MODE` gates which tools are *registered* at startup, not which
  are merely rejected at call time.
- **Preview-then-confirm for irreversible actions**, and an **audit trail** for every mutation.
- **Resilient connection**: the server starts without a connection to APM and connects on demand.

"Tool and Resource Conventions" and "Shared Code Patterns" hold the concrete rules.

---

## Adding a New Tool

1. Implement it in the relevant `tools/<domain>.py` — SDK calls only, never raw HTTP (see "Tool and Resource
   Conventions" for naming, mode gating, list result shape, and the destructive preview/confirm pattern).
2. A tool that acts on a workload takes `workload: WorkloadKey` (or the key model of its one category) and
   fetches the workload through `_workloads.py` (see "Shared Code Patterns").
3. A tool that creates or updates a resource takes one object: add its model to `_models.py` and its converter
   to `_requests.py`, with a round-trip test in `test_requests.py`; the update tool takes `changes_of()` the
   create model (see "Write objects"). Add the pair to `_WRITE_TOOLS` in `test_models.py`.
4. Declare `destructive=True` or `idempotent=True` at its registration if it is (see "Tool annotations").
5. In `scripts/mcp_coverage.toml`, give every SDK method the tool exposes its `[[mapping]]` entry, with the
   tool's mode (see "SDK ↔ MCP Coverage Manifest").
6. Add a tool-level unit test in `tests/unit/mcp/tools/` (see "Testing Conventions"), and regenerate the
   snapshot of the tools with `uv run python -m tests.compat.describe --write`.
7. Update `packages/synology-apm-mcp/README.md`'s "Available Tools" domain overview if the change is
   user-visible, and the workflow skills whose task it belongs to (see "Relationship to Workflow Skills").
8. Add a step that needs the tool to `tests/smoke/mcp/PROMPT.md`, one that changes only what the run created.
9. Run `make test`.

### Renaming, Removing, or Re-gating a Tool

- Update all `call_tool(server, "<tool_name>", ...)` call sites in `tests/unit/mcp/tools/` to match the new name, or remove them if the tool was deleted.
- Update the corresponding `scripts/mcp_coverage.toml` entries, and regenerate the snapshot of the tools with `uv run python -m tests.compat.describe --write`.
- Update `packages/synology-apm-mcp/README.md`'s "Available Tools" domain overview if the change is user-visible.
- Update every skill under `skills/`, and the step of `tests/smoke/mcp/PROMPT.md`, that depends on the tool or one of its parameters. `test_skill_tool_names.py` finds a tool name that is no longer registered, in the skills and in the package README; it does not check parameters, fields or examples.
- Run `make test`.

---

## Package Structure

`tools/<domain>.py` holds a domain's tools and `tools/plans/<family>.py` those of a plan family, each
registered by the file's `register(registrar)`. Keep this tree in sync when a source file is added, renamed,
or removed.

```
synology_apm/mcp/
├── __init__.py
├── __main__.py    # CLI entry point: arg parsing, delegates to _config + _server.run()
├── _config.py     # Credential/mode resolution
├── _connection.py # Connecting on demand after a failed startup
├── _enums.py      # Literal type aliases mirroring SDK enums
├── _errors.py     # SDK exception → structured JSON error
├── _helpers.py    # List/get results, parameter types and parsing, plan filter, export activity lookup
├── _middleware.py # Structured errors for arguments that do not match a tool's schema
├── _models.py     # Pydantic models of the object parameters: workload keys, write objects
├── _registrar.py  # ToolRegistrar: mode-gated tool registration, structured errors of every tool
├── _requests.py   # Laying an update over the current state; write objects → SDK requests
├── _security.py   # OperationMode, audit log and its params, destructive preview/confirm
├── _server.py     # Server factory, lifespan
├── _workloads.py  # A workload's key, and fetching a workload by it
├── resources.py   # MCP resources (apm://...)
└── tools/
    ├── __init__.py
    ├── activity.py         # Backup/restore activity tools
    ├── gws.py              # GWS domain lookup, auto-backup rules, collaboration and account settings
    ├── infra.py            # Site info, backup server, remote storage, hypervisor tools
    ├── log.py              # DP-server-only log tools
    ├── m365.py             # SaaS application and tenant lookup, mailbox exports, M365 rules and settings
    ├── machine.py          # Machine only: verification videos, sandboxes, file servers
    ├── workload.py         # Tools for workloads of any category
    └── plans/
        ├── __init__.py
        ├── common.py      # What the tools of every plan family share: first steps of an update, deletion
        ├── protection.py  # Protection plans: list/get/delete, create/update per category
        ├── retirement.py  # Retirement plan tools
        └── tiering.py     # Tiering plan tools
```

---

## Tool and Resource Conventions

Every function/constant named below has its own docstring documenting its behavior in full — this section
only states the rule a new tool must follow and where that rule lives.

### Naming and return shape

- Tool names follow `{verb}_{noun}` (`backup_workload`, `delete_protection_plan`). A category prefix appears
  only where the SDK's shapes differ by category (the three workload lists, plan create/update, auto-backup
  rules) or only one category has the operation (`start_m365_export`, `start_machine_sandbox`).
- A result is the SDK model's `to_dict()`. A workload in a list or get result has one field more, `key`, which
  addresses it in the other tools. A tool that changes a workload returns `{"ok": true, "workload": <key>,
  ...}`; one that acts on an activity returns `{"ok": true, "activity_id": ...}`; one that deletes another
  resource returns `{"ok": true, ...}` with the id parameters it was called with. No mutation returns an empty
  object. A tool that starts an activity waits a short time for it to be listed and returns the `activity_id`
  that addresses it (`start_m365_export`), and `null` rather than an error when it is not found: the activity
  was started by then.
- Every tool/resource returns a `ToolResult` (`dict[str, Any]`, defined in `_errors.py`), except a tool
  whose answer is an image (`get_machine_sandbox_screenshot`), which returns
  `fastmcp.utilities.types.Image`.
- A tool body raises freely and does not catch exceptions to convert them: `ToolRegistrar` wraps every
  function it registers, so each failure becomes a `fastmcp.exceptions.ToolError` (isError=true) with the
  JSON-encoded error dict as its message. Resources go through `run_resource()` (`_errors.py`) for the same
  conversion. Arguments that do not match a tool's schema are rejected before its function runs;
  `ArgumentErrorMiddleware` (`_middleware.py`) reports those in the same form.
- A cancel tool never reports success when there was nothing to cancel: it reads the state first and raises the
  SDK's `InvalidOperationError` without sending the cancel.
- A tool rejects an argument with `InvalidArgumentError(argument, message)` (`_errors.py`), where `argument`
  is the parameter's name or the path inside it (`plan.tasks[0].os_type`), and does so before it sends a
  request whenever the argument alone decides.
- List tools return `{items, total, truncated?}` via `list_result()`; every list tool's
  `description=` must end with `LIST_RESULT_SUFFIX` or `LIST_RESULT_SUFFIX_UNRELIABLE_TOTAL` (`_helpers.py`).
  The exception is `list_*_auto_backup_rules`, which return one object with the rules and the settings beside
  them. The M365 and GWS workload lists look the tenant or domain up when the first page is empty, so an unknown
  one is `not_found` instead of an empty list. get tools return the single item itself (`get_result()` when one
  SDK call gives it).

### Parameter conventions

- Repeatable/list-typed parameters: `Annotated[list[X], JSON_LIST_VALIDATOR]` (`_helpers.py`), never a bare
  `list[X] | None` — see `coerce_json_encoded_list()`'s docstring for why. Object parameters, and the lists
  inside them, take native JSON only.
- An object that creates or updates a resource is a model (see "Write objects"). The settings of
  `start_machine_sandbox`, which change defaults for one run, are a `typing_extensions.TypedDict` instead
  (`Literal` enum fields, `StrictBool` booleans, every key optional, unknown keys forbidden), so the tool
  schema shows their shape and malformed entries are rejected before the tool runs; descriptions state only the
  rules a schema can't.
  Its docstring becomes the schema description agents see, so it follows the same rules as a `description=`
  (no SDK names or internals). `call_tool()` skips this validation; test it through a real client
  (`test_tool_arg_coercion.py`).
- Enum-typed parameters: a `Literal[...]` alias from `_enums.py`, never the SDK enum class directly.
  `_enums.py` is the single source of truth for each value set; convert to the real enum only at the SDK
  call site (`to_enum_list()` for repeatable filters, a direct `EnumType(value)` otherwise). Every alias has
  an entry in `test_enums.py`, which compares it with its SDK enum; an intended subset names there the
  values it leaves out.
- A field that has no effect next to another argument (a field a storage type does not use, a Backup Copy switch
  on a plan that needs none) is rejected with an `InvalidArgumentError` naming it, never silently ignored.
  "Given" has one meaning, `is_given()` (`_helpers.py`): not `None`, not an empty string and not an empty list;
  `0` is given. An update accepts such a field with the resource's current value, so that a get result can be
  sent back: a check on what was given compares it with the current value first. A field that the chosen
  retention type or schedule frequency ignores is passed on, not rejected: an update can leave one behind that
  the caller never gave.
- An id parameter whose name differs from the result field its value comes from says so in its own description
  (`ServerIdParam`: the `backup_server_id` of a listed server).
- Pagination parameters: `LimitParam` / `OffsetParam` (`_helpers.py`), which declare the lower bounds.
- Time-window parameters: `SinceParam` / `UntilParam` (`_helpers.py`), read with `parse_dt_optional()`; a
  value without a UTC offset is UTC. Relative forms ("24h") are not accepted.

### Write objects

A create or update tool takes one object whose field names, nesting and value forms are those of the matching
get result, so a get result can be edited and sent back. The one exception is
`update_gws_protected_account_types`, whose two flags are parameters.

- The models are in `_models.py` and reject unknown keys at every depth. A `Section` holds settings: an update
  lays it over the current one key by key. Everything else is replaced whole when it is given: scalars, lists,
  maps and `Value` objects (a list item, a reference to another resource).
- A field the server owns is declared with `read_only()`: it is accepted with any value and never sent. The
  resource's own id is one of these, and an update rejects one that differs from the id the call addresses
  (`null` names none).
- A credential, and anything else that is sent but that no get result shows, is declared with `write_only()`.
  Its description says what omitting it on update means, since there is no current value to keep: a remote
  storage's credentials, and its `trust_self_signed` for the types that use it, are required on every update,
  and an omitted `login_password` of a file server leaves the stored one in place.
- A field that is set when the resource is created and cannot change is declared with `fixed()`: on update it is
  accepted with its current value only.
- On create, an omitted field takes the default its schema shows. On update it keeps its current value, so
  `changes_of()` derives the update form with nothing required and no defaults. `null` is accepted only where
  the get result can hold it.
- A remote storage update is not laid over the current state: its credentials and `trust_self_signed` cannot
  be read back, so `storage_update_request()` takes the given fields and the storage, whose type decides what
  applies. An `endpoint` given as an empty string is rejected for the types that use one; it does not stand for the current one.
- An auto-backup rule update is not laid over it either: the SDK keeps what is passed as `None` (`rule_changes()`).
- A service of the collaboration settings is on when it has a plan. Besides a resource's own id, its `enabled`
  is the only read-only field that is compared: it must be the current value or the one that follows from `plan_id`. An edited result whose
  `plan_id` was set to `""` therefore turns the service off, whatever `enabled` and `namespace` it still shows.
- Every other update runs in this order, inside the audited coroutine: reject an object with nothing to change,
  read the resource, check its own id and its fixed fields, lay the object over `to_dict()` and validate the
  result as the create object, look up what the request needs, convert, send. A field that is read-only, fixed
  or always null changes nothing, and neither does a section without a field in it, unless the current section
  is null: `{}` then sets it with the create defaults. That case is why such a section is judged after the read.
- A section laid over null has no current values to keep, so it takes the create defaults, and each field
  without one is reported as required to turn the section on. A backup window over null must also say `enabled`:
  its create default is off, which would leave the given hours without effect. A current value that the create
  object does not accept must be given by the caller; the error says so for that field alone.
- The models carry limits on single fields only. A check across fields belongs in the converter, which sees a
  complete object and names the field; `changes_of()` does not carry validators over.
- A current state that cannot be read is never dropped silently. A protection plan whose Backup Copy
  destination cannot be resolved is updated only with a new `backup_copy_policy` or with
  `discard_unreadable_backup_copy=true`; a tiering plan in that state needs `destination`.
- A converter in `_requests.py` turns a complete object, with the SDK objects already fetched, into the SDK
  request. It does not await or use the client.

### Mode gating

- Every tool is registered via `@registrar.tool(required_mode=..., description=...)` (`_registrar.py`);
  omitting the mode defaults to `readonly`. Modes are cumulative: `readonly < operator < admin`.
  Gating happens only at registration — never re-check the mode inside a tool body.
- **Choosing a mode for a new tool**: `readonly` for list/get queries, whatever the mode of the tools that act
  on what they list (`list_m365_exports`); `operator` for triggering a routine, already-anticipated action
  (backup, cancel, export, sandbox start) and for a get that grants access without signing in (see
  "Access-grant tools"); `admin` for version lock/unlock, and anything that
  creates/updates/deletes a persistent configuration object, or permanently changes a workload's lifecycle
  (retire, delete, change_plan).
- Changing the `APM_MCP_MODE` env var itself (its accepted values or gating semantics), independent of any
  single tool's mode, must be reflected in `packages/synology-apm-mcp/README.md`'s "Environment Variables"
  and "Operation Modes" sections.

### Tool annotations

- `readOnlyHint` follows the required mode (`readonly`). `destructiveHint` and `idempotentHint` are what the
  registration declares, `@registrar.tool("admin", destructive=True, ...)` / `idempotent=True`; nothing is
  derived from a tool's name. A readonly tool is never destructive and always idempotent, so it declares
  neither. `openWorldHint` is left unset: no convention of this package decides it.
- `destructive=True` goes with a `confirm` parameter, `destructive_tool()` and `DESTRUCTIVE_PREVIEW_SUFFIX`:
  a tool has all of them or none (`test_server.py` checks this for every tool).
- `idempotent=True` is declared on the update tools: repeating the call with the same arguments changes
  nothing more.

### Destructive actions

- A tool that deletes, retires or otherwise loses something irreversibly is declared `destructive=True`, takes
  `confirm: bool = False` and goes through `destructive_tool()` (`_security.py`) — never hand-roll the
  preview/execute branching. Its `description=` must end with `DESTRUCTIVE_PREVIEW_SUFFIX`.
- The preview resolves and checks everything the execution needs, so an id that does not exist, an activity
  that has already finished, or the retiring of a retired workload fails at the preview, and its `target` shows what the user needs to judge the call
  (the retirement plan of a retire, the number of workloads or servers assigned to a plan).
- **`confirm` vs. `dry_run`**: `confirm` belongs only to destructive tools. A non-destructive tool may
  take `dry_run: bool = False` (`start_machine_sandbox`); a dry run changes nothing and is not audited.
  A dry run and a real run return the same shape (`start_machine_sandbox`: `{"version_id", "settings"}`,
  the final settings), so the agent learns the result without a prior dry run.

### Audit logging

- Every tool that is not readonly is wrapped in `run_audited_tool()` (`_security.py`). Its dry run and its
  preview (`confirm=false`) are not audited, whether they succeed or fail. Everything else the tool does after
  schema validation, its own argument checks included, runs inside the audited coroutine, so a rejected call is
  recorded too, and so is one that the client cancels. Readonly tools are never audit-logged.
- `params` is built by `audit_params()` (`_security.py`): pass it every argument that names something or
  holds an object. It records the values that identify what is acted on (ids, namespaces, a tenant or
  domain, names, types, addresses; see `_IDENTIFYING_NAMES`), an object as an object with only those of its
  values, and never anything named as a key, secret or password. A nested object that identifies nothing is
  left out; an argument that is such an object is recorded as `{}`. An optional argument is recorded when it is
  given, so one passed as `null` is not, and a value that is `null` inside an object is left out at every depth.
- **Access-grant tools** are the tools above readonly whose result grants access without signing in: a
  sandbox's console link (`get_machine_sandbox_console_link`) or screen (`get_machine_sandbox_screenshot`),
  and the download link of a mailbox export (`get_m365_export_download_url`). They are wrapped in
  `run_audited_tool()`; `params` holds only the identifiers used to request the grant, and the link or
  image never goes into any log line.

### Resources vs tools

- Small, bounded, stable-shape reference data is an MCP *resource* (`apm://...`, `resources.py`), not a
  tool. Resources are not mode-gated — they carry no mutation risk. Anything needing filtering, real
  pagination, or a mutation must be a tool instead.

### Description text

- The calling agent sees a tool's name, its `description=` and its parameter schema, nothing else. State each
  fact once: what the schema already says (accepted values, defaults, a field's own description) stays out of
  the `description=`.
- These texts fall under the root `CLAUDE.md`'s "API Abstraction in User-Facing Text" rule.

---

## Shared Code Patterns

- **Workload keys**: a workload is addressed by its key, an object whose `category` selects one of three
  models (`WorkloadKey`, `_models.py`). The list tools and `get_workload` return it as `key`
  (`workload_to_dict()`), and a tool that acts on a workload takes it as `workload` and fetches the current
  workload on every call, so nothing else a caller says about the workload is acted on. `fetch_workload()`
  (`_workloads.py`) holds the one dispatch on the category; it returns the workload with its category's SDK
  collection, on which the tool calls the action. A tool for one category only annotates `workload` with
  that category's key model and uses `fetch_machine_workload()` / `fetch_m365_workload()`. A version is
  addressed by the workload's key plus `version_id`.
- **Plan tools**: `plan_and_changes()` (`tools/plans/common.py`) is the start of every plan update, and
  `register_delete_plan_tool()` the shared factory behind every plan family's delete tool. The three
  categories of protection plan share `_create()` and `_update()` (`tools/plans/protection.py`). A Backup Copy
  destination on a backup server is named by the server's namespace, which is what a plan reports.
- **Connection resilience**: the server always starts and registers every tool for its mode, even with
  missing/invalid credentials, with one exception (an unrecognized `APM_MCP_MODE`, see
  `_config.py::resolve_mode()`). When the connect at startup fails, `ctx.lifespan_context["apm"]` is a
  `DeferredClient` (`_connection.py`): each SDK call first connects, with one attempt at a time shared by
  concurrent calls, or raises why it cannot. Rejected credentials and a host that is not the management
  server are final for the life of the process — the failure is raised again without another sign-in, since
  accounts lock after repeated rejections — while every other failure is retried by the next call. Tools and
  resources use `apm` the same way in both cases, so they only await `apm.<collection>.<method>(...)` and read
  no plain attributes of the client. See `packages/synology-apm-mcp/README.md`'s "Troubleshooting" section for
  the user-facing behavior.
- **Error dict shape**: `sdk_error_to_dict()` (`_errors.py`) is the single place that converts any exception
  to `{"error": <code>, ...}`. The code comes from the SDK's `classify_error()`, as in the CLI. The SDK leaves
  connection failures unclassified, so the message prefixes that tell them apart are listed both here and in
  `cli/errors.py`: keep the two lists equal. A connection failure gets an additional `"hint"` field (see
  `_CONNECTION_HINTS`): call again when it can pass by itself, correct the settings and restart when it
  cannot; an `InvalidArgumentError` maps to `invalid_argument` plus `argument`, and a
  `SandboxSettingsError` to `invalid_argument` plus `field` / `other_field` naming the setting(s). The SDK's
  own validation of several fields together passes through as `invalid_argument` with its message and no
  `argument`. A message of the SDK that names something only its callers have (a method, an enum member) is put
  in the terms of the tools there too: `_REWORDED` for what it tells the caller to do, and the member's value for
  its name. A new SDK message of that kind that a tool can surface needs an entry, and a case in
  `test_errors.py`, where the SDK itself raises the error. Error-handling code raises through
  `raise_tool_error()` (`_errors.py`), which JSON-encodes this dict, never `ToolError` directly.

---

## SDK ↔ MCP Coverage Manifest

`scripts/mcp_coverage.toml` gives every public async method of the SDK exactly one entry: `[[mapping]]`
(exposed as a tool, at a mode) or `[[not_exposed]]` (excluded, with a reason). Several methods can map to one
tool, and every tool has at least one mapping. `scripts/check_mcp_coverage.py`, a step of `make test`, checks
the manifest against the SDK surface and the registered tools; its docstring lists the passes.

---

## Testing Conventions

`tests/CLAUDE.md` holds the test layers and what each verifies ("MCP test layering"). Tests live under
`tests/unit/mcp/` (mirrors `mcp/`) and `tests/unit/mcp/tools/` (mirrors `mcp/tools/`). Shared fixtures and
helpers in `tests/unit/mcp/conftest.py`:

| Fixture | Purpose |
|---|---|
| `mock_apm` | Deeply-mocked `APMClient`, every collection method an `AsyncMock()` |
| `mock_ctx` | `Context` with `lifespan_context = {"apm": mock_apm}` |
| `admin_server` | Real server with every tool registered (`mode="admin"`) |
| `client_server(mode)` | Factory: real server for `mode` with a lifespan yielding `mock_apm`, for an in-memory `fastmcp.Client` (real argument validation) |
| `audit_log` | Enables the audit log for the test and returns its path; read it with `audit_entries(path)` |
| `resource_server` | Real server with only resources registered, plus a real lifespan yielding `mock_apm` |
| `call_tool(server, name, ctx, **kwargs)` | Call a registered tool's function with its registration wrappers; an argument whose parameter takes a pydantic model is validated into it, the rest of FastMCP's argument validation is skipped (use `client_server` for that) |
| `tool_error(server, name, ctx, **kwargs)` / `client_error(server, name, arguments)` | Make a call that must fail, directly or through a real client, and return its error dict |
| `assert_destructive_preview_then_execute(...)` | Asserts the shared preview-then-execute contract |
| `workload_key(workload)` | The key that addresses a factory workload, written out by hand |
| `make_*` | Model factories — keyword defaults plus `.update(kwargs)` |

- An update tool's test compares the whole request with the one built from the current resource, for one field
  changed and for the get result sent back.
- What an audited tool records is tested for all of them at once in `test_audit_records.py`, from generated
  arguments.

---

## Relationship to Workflow Skills

`skills/` (repo root) contains hand-authored `SKILL.md` workflow skills that compose multiple MCP tools into
a task. They are bundled with the MCP server only when installed as a plugin in the Claude / ChatGPT
desktop app — not with a manually-configured server — see `packages/synology-apm-mcp/README.md`.
`skills/apm-mcp-conventions/SKILL.md` holds the shared conventions the other skills point to, several of which
mirror conventions recorded above (destructive preview/confirm, list result shape, mode gating, workload keys,
update semantics, plan object format): a change to one of these here is made there too.
