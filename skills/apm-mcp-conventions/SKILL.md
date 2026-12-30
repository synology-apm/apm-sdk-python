---
name: apm-mcp-conventions
description: "Shared conventions for the synology-apm-mcp tools: list vs. get field completeness, pagination, permission modes, workload keys, update semantics, and plan object formats. Not a task itself — load this when another apm-mcp skill points here, or when writing a new skill that touches plans, activities, or mode-gated tools."
---

# APM MCP Shared Conventions

Cross-cutting behavior of the synology-apm-mcp tools, which the workflow skills rely on.

## List vs. get field completeness

`list_*` tools return only references to related objects: a workload's `plan` holds just `plan_id`,
`name` and `kind` (`"protection"` or `"retirement"`). An item of `list_protection_plans` has the
schedule and every other setting that `get_protection_plan` returns.

A listed activity shows `log_entries: null`. `get_backup_activity` and `get_restore_activity` return
the entries, each with its detail text in `message`; `get_restore_activity` with `include_logs=false`
leaves them out. Items of the server log tools (`list_system_logs` and the like) carry their text in
`description`.

**Rule of thumb**: don't call `get_*` for every item of a list by default. Do so only when the user
asks for a field the list leaves out (e.g. "why did each of these backups fail?"), or when there are
only a handful of items.

## Pagination convention

- `list_*` tools accept `limit` (at least 1) and `offset` (0 or more) and return
  `{items, total, truncated?}`. `truncated: true` appears only when there are more results: keep
  paging with `offset` until it is gone. `total` is the full count, except for `list_activity_logs`,
  where it is always `null`.
- `list_remote_storages` and `list_hypervisors` have no paging and return everything at once. The two
  `list_*_auto_backup_rules` tools return one object with all the rules and the related settings.
- For activity queries (`list_backup_activities`, `list_restore_activities`), `history` is a
  mode switch, not an additive filter: the default (`false`) returns only ongoing/queued
  activities, `history=true` only completed ones. A query for both takes two calls.
- `limit=500` is the usual choice for "capture everything" queries.

## Time filters

`since` / `until` take an ISO 8601 date or date and time. Without a UTC offset the value is read as
UTC, so convert a window given in the user's local time, or write its offset
(`2026-07-14T00:00:00+08:00`). Relative forms such as "24h" are not accepted.

A day the user names ("yesterday") is the calendar day in the time zone they give, or in UTC when they
give none. Say in the answer which zone was used.

## What the fields mean

- **Workload**: `status` and `last_backup_at` are those of the last backup, whatever its result: a
  failed or canceled one moves both. Before the first backup they are `no_backups` and `null`.
- **Activity**: `workload_type` is `machine_vm`, `machine_pc`, `machine_ps` or `machine_fs` where the
  workload tools say `vm`, `pc`, `ps` or `fs`, and just `m365` or `gws` for the other two categories.
  A started backup or export takes some seconds to appear in its list. A canceled backup or restore
  shows `canceling` for some seconds before it leaves the ongoing list.
- **Sandbox activity**: `finished_at` and `duration_seconds` tell when the sandbox became ready, not
  when it ended.
- **Remote storage**: APM assigns the `name`, and there is no description. Identify a
  storage by `storage_type`, `endpoint` and `vault_name`. `remaining_bytes: null`, as for object
  storage, means unknown. The figures of a storage whose `status` is not `connected` mean nothing.
- An empty string (`plan_id`, `plan_name`, `account_name`) means none.

## Permission modes

`APM_MCP_MODE` gates which tools are registered, in this order (each tier adds to the one
before it):

| Mode | Adds |
|---|---|
| `readonly` | list/get queries only, `list_m365_exports` included — no mutations |
| `operator` | trigger/cancel backups, cancel activities, start and cancel M365 exports and get their download URLs, start sandboxes, view their screens, and open their consoles |
| `admin` | lock/unlock backup versions, retire/delete workloads and change their plans, every `create_*`, `add_*`, `update_*` and `delete_*` tool, assign tiering plans to backup servers |

A tool outside the current mode is not registered at all, so it is simply missing from your
tools. If a task needs one, tell the user which mode it requires — there's no way to escalate
mid-session.

## Errors

A failed call returns a JSON object with `error` (a code such as `not_found` or
`permission_denied`) and `message`. For `invalid_argument`, `argument` names the parameter at
fault, or the part inside it (`status[1]`, `plan.tasks[0].schedule`); a rejected sandbox setting
is named by `field` / `other_field` instead, and when several values do not fit together only
`message` may say which. Correct them and call again.

`permission_denied` means that the APM account of the server lacks the rights for the action. The
permission mode never causes it: report it and don't retry.

