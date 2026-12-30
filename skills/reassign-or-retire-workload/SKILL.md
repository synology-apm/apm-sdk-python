---
name: reassign-or-retire-workload
description: "Move a workload to a different protection or retirement plan, or take it out of protection entirely (retire to a retirement plan, or permanently delete). Use when the user asks to reassign a workload's plan, retire a workload, or delete a workload and its backup data."
---

# Reassign or Retire a Workload

When the user asks to move a workload to a different plan, retire it, or permanently delete it
and its backup data:

See [apm-mcp-conventions](../apm-mcp-conventions/SKILL.md) for shared conventions this skill
relies on — especially its **Destructive action preview pattern** section, which the retire and
delete steps below depend on. Every step that changes something requires `admin` mode.

1. Find the workload with `list_machine_workloads`/`list_m365_workloads`/`list_gws_workloads`
   (`keyword`; add `is_retired=true` to find a retired one). Its `key` is what every tool below takes
   as `workload`, whatever its category. When several share the name, show for each its
   `workload_type`, `plan.name`, `backup_server.name`, `last_backup_at` and, where set, `ip_address`,
   `inventory_name` or `info.label`, and let the user choose. Confirm you have the right one with
   `get_workload` before doing anything destructive.

## Reassigning to a different plan

2. Resolve the target plan's id: `list_protection_plans` for an active workload (the plan's
   `category` must be the workload's), `list_retirement_plans` for a retired one (`keyword`).
   Confirm the target plan's name with the user, then call `change_workload_plan` with the
   workload's `key` and the resolved `plan_id`. A plan that does not exist yet is created with
   [provision-apm-config](../provision-apm-config/SKILL.md).

## Retiring a workload

3. `retire_workload` moves the workload to a retirement plan and stops new backups, but keeps
   existing backup data under that plan's retention policy. Resolve the target retirement plan's id
   first (`list_retirement_plans`; if the user names no plan, show the list with each plan's
   `retention` and ask) and pass it as `retirement_plan_id`, then follow the
   [preview/confirm pattern](../apm-mcp-conventions/SKILL.md#destructive-action-preview-pattern);
   the preview names the workload and the retirement plan. A retired workload cannot return to active
   protection.

## Deleting a workload

4. `delete_workload` permanently removes the workload **and its backup data**. Follow the same
   preview/confirm pattern as retiring, and read the preview/warning back to the user verbatim before
   the `confirm=true` call.
   A `not_found` error means the workload is already gone: report that, there is nothing left to
   delete. After the confirmed call it is listed with `status` `deleting` until it is gone.

5. Report the outcome.

## See also

- [manage-apm-resource](../manage-apm-resource/SKILL.md) — the resource-level analog of this workload-level skill: updating or removing a plan/storage/file-server/auto-backup-rule rather than a workload
- [manage-running-jobs-and-version-locks](../manage-running-jobs-and-version-locks/SKILL.md) — for cancelling a running job or locking/unlocking a version, rather than reassigning or decommissioning the workload itself
