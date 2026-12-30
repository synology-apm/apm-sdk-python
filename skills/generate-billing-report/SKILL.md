---
name: generate-billing-report
description: "Compute backup charges per plan, server, workload type, tenant, or domain from protected data volume. Use when the user asks for a billing or chargeback report."
---

# Generate Billing Report

When the user asks to compute backup charges per workload group, server, or protection plan:

See [apm-mcp-conventions](../apm-mcp-conventions/SKILL.md) for shared conventions this skill
relies on (list vs. get field completeness, pagination, permission modes).

1. Ask for what the request leaves open: the pricing model (a rate per GB, per workload or per user)
   and whether retired workloads are billed.

2. Collect every workload, protected and retired: call each list tool below with both
   `is_retired=false` and `is_retired=true`, and collect all pages — a charge computed from a partial
   page silently undercounts.
   - `list_machine_workloads`
   - `list_m365_workloads`, once per tenant and `workload_type` (six types)
   - `list_gws_workloads`, once per domain and `workload_type` (five types)

   `list_saas_applications` lists the tenants and domains with their display `name`.

3. Group workloads by the dimension the user requests:
   - **By plan**: group on `plan.plan_id`, shown as `plan.name`
   - **By server**: group on `namespace`, shown as `backup_server.name`
   - **By type**: group on `workload_type` (vm, pc, exchange, mail, ...)
   - **By tenant/domain**: group on `tenant_id` (M365), shown as the tenant's display name, or `domain`
     (GWS)
   - **By user**: group on `info.user_principal_name` (M365) or `info.email` (GWS). One user has several
     workloads and counts once. Workloads whose `info.kind` is not `user`, and machines, belong to no
     user: report them apart.

4. For each group, sum `protected_data_bytes` (total protected data under management) — this is
   the only volume a per-GB charge is based on. `backup_copy_data_bytes` (data in a
   configured Backup Copy destination) is informational only; report it separately if the user
   wants visibility into secondary-copy storage, but don't fold it into the charge.

5. Compute each group's charge:
   - Per GB: `protected_data_bytes / 1024**3 * rate`
   - Per workload: number of workloads * rate
   - Per user: number of distinct users * rate

6. Present:
   - Summary table: group name | workload count | protected data (GB) | estimated charge
   - Sort by protected data descending
   - Include a totals row, and show retired workloads separately, billed or not
   - State the rate, that a GB is 1024**3 bytes, and the time of the report: the figures are a snapshot
     taken now, not the usage over a month
