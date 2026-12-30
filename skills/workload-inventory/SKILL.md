---
name: workload-inventory
description: "Inventory all protected workloads (Machine + M365 + GWS) by type, status, and plan coverage. Use when the user asks for a workload count, full inventory, or summary of what's being backed up."
---

# Workload Inventory

When the user asks for an inventory of all protected workloads, a workload count by type,
or a summary of what is being backed up:

See [apm-mcp-conventions](../apm-mcp-conventions/SKILL.md) for shared conventions this skill
relies on (list vs. get field completeness, pagination, permission modes).

1. Call `list_machine_workloads` (limit=500) and collect all pages. Repeat with `is_retired=true`:
   each call lists either the protected or the retired workloads, never both.

2. Read `apm://saas-applications` to get all M365 tenants and GWS domains (filter to
   `category="m365"`/`category="gws"` respectively), then call `list_m365_workloads` for each
   tenant × workload type and `list_gws_workloads` for each domain × workload type to collect
   all M365/GWS workloads. Repeat each call with `is_retired=true` to also collect retired
   workloads. An application's `name` is the tenant's display name.

3. Read `apm://plans/protection` for the `workload_count` of each plan, which counts active workloads
   only.

4. Keep retired workloads apart and group the active machine workloads by:
   - `workload_type`: vm, pc, ps (physical server), fs (file server)
   - `status`: success, failed, partial, queuing, backing_up, canceled, no_backups, deleting

5. Group M365 workloads by `workload_type` (exchange, onedrive, chat, sharepoint, teams, group),
   tenant name, and `status`; group GWS workloads by `workload_type` (mail, calendar, contact,
   drive, shared_drive), domain, and `status`.

6. Present:
   - Machine workloads: count by type, count by status, % of active workloads whose last backup
     succeeded
   - M365/GWS workloads: count by tenant/domain, count by type
   - Plans: which plans cover the most workloads, any workloads without a plan
   - Retired workloads: count (exclude from main summary unless user asks)

   No tool lists machines, users or sites that were never added to APM. When the user asks what is not
   protected, say so and report instead: active workloads with status `no_backups`, those whose last
   backup failed or is old, and the workload types that have no active workload.

7. If the user asks for a specific workload, use
   `list_machine_workloads`/`list_m365_workloads`/`list_gws_workloads` with
   `keyword` to find it. The item already holds the workload's details.

8. If the request is scoped to a specific status (e.g. "show all failed backups", "which
   workloads still need verification") rather than a full inventory, skip steps 1-2's full
   listing and call the same list tools with that `status` filter (`["failed"]`). For a verification
   query, call `list_machine_workloads` with `verify_status` and `workload_types=["ps", "vm"]`.
