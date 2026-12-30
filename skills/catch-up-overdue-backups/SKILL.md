---
name: catch-up-overdue-backups
description: "Find workloads with overdue or failed backups and trigger catch-up backups after user confirmation. Use when the user asks to catch up overdue backups or fix workloads that haven't backed up recently."
---

# Catch Up Overdue Backups

When the user asks to find workloads with overdue or failed backups and trigger catch-up:

See [apm-mcp-conventions](../apm-mcp-conventions/SKILL.md) for shared conventions this skill
relies on (list vs. get field completeness, pagination, permission modes).

1. Collect every active workload with `list_machine_workloads`, `list_m365_workloads` (per tenant and
   `workload_type`) and `list_gws_workloads` (per domain and `workload_type`), all pages. Call
   `list_protection_plans` for the schedule of each workload's plan (`plan.plan_id`).

2. Leave out the workloads whose `is_backing_up` is `true` or whose `status` is `queuing`, `backing_up`
   or `deleting`. From the rest, pick:
   - **Failed**: `status` `failed` or `partial`. A workload whose runs keep failing is found only here,
     since every backup renews its `last_backup_at`.
   - **Never backed up**: `status` `no_backups`.
   - **Overdue**: `last_backup_at` older than the plan's `policy.schedule.frequency` allows (`hourly`:
     2 hours, `daily`: 25 hours, `weekly`: 8 days), or than the user specifies. On a `manual` plan a
     workload is never overdue. For a machine workload, the plan's `tasks` entry of its `workload_type`
     replaces that schedule with its own `schedule.time_schedule` when its `use_main_schedule` is
     `false`.
   - **Canceled**: `status` `canceled`. Report these separately and trigger them only when the user asks.

3. Call `list_backup_activities` with `history=true`, `status=["failed", "partial"]`, `limit=500` and
   `since` at or before the oldest `last_backup_at` of the failed workloads picked, and at least 48 hours
   ago. Match its items to the picked workloads by `workload_id`. This also shows which
   canceled workloads failed before the cancellation.

4. For the failure reason, call `get_backup_activity` for the latest failed or partial activity of each
   workload and read the `message` of its `log_entries`. A failed workload may have no such activity: report its
   reason as unknown.

5. **Before triggering anything**, present the list to the user:
   - Workload name, type, plan and its schedule frequency, status, last backup time, failure reason
   - Ask: "Trigger immediate backup for all N workloads? (yes/no, or specify a subset)"

6. For each workload the user approves, call `backup_workload` with `workload` set to its `key`. It
   requires `operator` mode or higher.

7. After triggering, call `list_backup_activities` (without `history=true`) to show the
   queued/running activities and confirm the backups started. For a few workloads, pass
   `workload` = the `key` to list one workload's activities at a time.
   To cancel one of them, see
   [manage-running-jobs-and-version-locks](../manage-running-jobs-and-version-locks/SKILL.md).
