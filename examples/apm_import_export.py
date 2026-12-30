#!/usr/bin/env python3
"""
Import and export APM infrastructure configuration as YAML.

Export writes all resources to a YAML file. Import creates or updates resources
on the target APM server; use --type to limit to a specific resource type.

YAML schema version: 1. Top-level keys:
  backup_servers, remote_storages, protection_plans, retirement_plans,
  tiering_plans, file_servers, saas_tenants, m365_auto_backup_rules,
  gws_domains, gws_auto_backup_rules.

backup_servers is a reference table (ref_key → backup server) used by plans and
file servers. remote_storages is a full config table — entries store connection
fields (endpoint, storage_type, vault_name, etc.) in addition to ref_key/name_or_id.
saas_tenants / gws_domains are reference tables (ref_key → tenant_id / domain) for
M365 tenants / GWS domains, referenced by tenant_ref / domain_ref in
m365_auto_backup_rules / gws_auto_backup_rules — see those sections' own comments
for the field-level schema.

Every reference table entry has a ref_key — stable in-YAML alias (backup_server_ref /
destination_ref / tenant_ref / domain_ref throughout the file); rename freely.
backup_servers/remote_storages entries are additionally resolved by name_or_id:
display name or UUID. UUID: exact match; not found is an error. Name: case-insensitive
match; not found is an error.

Informational comments before each entry are not read on import. To redirect
all plans from one server to another, change name_or_id in the single
ref-table entry; all backup_server_ref references remain unchanged.

On import, plans (protection, retirement, tiering) are matched by name_or_id:
UUID not found is an error; name not found triggers creation. File Servers are
matched by (host_ip, namespace, plan_ref). Plans with unresolvable backup copy
or tiering destinations are skipped with an error.

File Server credentials are not stored in this file. Import auto-discovers
<stem>.fs-credentials.csv (override: --fs-credentials). Required for new
workloads; existing workloads are updated without a password change if absent.

Remote storage credentials are not stored in this file. Import auto-discovers
<stem>.storage-credentials.csv (override: --storage-credentials). Required to
create or update remote storages; skipped if absent. endpoint is empty for
endpoint-free types (amazon_s3, amazon_s3_china, c2_object_storage, wasabi, azure_blob,
azure_blob_china).

Export generates pre-populated CSV credential templates by default;
suppress with --no-credentials-template.

Environment variables (see .env.example and examples/README.md):
    APM_HOST          hostname or IP (supports host:port)
    APM_USERNAME      account
    APM_PASSWORD      password
    APM_NO_VERIFY_SSL set to true to skip SSL verification
"""
from __future__ import annotations

from _apm_import_export import cli


def main() -> None:
    cli.main(__doc__)


if __name__ == "__main__":
    main()
