"""What the m365 and gws CLI command test fixtures have in common."""
from __future__ import annotations

from typing import Any, Literal

from synology_apm.sdk import (
    GWSDomainInfo,
    GWSWorkload,
    M365TenantInfo,
    M365Workload,
    ProtectionPlan,
    RetirementRetentionPolicy,
)
from tests.unit.client_double import make_mock_client
from tests.unit.factories import make_retirement_plan

SAMPLE_RETIREMENT_PLAN = make_retirement_plan(
    plan_id="retire-plan-001",
    name="30-Day Archive",
    retention=RetirementRetentionPolicy(days=30, keep_latest_version=False),
    workload_count=1,
)


def make_saas_mock_apm(
    service: Literal["m365", "gws"],
    *,
    tenant: M365TenantInfo | GWSDomainInfo,
    workload: M365Workload | GWSWorkload,
    plan: ProtectionPlan,
) -> Any:
    """A client double whose service (``apm.m365`` or ``apm.gws``) holds one workload, and whose
    plan lookups return the given plan and SAMPLE_RETIREMENT_PLAN."""
    mock_apm = make_mock_client()
    mock_apm.saas.list.return_value = ([tenant], 5)
    workloads = getattr(mock_apm, service).workloads
    workloads.list.return_value = ([workload], 5)
    workloads.get.return_value = workload
    workloads.get_by_name.return_value = workload
    workloads.lock_version.return_value = None
    workloads.unlock_version.return_value = None
    workloads.change_plan.return_value = None
    mock_apm.retirement_plans.get.return_value = SAMPLE_RETIREMENT_PLAN
    mock_apm.retirement_plans.get_by_name.return_value = SAMPLE_RETIREMENT_PLAN
    mock_apm.plans.get.return_value = plan
    mock_apm.plans.get_by_name.return_value = plan
    return mock_apm
