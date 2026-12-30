---
name: analyze-storage-capacity
description: "Analyze APM storage usage and capacity across backup servers and remote/tiered storage, and flag servers approaching capacity. Use when the user asks about storage usage, capacity planning, or which servers are full."
---

# Analyze Storage Capacity

When the user asks to analyze storage usage, plan capacity, or understand how much space is
being used:

See [apm-mcp-conventions](../apm-mcp-conventions/SKILL.md) for shared conventions this skill
relies on (list vs. get field completeness, pagination, permission modes).

1. Read the `apm://site` resource for site-level storage totals
   (`site_storage.logical_backup_data_bytes`, `site_storage.physical_backup_data_bytes`).

2. Call `list_backup_servers` to get per-server storage:
   - `storage_total_bytes`, `storage_used_bytes`, and `storage_usage_pct`, which is unknown rather than 0
     when `storage_total_bytes` is `null`
   - `backup_data_reduction_ratio`: the percentage saved, not logical / physical
   - `status`: the figures of a `disconnected` server may be stale
   - `tiering_plan_name`, and `tiering_status` with what is still waiting to be tiered
     (`pending_version_count`, `remaining_bytes`)

3. Call `list_remote_storages` to get remote/tiered storage usage:
   - `status`, `used_bytes`, `remaining_bytes` per destination.

4. Call `list_tiering_plans` to understand what tiering policies are active:
   - `tiering_after_days`, `daily_check_time`, destination storage.

5. If the user asks when a server will be full, estimate its daily growth as one seventh of the summed
   `data_transferred_bytes` of the last 7 days' backup activities (`list_backup_activities` with
   `history=true` and `namespaces` = the server's `namespace`). This is an upper bound, because deleted
   versions are not visible: present the result as "not before".

6. Present:
   - Per-server capacity bar (used / total, % full), data reduction, and `status`
   - Remote storage: `status`, used and remaining space
   - Tiering: plan and pending data per server
   - Servers approaching capacity (>80% used): flag as needing attention
   - Recommendation: enable tiering (needs `admin` mode), add storage, or retire old workloads

7. If the user asks about specific workload storage, call
   `list_machine_workloads`/`list_m365_workloads`/`list_gws_workloads` and sort by
   `protected_data_bytes` descending to identify the largest consumers. There is no server-side
   sort: collect all pages before sorting.
