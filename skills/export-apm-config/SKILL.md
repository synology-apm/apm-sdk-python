---
name: export-apm-config
description: "Export a structured snapshot of APM configuration (servers, storage, plans, hypervisors, file servers, M365/GWS tenants/domains and auto-backup rules) for audit or migration documentation. Use when the user asks to export, document, or snapshot the current APM setup."
---

# Export APM Configuration

When the user asks to export APM configuration, generate a configuration snapshot, or
document the current APM setup for auditing or migration purposes:

See [apm-mcp-conventions](../apm-mcp-conventions/SKILL.md) for shared conventions this skill
relies on (list vs. get field completeness, pagination, permission modes).

1. Collect all configuration objects in parallel:
   - `apm://site` — site info, external address
   - `apm://servers` — all backup servers
   - `apm://plans/protection` — all protection plans (machine + M365 + GWS)
   - `apm://plans/retirement` — all retirement plans
   - `apm://plans/tiering` — all tiering plans
   - `list_remote_storages` — remote storage destinations
   - `list_hypervisors` — registered hypervisors
   - `apm://saas-applications` — SaaS applications (M365 tenants + GWS domains)
   - `list_machine_workloads` with `workload_types=["fs"]` — file-server workloads
   - `list_m365_auto_backup_rules` for each tenant — M365 auto-backup rules and collab settings
   - `list_gws_auto_backup_rules` for each domain — GWS auto-backup rules, collab settings, and
     protected-account-types setting

   If the client cannot read resources, use `get_site_info` and the matching `list_*` tools. A
   resource holds at most 500 items: with `"truncated": true`, get the rest from the list tool.

2. Organize the output as a configuration document with sections:
   ```
   # APM Configuration Export
   ## Site
   ## Backup Servers (N)
   ## Remote Storage (N)
   ## Hypervisors (N)
   ## Protection Plans (N)
   ## Retirement Plans (N)
   ## Tiering Plans (N)
   ## File Server Workloads (N)
   ## M365 Tenants (N)
   ## M365 Auto-Backup Rules (N)
   ## GWS Domains (N)
   ## GWS Auto-Backup Rules (N)
   ```

3. For each section, include the key fields. Give every object's id beside its name, also where one
   object refers to another, because names are not unique:
   - Backup servers: `name`, `namespace`, `server_type`, `model`, `role` (`null` for a server that is
     not a management server), `status`, `tiering_plan_name`
   - Remote storage: `storage_type`, `endpoint`, `vault_name`, `account_name`, `client_id`,
     `encryption_enabled`
   - Hypervisors: `hostname`, `address`, `port`, `host_type`, `account`
   - Protection plans: name, `category`, `policy`, `is_immutable`, `backup_copy_policy`. For a snapshot
     meant to be provisioned again, add the description, `run_schedule_by_controller_time` and a machine
     plan's `tasks`, `backup_window`, `vm_config`, `pc_config`, `ps_config` and `db_config`.
   - Retirement plans: name, description, `retention`, `run_schedule_by_controller_time`
   - Tiering plans: name, description, `tiering_after_days`, `daily_check_time`, `destination`,
     `run_schedule_by_controller_time`
   - File server workloads: name, `fs_config`, backup server, plan
   - M365 auto-backup rules: tenant, rule scope (Exchange/OneDrive/Teams Chat), included
     group IDs, collab settings
   - GWS auto-backup rules: domain, rule scope (Mail/Calendar/Contact/Drive), included group
     IDs, Shared Drive collab setting, protected-account-types setting

4. End the document with what it leaves out:
   - The credentials to supply again, since the tools never return them: the keys of each remote
     storage (for the `azure_blob` types also `tenant_id`), the encryption key of an encrypted one, and
     the password of each file server and hypervisor.
   - Workloads other than file servers, with their plan assignments, and all backup data.

5. Present the export as a structured markdown document the user can save or share.
   Note the export timestamp so readers know when it was captured. This document is the config
   description that [provision-apm-config](../provision-apm-config/SKILL.md) takes as input.
