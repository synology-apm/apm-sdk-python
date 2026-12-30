---
name: manage-running-jobs-and-version-locks
description: "Cancel an in-progress backup, restore, or M365 export job, or lock/unlock a specific backup version to control automatic retention cleanup. Use when the user asks to stop, pause, or cancel a running job, or to protect/release a specific backup version from deletion."
---

# Manage Running Jobs and Version Locks

When the user asks to stop or cancel a job that's currently running, or to protect (or release)
a specific backup version from automatic retention cleanup:

See [apm-mcp-conventions](../apm-mcp-conventions/SKILL.md) for shared conventions this skill
relies on (list vs. get field completeness, pagination, permission modes).

## Listing what is running

Call `list_backup_activities` and `list_restore_activities` without `history`; for one workload, pass its
`key` as `workload`. A running sandbox is among the restores, with `restore_type` `instant_sandbox`. Look
for running exports only when the user asks about exports: see
[export-m365-mailboxes](../export-m365-mailboxes/SKILL.md).

## Cancelling a running job

1. If the user names a workload rather than a specific job: find it with
   `list_machine_workloads`/`list_m365_workloads`/`list_gws_workloads`
   (`keyword`), then cancel its running backup with `cancel_workload_backup`, passing its `key` as
   `workload`. To stop a running restore, find its `activity_id` in the list above. If the user already
   knows the activity, cancel it directly by id with `cancel_backup_activity` or
   `cancel_restore_activity` instead — no workload lookup needed. To cancel an in-progress M365
   mailbox export instead, see [export-m365-mailboxes](../export-m365-mailboxes/SKILL.md)
   (`cancel_m365_export`) — a different job type, not covered here.
   `cancel_restore_activity` stops and deletes the VM of a sandbox, so it follows the
   [preview/confirm pattern](../apm-mcp-conventions/SKILL.md#destructive-action-preview-pattern);
   the other cancel tools act immediately.
2. All of these cancel tools require `operator` mode or higher.
3. Report the outcome. The cancel tools fail with `invalid_operation` when the job has already
   finished; that is not a problem to solve — just report it, with the final status when the
   message names one. `cancel_workload_backup` fails the same way when the workload has no ongoing
   backup; for a backup started only a moment ago, check `list_backup_activities` and call it
   again.

## Locking or unlocking a version

4. Find the workload as in step 1 and keep its `key`. List its versions with
   `list_workload_versions` (newest first) to find the target `version_id`. "The latest version" means
   the latest usable one: `status=["success", "partial"]` with `limit=1`. Show the user the version's
   `created_at` and `status` and have them confirm it: lock and unlock take effect at once, without a
   preview.
5. Call `lock_workload_version` with the `key` and the `version_id` to prevent the version from
   being auto-deleted by its plan's retention policy, or `unlock_workload_version` with the same
   arguments to release that hold and let normal retention apply again.
6. Both require `admin` mode.
7. Check `locked` with `get_workload_version` and that `version_id`, and report it with the version's
   `created_at`.

## See also

- [daily-backup-report](../daily-backup-report/SKILL.md), [catch-up-overdue-backups](../catch-up-overdue-backups/SKILL.md), [analyze-restore-activities](../analyze-restore-activities/SKILL.md) — likely places a stuck or unwanted running job first surfaces
- [reassign-or-retire-workload](../reassign-or-retire-workload/SKILL.md) — for moving a workload to a different plan or taking it out of protection entirely, rather than controlling one job or version
