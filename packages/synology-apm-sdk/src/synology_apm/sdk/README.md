# APM Python SDK — Design Contract

> Corresponding product: Synology ActiveProtect Manager

**Purpose of this document**: A design contract for implementers (human developers or AI
sessions) — see the root `CLAUDE.md`'s Key Documents table for what it covers. For the SDK's
full public interface (signatures, Attributes, Args/Returns/Raises), see the Sphinx API docs
(`make docs`).

---

## Table of Contents

- [Design Conventions](#design-conventions)
- [Adding a New SDK Method or Field](#adding-a-new-sdk-method-or-field)
- [APM Version Compatibility](#apm-version-compatibility)
- [Package Structure](#package-structure)
- [Exception Hierarchy](#exception-hierarchy)
- [Authentication Flow](#authentication-flow)

For enum ↔ API string mappings, type-system edge cases, non-obvious per-collection behavior
rules, and the collection access-path map, see the companion
[`BEHAVIOR_REFERENCE.md`](BEHAVIOR_REFERENCE.md) — read it per-section as a task touches that
area, not cover to cover.

---

## Design Conventions

- Public methods must have type annotations and docstrings; use `async/await` (no synchronous blocking calls allowed); connections are managed via `async with APMClient(...) as apm:`; attribute access uses `@property` rather than getters.
- Exceptions must always use the custom hierarchy defined in `exceptions.py` (see "Exception Hierarchy"); never raise a generic `Exception`.
- Single-resource lookups (`get()` and equivalents) wrap their primary API call in `_lookup._not_found_as(resource_type, resource_id, ...)` so every not-found error carries the caller's resource identity, regardless of which response shape signaled it (HTTP 404, an error detail code via `detail_code=`, or an empty 200 body — for the last, raise a placeholder `ResourceNotFoundError` inside the block and the context manager rewrites it). Wrap only the primary lookup, never nested lookups such as location-cache building.
- Docstrings fall under the root CLAUDE.md's "API Abstraction in User-Facing Text" rule, which also says which modules are exempt.
- When adding a new public name (class, enum, dataclass, exception, constant or function), also add it to `__all__` in `synology_apm/sdk/__init__.py`.
- All model dataclasses (`models/*.py`) are `@dataclass(frozen=True)`: API responses are parsed into immutable value objects, never mutated in place.
- When an API field name differs from the SDK dataclass field name, perform the conversion inside the collection parser (`_parse_*` functions) without changing the SDK's public interface. Magic values (such as `"-1"` / `"0"` / `""`) are always converted to `None` via the relevant `_parse_*` helper (e.g. `_parse_data_sizes()`, `_parse_int_or_none()`).
- **Null vs. Absent JSON Field Handling:** in a parser, use `raw.get(key) or T` instead of `raw.get(key, T)` for nested optional config blocks and for scalar fields whose default equals that type's falsy value; avoid `or T` for any other default (e.g. `True`, non-empty sentinels) without concrete evidence the field can be `null`. Applies to REST API response parsing only, not TOML config or environment variables; parenthesize `or` expressions inside comparisons or chained calls.
- Requests sent concurrently, one per item of a result (a plan, a storage, a location), go through `_concurrency._map_concurrently()`, which bounds how many are in flight; plain `asyncio.gather()` is for a fixed number of requests.
- The `host` parameter of the `APMClient` constructor only accepts a hostname or `host:port` (without scheme); the SDK automatically prepends `https://` internally.
- Write operations (`backup_now`, `cancel_backup`, `change_plan`, `retire`, etc.) return `None`, not a pollable Job object — this matches how the APM API itself models long-running operations (fire-and-forget); progress and history are queried separately via `apm.activities`.

### Serialization Convention (`to_dict()`)

Every response model dataclass in `models/` inherits `_Model` (`models/_base.py`), which implements `to_dict()` once and returns a JSON-safe dict. It serializes every dataclass field and every public `@property` of the instance's class, inherited ones included, so a new field or property needs no further step to appear in the output; name a property with a leading underscore to keep it internal. Values are converted by type: enum → `.value`, `datetime`/`date` → ISO 8601, `time` → `HH:MM`, nested model → its own `to_dict()`, list/tuple/dict → element-wise.

A model whose output differs from that declares the difference and does not override `to_dict()`:

- `_dict_exclude`: a `frozenset` of field and property names to leave out. A subclass that leaves out more extends its base's set: `_dict_exclude = Activity._dict_exclude | {"sandbox_vm_id"}`. Write it without an annotation.
- `_dict_extra()`: returns the entries to merge in last — a value that needs its own conversion, a renamed or restructured entry, a `kind` tag. Its values are converted by type like field values, so nested models go in as they are. An entry named like a field or property replaces its value in place; when the name is also in `_dict_exclude`, the entry goes to the end of the output instead. A subclass of a model that defines `_dict_extra()` starts from `super()._dict_extra()`.

Key order is part of the output.

`*Request` input types (and other write-only helpers such as `BackupCopyConfig`) do not inherit `_Model`: they are never returned by the API, so there is nothing to serialize, and several hold credentials. This is the single source of truth for semantic JSON serialization; CLI and MCP both build their output from it rather than each maintaining a separate field-mapping (see "Three-Layer Responsibility Separation" in the repository `CLAUDE.md`).

Every `APMError` subclass also has a `to_dict()` returning a JSON-safe dict of its semantic fields. Exceptions are not dataclasses (`Exception.__init__` isn't compatible with a dataclass-generated `__init__`), so it is hand-written: a subclass that adds fields returns `{**super().to_dict(), ...}`, and one that adds none needs no override. CLI and MCP own their exception → user-facing code/message mappings; the field *contents* come from `to_dict()`.

---

## Adding a New SDK Method or Field

### Add a collection method

1. Implement it in the relevant `collections/` module (see "Design Conventions" above). Any
   `{variable}` interpolated into a request path (as opposed to a fixed literal segment) must
   be wrapped with `_seg()` from `collections/_fields.py` — e.g. `f"/api/v1/foo/{_seg(some_id)}"`
   — so the value cannot introduce an extra path segment into the request URL. Enforced by
   `tests/unit/sdk/collections/test_path_segment_convention.py`. A request that the APM host
   passes on to one backup server (a tunnel method; the module docstring of `collections/_tunnel.py`
   says which operations are) is sent with `_tunnel_get()` / `_tunnel_post()` from that module, after
   adding its operation to the table there. Enforced by
   `tests/unit/sdk/collections/test_tunnel_route_convention.py`. If it sends or receives a
   field carrying a password, API key, encryption key, auth-bypass token, or bearer link, add
   that field's key name in lower case to `_SENSITIVE_EXACT_KEYS` in `_redact.py` so `debug=True` and
   `str(exc)` mask it. Enforced by `tests/unit/sdk/test_sensitive_key_convention.py`, which flags
   any new credential-shaped key name that is neither masked nor reviewed as safe.
2. If it introduces a new public name (enum, model, exception, collection, constant or function), export it via `sdk/__init__.py` + `__all__`, then run `grep -r "from synology_apm\.sdk\." packages/synology-apm-cli/src packages/synology-apm-mcp/src examples/` and confirm no output — CLI, MCP and examples must consume it via the top-level `synology_apm.sdk` package, never a submodule import.
3. Add exactly one `[[mapping]]` or `[[not_exposed]]` entry to `scripts/mcp_coverage.toml` — enforced by `make test`.
4. Add a unit test in `tests/unit/sdk/collections/` (see `tests/CLAUDE.md` for the request-contract + response-parsing conventions).
5. Add an integration test and record its cassette (`make record-integration-cassettes`).
6. Update `BEHAVIOR_REFERENCE.md` only for non-obvious behavior ("Collection Behavior Rules") or a new collection/access path ("Collection Map").
7. Update `packages/synology-apm-sdk/README.md`'s Quick Start / Developer Guide if user-facing usage changed.
8. Consider a matching call in `tests/smoke/sdk/phases/_<domain>.py`.
9. Regenerate the public surface snapshots (`tests/CLAUDE.md`, "Public surface guard").
10. Run `make test` and `make docs`.

### Add an enum or model field

1. Add the raw value to the enum's codec next to the collection's `_parse_*` parser, or define a
   codec there (`EnumCodec`, or `FallbackEnumCodec` when an unknown value has a member to stand for
   it; both in `_codec.py`) — it is the source of truth in both directions. Never send or compare an
   enum's `.name` or `.value`. Declare `filters` when the list filter takes other values than the
   response contains.
2. Add/extend the model dataclass with an Attributes docstring entry; a new response model inherits `_Model` (see "Serialization Convention"); export new types via `__all__`.
3. If the value is displayed, add the enum → display-string mapping in the CLI layer (never in the SDK).
4. Update every test that uses the changed dataclass as a fixture, add a representative instance to `tests/compat/representatives.py`, and regenerate and review the snapshots (`tests/CLAUDE.md`, "Public surface guard").
5. Update `BEHAVIOR_REFERENCE.md` ("Enum Definitions and API String Mapping") only if the mapping semantics are non-obvious, or to add a new codec to its location index.
6. Update `packages/synology-apm-sdk/README.md`'s Quick Start / Developer Guide if user-facing usage changed.
7. Run `make test` and `make docs`.

---

## APM Version Compatibility

This SDK targets both APM 1.2 and APM 2.0. Cross-version differences are handled with two
techniques, in order of preference:

1. **Dual-key emission** — for a confirmed field rename, send both the old and new key with
   the same value; APM ignores unrecognized keys. See `delete_scope_keys` in `collections/m365.py`.
2. **Reactive `NotSupportedError` fallback** — for a change dual-key emission can't express
   (a restructured body, a removed endpoint). Add only when a real HTTP 501 is reported
   against a supported version, never preemptively: catch `NotSupportedError` locally around
   the one affected call and fall back to the older request/response shape.

No generic version-detection framework exists, and none should be added speculatively.
`BackupServer.system_version` is a per-appliance field, not a manager API version, and is not
used for branching.

---

## Package Structure

The object model follows a `domain → collection → workload → version → location` hierarchy that
mirrors APM's resource relationships.

Two naming conventions let most files go uncommented below: every `collections/*.py` file
(except the private/entry-point ones called out explicitly) exports exactly one
`<Noun>Collection` class named for the file, e.g. `hypervisors.py` → `HypervisorCollection`;
a `models/*.py` file without a comment defines the single model class it is named for.

Keep this tree in sync when a source file is added, renamed, or removed under
`synology_apm/sdk/` — add an inline comment only when the file doesn't follow one of the two
naming conventions above.

```
synology_apm/sdk/
├── __init__.py              # Public API: APMClient, exceptions, enums, models, collections
├── client.py                # APMClient main entry point
├── exceptions.py            # All custom exception classes
├── _codec.py                # EnumCodec / FallbackEnumCodec: raw API value ↔ enum member tables (private)
├── _console.py              # How a sandbox VM's console is reached: access, retries, timeouts, VNC bridge; BinarySocket (private)
├── _redact.py               # Credential masking for debug output and str(APMError) (private)
├── _relay.py                # Local TCP relay to WebSockets, for the sandbox VNC bridge (private)
├── _vnc.py                  # Minimal VNC client for a sandbox screenshot, and PNG encoding (private)
├── _transport/              # Everything sent to the APM host and to sandbox consoles (private)
│   ├── session.py           # WebAPISession: connection state, login and re-login, API requests; Calls, what tests wrap or replace
│   ├── download.py          # Streaming a download to disk
│   ├── console.py           # Console link GET and WebSocket, on a client without cookies
│   ├── errors.py            # HTTP status, API error code and connection failure → exception; URL masking
│   └── trace.py             # Trace: request numbering and the debug=True output
├── enums.py                 # All Enum definitions (+ LISTED_VERSION_STATUSES)
├── config.py                # Config file read/write, keyring credential storage, resolve_connection() (shared with CLI/MCP)
├── models/
│   ├── _base.py             # _Model, the base of every response model, and its serializer (private)
│   ├── workload.py          # Workload base, MachineWorkload, M365Workload + M365*Info, GWSWorkload + GWS*Info, FileServer* config/request models
│   ├── list_result.py       # ListResult, the paginated result of list() methods
│   ├── location.py
│   ├── version.py           # WorkloadVersion, VersionLocation
│   ├── protection_plan.py   # ProtectionPlan + its policy/schedule/retention/backup-copy/task-config models and create requests
│   ├── retirement_plan.py   # RetirementPlan + retention policy and create request
│   ├── tiering_plan.py      # TieringPlan, TieringStatus + create request
│   ├── activity.py          # Activity, BackupActivity, RestoreActivity, ActivityLogEntry, M365ExportActivity
│   ├── backup_server.py
│   ├── hypervisor.py
│   ├── log.py               # APMActivityLog, DriveLog, ConnectionLog, SystemLog
│   ├── remote_storage.py    # RemoteStorage + per-type *StorageAddRequest/update/add-result models
│   ├── m365_auto_backup_rule.py  # M365AutoBackupRule, M365CollabServiceSetting, M365AutoBackupRuleListResult
│   ├── gws_auto_backup_rule.py   # GWSAutoBackupRule, GWSSharedDriveSetting, GWSAutoBackupRuleListResult
│   ├── m365_export.py       # M365ExportStartResult
│   ├── saas.py              # SaasApplication (base) + M365TenantInfo, GWSDomainInfo
│   ├── sandbox.py           # SandboxSettings (+ SandboxNetworkAdapter/SandboxDisk, with_changes()), SandboxResources (+ location/network), SandboxVncEndpoint, default_sandbox_name()
│   └── system.py            # SiteInfo, SiteStorageStats, WorkloadTypeStat, WorkloadUsageSummary
└── collections/
    ├── _auto_backup_rules.py  # Rule and settings requests shared by the M365 and GWS auto-backup rule collections (private)
    ├── _concurrency.py      # Concurrent requests, one per item, with a bound on how many are in flight (private)
    ├── _copy_status.py      # Backup-copy, tiering and verify status parsing + enum codecs (private)
    ├── _fields.py           # Response field readers (sizes, counts, timestamps), path segment and reference encoding (private)
    ├── _locations.py        # Remote storage destination lookup, LocationInfo building (private)
    ├── _lookup.py           # Lookup by ID, with not-found error mapping, and by name (private)
    ├── _pagination.py       # Iteration over the items of a list endpoint (private)
    ├── _plan_common.py      # _BasePlanCollection, the implementation of every plan collection, and _PlanSpec, what differs between them (private)
    ├── _saas_workloads.py   # _SaasWorkloads, the M365/GWS workload operations, and _SaasCategory, what differs per category (private)
    ├── _servers.py          # Backup server namespace → ID resolution (private)
    ├── _tunnel.py           # Requests routed to one backup server, and the operations that allow it (private)
    ├── _versions.py         # _VersionMixin, version lock request, version parsers (private)
    ├── _workload_common.py  # Workload references, list filters, SaaS status parsing, action preconditions (private)
    ├── machine.py           # MachineCollection (entry point) + MachineWorkloadCollection
    ├── machine_sandbox.py   # MachineSandboxCollection; private typed start pipeline (_VmSpec, _Repo, _Plan, _open_in_vm_body)
    ├── m365.py              # M365Collection (entry point) + M365WorkloadCollection
    ├── m365_auto_backup_rule.py
    ├── m365_mail_export.py  # ExchangeExportCollection, GroupExportCollection
    ├── gws.py               # GWSCollection (entry point) + GWSWorkloadCollection
    ├── gws_auto_backup_rule.py
    ├── protection_plans.py  # ProtectionPlanCollection, MachinePlanCollection, M365PlanCollection, GWSPlanCollection
    ├── _protection_plan_builders.py  # Protection Plan request-body builders (private)
    ├── _protection_plan_parsers.py   # Protection Plan response parsers + enum codecs (private)
    ├── retirement_plans.py
    ├── tiering_plans.py
    ├── saas.py
    ├── activities.py        # ActivityCollection, BackupActivityCollection, RestoreActivityCollection
    ├── _activity_parsers.py # Activity response parsers + enum codecs (private)
    ├── backup_servers.py
    ├── hypervisors.py
    ├── logs.py
    ├── system.py            # SystemCollection — internal helper behind get_site_info(); not exported
    └── remote_storages.py
```

The per-file comments name the primary types only; the authoritative list of public types is
`__all__` in `synology_apm/sdk/__init__.py` — every SDK-public type is exported there.
Consumers must always use `from synology_apm.sdk import ...` and must not import private submodule paths directly (e.g. `synology_apm.sdk.enums`, `synology_apm.sdk.models.workload`).

---

## Exception Hierarchy

The hierarchy is defined in `exceptions.py` — every class carries a docstring with its
attributes and trigger conditions (→ Sphinx API docs). This section records only what the
class list itself does not convey:

- `_ResourceError` is the shared base for every exception that carries `.resource_type` /
  `.resource_id`: `ResourceNotFoundError`, `InvalidOperationError`, `DuplicateWorkloadError`,
  `PlanNameConflictError`, `PlanInUseError`, `RemoteStorageAuthenticationError`,
  `RemoteStorageConflictError`, `RemoteStorageInUseError`, `RemoteStorageEncryptionMismatchError`. Tests must assert both
  fields via the shared `assert_resource_error` helper (see `tests/CLAUDE.md` "Exception
  attribute conventions").
- `ResourceNotReadyError` and `RemoteStorageUnmanagedCatalogError` extend bare `APMError` —
  they have **no** `.resource_type` / `.resource_id` (`RemoteStorageUnmanagedCatalogError`
  carries `vault_name` / `catalog_count` instead).
- `SandboxSettingsError` extends `ValueError` directly, **not** `APMError` — it reports a
  sandbox setting that is not allowed (a bad argument, not an APM error) and carries
  `.field` / `.other_field` instead of `error_code` / `response_body`. Like
  `KeyringUnavailableError` it is not in `ERROR_CODES`. Field contract:
  [Validation and SandboxSettingsError](BEHAVIOR_REFERENCE.md#validation-and-sandboxsettingserror).
- `KeyringUnavailableError` extends `RuntimeError` directly, **not** `APMError` — it signals
  a local OS-keyring failure (raised by `config.py`'s keyring helpers / `resolve_connection()`),
  not a REST API error, and carries no `error_code` / `response_body`.
- `OTPRequiredError` (two-factor authentication code required) and `OTPIncorrectError` (the
  supplied code was rejected) extend `APMError` directly — **not** `AuthenticationError`, even
  though both are conceptually authentication failures. `ERROR_CODES` keys must have no
  subclass relationships with each other (`classify_error()` does an exact `type()` lookup,
  not an `isinstance` walk), so a new auth-adjacent exception type is always a sibling of
  `AuthenticationError`, never a subclass. Who handles them: "Two-Factor Authentication (TOTP) /
  Trusted Devices" below.
- API errorCode → exception mappings are operation-specific and documented per collection in
  [`BEHAVIOR_REFERENCE.md`'s Collection Behavior Rules](BEHAVIOR_REFERENCE.md#collection-behavior-rules).
- `str(exc)` automatically appends formatted JSON when `response_body` has a value, with
  credential fields masked as in debug output (`response_body` itself is unmasked);
  `exc.message` always contains only a brief description and is unaffected by `response_body`.

### Trigger Conditions for NotManagementServerError

Raised by `connect()` when either holds:
- `GET /api/v1/infra/backup_server/me` returns 404 → the host is not an APM appliance
- The host is an APM backup server or Secondary Management Server, not the Primary Management Server

---

## Authentication Flow

The SDK authenticates through the legacy Synology WebAPI login endpoint (`/webapi/entry.cgi`).

1. `connect()` calls `GET /webapi/entry.cgi?api=SYNO.API.Auth&version=6&method=login&client=browser&session=webui&enable_syno_token=yes`, which sets the `id` HttpOnly session cookie.
   > **Warning:** Must use **GET + `version=6` + `client=browser`**. `POST + version=7 + format=cookie` returns an empty `id=` value, causing every subsequent business API call to respond with `HTTP 401`.
2. `connect()` then calls `GET /api/v1/infra/backup_server/me` to confirm the host is an APM appliance and to resolve `my_server` (see "Trigger Conditions for NotManagementServerError" above).
3. All business API requests rely on the `id` cookie. When the session expires, APM responds with `HTTP 401` (`{"message": "auth cookie failed"}`); the SDK re-authenticates once via step 1 and retries, raising `AuthenticationError` only if that also fails.
   Requests that expire together share one login: when it succeeds they all retry, and when it is
   rejected each raises that rejection without logging in again. After a connection error or
   timeout, the next waiting request logs in itself.
   A rejection that is about the account, its credentials or its trusted device
   (`LASTING_LOGIN_REJECTION_CODES` in `_transport/errors.py`) is kept, because repeated rejected
   logins can lock the account: every later request answered `HTTP 401` raises it without a login,
   until an explicit `connect()` succeeds. Requests that APM still answers are served as usual. A
   rejection with any other code is not kept, so a later `HTTP 401` tries the login again.
   No re-login starts while `connect()` is in progress, after it failed, or once `disconnect()`
   has begun; the request then raises `AuthenticationError`.
4. `disconnect()` calls `GET /api/v1/preference/logout`.

### Two-Factor Authentication (TOTP) / Trusted Devices

`WebAPISession`/`APMClient` accept optional `otp_code`/`device_id` constructor args, added to
the login request built in `WebAPISession._login_params()` (`_transport/session.py`):

- `otp_code` (+ `enable_device_token=yes`) is included only when supplied — a fresh,
  OTP-verified login that registers (or re-confirms) a trusted device. It is **one-shot**:
  `_do_login()` clears it in a `finally` block after the first attempt, so it is never resent
  on a later automatic 401 re-auth (a TOTP code can't be replayed, and resending it would risk
  a spurious `OTPIncorrectError` on a re-auth nobody is watching).
- `device_id` is included whenever known — **not** one-shot, resent on every login attempt
  including automatic re-auth. This is what lets 401 re-auth keep working for a two-factor
  account with no human present: the device token substitutes for the code.
- A successful `otp_code`-bearing login's response `data.did` is captured and exposed via the
  `device_id` property on both `WebAPISession` and `APMClient`.
- In a login response, codes `403` (two-factor code required) and `404` (code incorrect) raise
  `OTPRequiredError`/`OTPIncorrectError` respectively (`login_error()`, used only
  by `_do_login()`); every other auth code (119/400/401/402/406/407/430) raises plain
  `AuthenticationError`. The generic `api_error()` path, for business-API
  responses, raises plain `AuthenticationError` for every auth code, 403/404 included.

The SDK itself never solicits an `otp_code` interactively — that's synology-apm-cli's `config
set` command's job (the only place in this project that handles a two-factor prompt). Every
other consumer, including synology-apm-mcp, only ever supplies a previously-registered
`device_id` and treats `OTPRequiredError`/`OTPIncorrectError` as a hard failure.
