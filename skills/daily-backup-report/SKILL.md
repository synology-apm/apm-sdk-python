---
name: daily-backup-report
description: "Generate a backup status report for a time window (today, yesterday, or a date range), grouped by success/failed/in-progress. Use when the user asks for a backup status report or daily summary."
---

# Daily Backup Report

When the user asks for a backup status report for today, yesterday, or a specific date:

See [apm-mcp-conventions](../apm-mcp-conventions/SKILL.md) for shared conventions this skill
relies on (list vs. get field completeness, pagination, permission modes).

1. Determine the time window. Default: the last 24 hours. Compute ISO 8601
   `since`/`until` strings, with the time zone as the conventions' time filters say.

2. Call `list_backup_activities` twice with the computed `since`/`until` and `limit=500`: once with
   `history=true` for completed activities, and once with the default `history=false` for ongoing
   ones.

3. Group the activities by `status`:
   - **Success** (`success`)
   - **Failed** (`failed`, `partial`)
   - **In progress** (`queuing`, `backing_up`, `canceling`)
   - **Canceled** (`canceled`)

4. Pick the workloads that need attention, by `workload_id`: those whose latest activity in the window
   is failed or partial, and those with a failed or partial activity followed only by canceled ones.
   For the latest failed or partial activity of each, call `get_backup_activity` and read the
   `message` of its `log_entries`.

5. Present the report in this order:
   - The window and its time zone
   - Summary table: number of activities, not workloads, per status and workload type (VM, PC, PS,
     file server, M365, GWS)
   - Workloads that need attention: name, last error, last backup time, and whether only canceled runs
     followed the failure
   - Canceled activities (if any): name, `started_at`
   - In-progress workloads (if any): name, started_at
   - Overall health assessment: "All backups succeeded", "N failures need attention", etc.

6. If the user asks to trigger catch-up backups for failed workloads, use the
   `catch-up-overdue-backups` skill.
