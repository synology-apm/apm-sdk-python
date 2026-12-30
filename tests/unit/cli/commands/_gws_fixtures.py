"""Shared fixtures for the gws CLI command tests.

Imported explicitly (like tests.unit.cli.conftest) by the gws command test
files; file-specific fixtures (shared drive workloads, versions) stay in
their own test files.
"""
from __future__ import annotations

from typing import Any

from synology_apm.sdk import GWSDomainInfo, GWSWorkload, WorkloadCategory
from tests.unit.cli.commands._saas_fixtures import make_saas_mock_apm
from tests.unit.factories import make_gmail_workload, make_gws_domain_info, make_saas_plan

DOMAIN_ID = "gwsdemo.example.com"

WORKLOAD_ID = "gws-wl-id-001"

WORKLOAD_UID = "gws-wl-uid-001"

NAMESPACE = "ns-gws-001"

SAMPLE_TENANT = make_gws_domain_info(domain=DOMAIN_ID, name=DOMAIN_ID, protected_data_bytes=0)

SAMPLE_WL = make_gmail_workload(workload_id=WORKLOAD_ID, namespace=NAMESPACE, domain=DOMAIN_ID)

SAMPLE_PLAN = make_saas_plan(plan_id="gws-plan-001", name="GWS Daily", category=WorkloadCategory.GWS)


def make_mock_apm(workloads: list[GWSWorkload] | None = None, tenant: GWSDomainInfo | None = None) -> Any:
    """Build a mock APMClient with pre-configured return values."""
    mock_apm = make_saas_mock_apm("gws", tenant=SAMPLE_TENANT, workload=SAMPLE_WL, plan=SAMPLE_PLAN)
    mock_apm.saas.get_gws_domain.return_value = tenant or SAMPLE_TENANT
    if workloads is not None:
        mock_apm.gws.workloads.list.return_value = (workloads, 5)
    return mock_apm