## Resource identification: ids and workload keys, never names

No tool — read or mutate — accepts a name as a lookup key. The only `name`-shaped parameters are
business fields you're writing (a plan's display `name`, `vault_name`, `export_name`, a sandbox's
`settings.name`).

To find a resource's id, call the matching `list_*` tool: `keyword` narrows plans, backup
servers, machine workloads, M365/GWS workloads, and SaaS applications server-side;
`list_remote_storages`/`list_hypervisors` have no `keyword` — scan the result yourself.

Names are not unique: workloads, plans and storages can share one. Present and confirm a resource with
the fields that tell it from its namesakes (a workload's `workload_type`, `plan.name` and
`backup_server.name`, a plan's `category`), ask the user when these do not decide it, and act on its
id or key.

`tenant_id` and `domain` come from `list_saas_applications`, whose `name` is the tenant's display name.
The `workload_type` values are in the schemas of `list_m365_workloads` and `list_gws_workloads`.

**Workloads are identified by their `key`.** Every workload from `list_machine_workloads`,
`list_m365_workloads`, `list_gws_workloads` or `get_workload` carries a `key` object:

```json
{
  "category": "m365",
  "workload_id": "123e4567-e89b-12d3-a456-426614174001",
  "namespace": "123e4567-e89b-12d3-a456-426614174002",
  "tenant_id": "123e4567-e89b-12d3-a456-426614174003",
  "workload_type": "exchange"
}
```

Pass that object unchanged as the `workload` argument of every tool that acts on one workload,
or that filters by one. Copy only `key`, not the whole workload, and never put one together
yourself: its fields differ by category. A backup version is identified by the workload's key plus
its `version_id`.

An activity shows `workload_id` and `workload_namespace` but no key. To act on its workload, find
the workload with the list tool of its category (`keyword` = the activity's `workload_name`) and
take the `key` of the item with the same `workload_id`. An M365 or GWS activity does not say which
service it backed up, so search each `workload_type` of the tenant or domain.

## Update semantics: send only what changes

A create or update tool takes one object (`plan`, `storage`, `rule`, `collab_settings`,
`shared_drive_setting`, `fs_config`) in the shape the matching `get_*` tool returns, or the
matching list tool for the rules and settings that have no `get_*`. Pass it as a JSON object, not
as a JSON-encoded string. Unknown fields are rejected.

An `update_*` tool acts on the first call, without a preview: confirm the change with the user before
calling it. On every one of them:

- **An omitted field keeps its current value**, at every depth. This `plan` changes one number and
  nothing else: `{"policy": {"retention": {"days": 60}}}`.
- **A given field replaces the current value.** Lists (`tasks`, `weekdays`, `selectors`, the
  group-id lists), `backup_window.allowed_hours` and a `destination` are replaced whole: give the
  complete new value, or `[]` to clear a list that may be empty.
- **`null` is a value**, accepted only where the `get_*` result can hold it, with the same meaning
  (`backup_copy_policy: null` turns Backup Copy off). Never pass `null` for "no change".

You don't have to fetch a resource before updating it. A `get_*` result may be edited and sent
back: read-only fields such as counts and status are ignored, and a value that repeats the current
one is always accepted, while an id or a field fixed at creation that differs from the resource's own
is rejected. An item of `list_protection_plans` may be edited and sent back in the same way.

What cannot be read cannot be kept, so three things don't follow the rule:

- **Remote storage credentials** are given on every `update_remote_storage` call: `access_key` and
  `secret_key`, or `tenant_id` and `client_secret` for the `azure_blob` types. (A file server's
  `login_password` does follow the rule: omitted keeps the stored one.)
- **`trust_self_signed`** of an `s3_compatible` or `active_protect_vault` storage is given on every
  `update_remote_storage` call: `true` if the endpoint's certificate is self-signed, else `false`. Ask
  the user if you don't know.
- **A plan destination that can no longer be read.** Updating a protection plan whose Backup Copy
  destination is gone fails until you give a new `backup_copy_policy`, or pass
  `discard_unreadable_backup_copy=true` to turn Backup Copy off; ask the user which. A tiering plan
  in that state needs a `destination`.

`update_gws_protected_account_types` takes its two flags as parameters instead of an object; the
flag you leave out keeps its value.

## Destructive action preview pattern

Every `delete_*` tool, plus `retire_workload` and `cancel_restore_activity`, takes a `confirm`
parameter. With `confirm=false` (the default) it changes nothing and returns a preview:
`{"preview": true, "action", "target", "warning"}`. With `confirm=true` it executes.
Cancelling a finished activity, or retiring an already retired workload, fails in the preview as it
would when confirmed.

**Always call once with `confirm=false` first**, show the returned preview/warning to the user,
and only call again with `confirm=true` after they explicitly approve, even if the user's request
already sounds like approval (e.g. "delete workload X"): the preview is what lets them catch a wrong
target before anything irreversible happens.

## Complex parameter formats: protection plans

`create_machine_protection_plan` / `update_machine_protection_plan`,
`create_m365_protection_plan` / `update_m365_protection_plan`, and
`create_gws_protection_plan` / `update_gws_protection_plan` take the same `plan` object, except
that the machine-only fields below stay out of an M365 or GWS plan. On create only `name` is
required; the defaults are 30 days of retention, daily at 02:00, and no Backup Copy. They hold field
by field: a `policy.schedule` without `start_time` still starts at 02:00, and a `policy.retention`
without `days` still has 30. The parts of `backup_copy_policy` have no such defaults. A wrong value or
combination fails the whole call; see "Errors" for how it is reported.

A complete `plan` for `create_m365_protection_plan`:

```json
{
  "name": "Daily Backup",
  "description": "Weekday backups, copied off site",
  "policy": {
    "retention": {
      "retention_type": "keep_advanced",
      "days": 30,
      "gfs": {"daily_versions": 7, "weekly_versions": 4, "monthly_versions": 12, "yearly_versions": 1}
    },
    "schedule": {
      "frequency": "weekly",
      "weekdays": ["monday", "tuesday", "wednesday", "thursday", "friday"],
      "start_time": "22:00"
    }
  },
  "backup_copy_policy": {
    "destination": {"is_remote_storage": true, "identifier": "123e4567-e89b-12d3-a456-426614174010"},
    "retention": {"retention_type": "keep_days", "days": 90},
    "schedule": {"frequency": "after_backup"}
  }
}
```

**`policy.retention`** — `retention_type` is `keep_all`, `keep_days` (needs `days`, at least 1),
`keep_versions` (needs `versions`, at least 1), `keep_advanced` (needs `gfs` with all four counts;
`days` and `versions` may be added, and on create an omitted `days` is 30 here too) or `none`.

**`is_immutable`** — a field of the plan itself, beside `policy`, not of `policy.retention`. `true`
needs `retention_type` `keep_days`.

**`policy.schedule`** — `frequency` is `manual`, `hourly`, `daily` or `weekly`. `weekly` needs at
least one of `weekdays`, written as full lowercase names (`"monday"`). `start_time` is `"HH:MM"`,
24-hour; for `hourly` only the minute counts.

**`backup_copy_policy`** — a second, independent copy with its own retention and schedule. `null`
means none. To turn it on, on create or on update, give all three parts:
- `destination`: `is_remote_storage: true` with a remote storage's `storage_id` as `identifier`, or
  `is_remote_storage: false` with a backup server's **`namespace`** (not its server id).
- `retention`: the same shape and rules as the main retention.
- `schedule`: `daily`, `weekly` or `after_backup`, which runs the copy right after each backup and
  needs no `start_time`. It does **not** accept `manual` or `hourly`.

Once Backup Copy is on, an update can change one part of it, e.g. a `plan` of
`{"backup_copy_policy": {"retention": {"days": 120}}}`.

### Machine plans only: per-workload-type tasks (`tasks`)

`tasks` is a list of objects that says what is backed up per machine type and OS. Omit it on
create (or pass `null`) to accept the six default tasks, each on the plan's schedule. On update,
omitting it keeps the current tasks, while a given list replaces all of them: to change one task,
take `tasks` from `get_protection_plan`, edit that entry, and send the whole list.

A list must contain **at least one entry for each of these 6 `(workload_type, os_type)` pairs** (a
partial list is rejected, not merged with defaults): `(pc, windows)`, `(pc, mac)`,
`(ps, windows)`, `(ps, linux)`, `(fs, none)`, `(vm, none)`. `fs`/`vm` take exactly one entry each
and no `scope`; `pc`/`ps` may have additional entries to back up different scopes independently.
The other fields of an entry, all optional:

| Field | Default | Meaning |
|---|---|---|
| `scope` | `null` | `entire_machine`, `system_volume` or `custom_volume`. State it for every `pc`/`ps` entry: left out, the task names no scope, not even `entire_machine`, which the default tasks use. Leave it out for `fs`/`vm` |
| `custom_volumes` | `[]` | The volumes, only with `scope` `custom_volume` |
| `include_external_drives` | `false` | Matters only with `scope` `entire_machine` |
| `include_boot_partition` | `true` | Matters only with `scope` `custom_volume` |
| `use_main_schedule` | `true` | `false` runs the task on its own `schedule`, which is then required |
| `schedule` | `null` | `time_schedule`, `event_trigger`, or both |

- `time_schedule` has the same shape as `policy.schedule`, without its defaults: give `frequency` and
  `start_time`.
- `event_trigger` is for `pc` tasks only: `on_sign_out`, `on_lock`, `on_startup` (at least one
  `true`) and `min_interval_seconds` (default 3600).

A `plan` for `create_machine_protection_plan` whose PC/Windows task has both a weekly schedule and
an event trigger, while the other five tasks follow the plan's schedule:

```json
{
  "name": "Daily Backup",
  "tasks": [
    {
      "workload_type": "pc", "os_type": "windows", "scope": "entire_machine", "use_main_schedule": false,
      "schedule": {
        "time_schedule": {"frequency": "weekly", "weekdays": ["monday", "wednesday", "friday"], "start_time": "09:00"},
        "event_trigger": {"on_sign_out": true, "on_lock": true, "min_interval_seconds": 1800}
      }
    },
    {"workload_type": "pc", "os_type": "mac", "scope": "entire_machine"},
    {"workload_type": "ps", "os_type": "windows", "scope": "entire_machine"},
    {"workload_type": "ps", "os_type": "linux", "scope": "entire_machine"},
    {"workload_type": "fs", "os_type": "none"},
    {"workload_type": "vm", "os_type": "none"}
  ]
}
```

### Machine plans only: backup window (`backup_window`)

The hours (0-23) in which backups may start, per day; `null` means any time. A `plan` with a window:

```json
{"backup_window": {"enabled": true, "allowed_hours": {"monday": [0, 1, 2, 3, 22, 23], "saturday": [0, 1, 2, 3, 4, 5]}}}
```

A day you leave out allows **no** backups, so `enabled: true` without any `allowed_hours` blocks
all of them. `allowed_hours` is replaced whole on update, and ignored while `enabled` is `false`, which
is the default on create. An update that sets a window on a plan without one must give `enabled`.

### Machine plans only: device settings (`vm_config`, `pc_config`, `ps_config`, `db_config`)

Four independent objects, each for the tasks of one machine type; `db_config` is for databases on
PS/VM workloads:

| Object | Fields and defaults |
|---|---|
| `vm_config` | `enable_app_aware_bkp` `true`, `enable_verification` `false`, `verification_video_duration_seconds` `120`, `enable_datastore_usage_detection` `false`, `datastore_min_free_space_percent` `10` |
| `pc_config` | `shutdown_after_backup` `false`, `wake_for_backup` `false`, `prevent_sleep_during_backup` `false` |
| `ps_config` | `enable_app_aware_bkp` `true`, `enable_verification` `false`, `verification_video_duration_seconds` `120`, `shutdown_after_backup` `false`, `wake_for_backup` `false`, `prevent_sleep_during_backup` `false` |
| `db_config` | `action_on_error` `continue` (or `stop`), `mssql_log_setting` `do_not_truncate` (or `truncate`), `oracle_log_setting` `do_not_delete` (or `delete`) |

- On create, a `vm_config`, `pc_config` or `ps_config` that is omitted or `null` means the default
  settings above, not "disabled". `db_config` is the exception: `null` or omitted turns database
  backup **off**; `{"db_config": {}}` turns it on with the defaults.
- On update, an omitted object, and an omitted field of a given one, keeps its current value: a
  `plan` of `{"vm_config": {"enable_verification": true}}` changes that switch only. `null` resets
  `vm_config`, `pc_config` or `ps_config` to the defaults, and turns database backup off for
  `db_config`. An object given where the current value is `null` takes the defaults above for what it
  leaves out, so `{"db_config": {}}` turns database backup on in an update too. An empty object where
  there are current settings changes nothing, and an update with nothing else in it is rejected.

## File servers: backup scope

`add_machine_file_server`/`update_machine_file_server` take the connection settings and the backup
scope in `fs_config`. The scope is `fs_config.selectors`, a list of `path` plus optional
`excluded_paths`; a `path` of `""` means the whole file server, which is also the default when
adding one. An `fs_config` for `add_machine_file_server` (`namespace` and `plan_id` are separate
parameters):

```json
{
  "host_ip": "192.0.2.50",
  "server_type": "smb",
  "login_user": "admin",
  "login_password": "<ask the user>",
  "selectors": [{"path": "Corp Share", "excluded_paths": ["tmp"]}, {"path": "Projects"}]
}
```

On update, omit `selectors` to keep the current scope. A given list replaces it whole, so to add
one path, take the current list from `get_workload`'s `fs_config.selectors`, append to it, and send
the complete list.
