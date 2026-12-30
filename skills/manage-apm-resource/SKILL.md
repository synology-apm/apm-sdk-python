---
name: manage-apm-resource
description: "View, update, or remove a single existing APM resource — a remote storage, protection/retirement/tiering plan, file server, backup server's tiering-plan assignment, or M365/GWS auto-backup rule/collab settings. Use when the user asks to change, update, rotate, remove, or reassign a single already-existing resource (not a bulk import)."
---

# Manage an APM Resource

When the user asks to change, update, rotate, remove, or reassign settings on a specific
existing remote storage, protection/retirement/tiering plan, file server, backup server, or
M365/GWS auto-backup rule:

See [apm-mcp-conventions](../apm-mcp-conventions/SKILL.md) for shared conventions this skill
relies on — especially its **Resource identification**, **Update semantics** and **Destructive action
preview pattern** sections. Every tool that changes something here requires `admin` mode.

## Resolving the target resource

1. Find its id, or a file server's `key`, with the matching `list_*` tool.
2. Show the user the resource's current state. A listed plan or remote storage is already complete.
   For the others call `get_backup_server` with the id, or `get_workload` with the workload's `key`
   (for a file server, listed by `list_machine_workloads` with `workload_types=["fs"]`). M365/GWS auto-backup
   rules have no `get_*`/name field — match by `namespace` + `plan_id` from
   `list_m365_auto_backup_rules`/`list_gws_auto_backup_rules` to find the `uid`.

## Updating a resource

3. **Send only what changes** (see
   [apm-mcp-conventions](../apm-mcp-conventions/SKILL.md#update-semantics-send-only-what-changes)).
   The settings go in one object:

   | Tool | Addressed by | Object |
   |---|---|---|
   | `update_machine_protection_plan`, `update_m365_protection_plan`, `update_gws_protection_plan` (the one of the plan's `category`) | `plan_id` | `plan` |
   | `update_retirement_plan`, `update_tiering_plan` | `plan_id` | `plan` |
   | `update_remote_storage` | `storage_id` | `storage` |
   | `update_machine_file_server` | `workload` (its `key`) | `fs_config` |
   | `update_m365_auto_backup_rule` | `tenant_id`, `rule_uid` | `rule` |
   | `update_gws_auto_backup_rule` | `domain`, `rule_uid` | `rule` |

   Lists are replaced whole. To change part of one (add a path to a file server's
   `fs_config.selectors`, edit one of a plan's `tasks`), take the current list from step 2, edit it,
   and send the complete list.

   `update_remote_storage` needs the storage's credentials on every call: ask the user for them. To
   rotate the keys of a storage, `storage` is just
   `{"access_key": "<ask the user>", "secret_key": "<ask the user>"}`; for an `s3_compatible` or
   `active_protect_vault` storage, `trust_self_signed` is required too: `true` if its endpoint uses a
   self-signed certificate, else `false` (ask the user which). Only
   the credentials, the `endpoint` and an Azure `client_id` can change; a storage has no name to set and
   no description.

   When a file server's `login_user` changes, ask whether the password changes too: without
   `login_password` the stored one stays.

4. Present the exact before/after change to the user and confirm it before calling the `update_*`
   tool: the tool itself won't ask.

5. Call the `update_*` tool and report the result.

## Assigning a tiering plan to a backup server

`change_backup_server_tiering_plan` sets the tiering plan of a DP-type backup server. Resolve the
server's id with `list_backup_servers` and the plan's with `list_tiering_plans`, confirm the change
with the user, then call it. `tiering_plan_id: null` removes the current plan.

## Updating collaboration settings

`update_m365_collab_settings` (four services) and `update_gws_collab_settings` (Shared Drives only)
change a tenant's/domain's collaboration-service configuration, and
`update_gws_protected_account_types` whether unlicensed/archived accounts are auto-protected — see
[provision-apm-config](../provision-apm-config/SKILL.md) (stage g for M365, stages i and j for GWS)
for the parameters. Read the current settings with `list_m365_auto_backup_rules`/
`list_gws_auto_backup_rules` to show the user the change, then pass only the service that changes.

## Removing a resource

`delete_remote_storage`, `delete_protection_plan`, `delete_retirement_plan`,
`delete_tiering_plan`, `delete_m365_auto_backup_rule`, and `delete_gws_auto_backup_rule` all use
the
[destructive-action preview/confirm pattern](../apm-mcp-conventions/SKILL.md#destructive-action-preview-pattern).
Resolve the target's id first (per "Resolving the target resource" above).

`delete_remote_storage` fails if the storage is still referenced by a protection plan (as its Backup
Copy destination) or a tiering plan. The preview does not show this, only the confirmed call fails, so
check the destinations in `list_protection_plans` and `list_tiering_plans` before, and resolve or
reassign those references first (see
[provision-apm-config](../provision-apm-config/SKILL.md) for bulk reassignment, or the update
steps above for a single plan). A plan that is still in use cannot be deleted either: the
preview's `workload_count` (`server_count` for a tiering plan) shows how much is assigned to it —
reassign that first (see [reassign-or-retire-workload](../reassign-or-retire-workload/SKILL.md) for
workloads).

## See also

- [provision-apm-config](../provision-apm-config/SKILL.md) — for bulk-creating or updating many resources at once from a config description, rather than one specific resource
- [reassign-or-retire-workload](../reassign-or-retire-workload/SKILL.md) — the workload-level analog of this resource-level skill: moving a workload to a different plan, or retiring/deleting the workload itself
