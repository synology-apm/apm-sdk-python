---
name: investigate-backup-failure
description: "Root-cause a single backup failure or a broader failure trend across workloads and backup servers. Use when the user asks why a backup failed, why backups are failing, or wants to review backup-server logs for errors."
---

# Investigate Backup Failure

When the user asks why a backup failed, or wants to understand recent backup failures for
a specific workload or across the environment:

See [apm-mcp-conventions](../apm-mcp-conventions/SKILL.md) for shared conventions this skill
relies on (list vs. get field completeness, pagination, permission modes).

1. **Identify the scope**:
   - If the user names a specific workload: find it with `list_machine_workloads` (or
     `list_m365_workloads`/`list_gws_workloads`) using `keyword`. The item already shows its current
     `status` and `last_backup_at`; keep its `key` for the calls below.
   - If the scope is broad ("why are backups failing?"): proceed to step 2 without
     filtering to a single workload.

2. Call `list_backup_activities` with `status=["failed", "partial"]` and the target time window
   (default: last 24 hours; "yesterday" as in the conventions' time filters). Use `history=true` and
   `limit=500`.
   - If investigating a specific workload, add `workload` = its `key`.

3. For each failed activity (up to 10 most recent), call `get_backup_activity` and read the
   `message` of its `log_entries`.

4. For each workload among them, call `list_backup_activities` with `workload` = its `key`,
   `history=true` and `since` 30 days ago. It shows whether the failure recurs and whether a later run
   succeeded. When the user named no workload, get the `key` as the
   [conventions](../apm-mcp-conventions/SKILL.md#resource-identification-ids-and-workload-keys-never-names)
   describe for an activity; for M365 and GWS, search first the service that the log messages point to.

5. Identify patterns:
   - **Same error across many workloads on one server**: server-level issue. An activity only
     exposes its `namespace`, not a server id — call `list_backup_servers` and match on
     `namespace` to find the server and its `status`.
   - **Single workload, recurring failures**: workload-level issue (agent, network, data).
   - **Single workload, first occurrence**: may be transient, above all if a later run succeeded.
   - **Large number of failures starting at the same time**: check `list_system_logs` and
     `list_activity_logs` on the relevant backup server (DP type only) for that window. If the
     pattern looks connectivity-related (timeouts, auth errors), also check
     `list_connection_logs`; if it looks storage-related (I/O errors, disk-full), also check
     `list_drive_logs`.

6. Present findings:
   - Failure count and affected workloads
   - Most common error messages (group identical messages)
   - Pattern assessment: server-wide, workload-specific, or transient; first occurrence or recurring,
     and whether a later run succeeded
   - Recommended action:
     - Server issue → check server health, network, disk
     - Workload issue → re-run the backup with `backup_workload` or review the workload's
       config
     - Transient → monitor next scheduled backup

7. If the user asks to re-trigger a failed backup, use `backup_workload` with the workload's `key`. It
   requires `operator` mode or higher.
