"""Shared fixtures for the m365 CLI command tests.

Imported explicitly (like tests.unit.cli.conftest) by the m365 command test
files; file-specific fixtures (group workloads, versions, export activities)
stay in their own test files.
"""
from __future__ import annotations

from typing import Any

from synology_apm.sdk import M365TenantInfo, M365Workload
from tests.unit.cli.commands._saas_fixtures import make_saas_mock_apm
from tests.unit.factories import make_exchange_workload, make_m365_tenant_info, make_saas_plan

TENANT_ID = "m365-tenant-uuid-001"

WORKLOAD_ID = "m365-wl-id-001"

WORKLOAD_UID = "m365-wl-uid-001"

NAMESPACE = "ns-m365-001"

SAMPLE_TENANT = make_m365_tenant_info(tenant_id=TENANT_ID, protected_data_bytes=0)

SAMPLE_WL = make_exchange_workload(workload_id=WORKLOAD_ID, namespace=NAMESPACE, tenant_id=TENANT_ID)

SAMPLE_PLAN = make_saas_plan()


def make_mock_apm(workloads: list[M365Workload] | None = None, tenant: M365TenantInfo | None = None) -> Any:
    """Build a mock APMClient with pre-configured return values."""
    mock_apm = make_saas_mock_apm("m365", tenant=SAMPLE_TENANT, workload=SAMPLE_WL, plan=SAMPLE_PLAN)
    mock_apm.saas.get_m365_tenant.return_value = tenant or SAMPLE_TENANT
    if workloads is not None:
        mock_apm.m365.workloads.list.return_value = (workloads, 5)
    return mock_apm
