"""SaasCollection — collection interface for SaaS applications (Cloud Applications)."""
from __future__ import annotations

from typing import Any

from .._transport import WebAPISession
from ..enums import WorkloadCategory
from ..exceptions import ResourceNotFoundError
from ..models.list_result import ListResult
from ..models.saas import GWSDomainInfo, M365TenantInfo
from ._fields import _seg


class SaasCollection:
    """Lists all SaaS applications connected to APM (M365 + GWS).

    Accessed via APMClient.saas; should not be instantiated directly.
    """

    def __init__(self, session: WebAPISession) -> None:
        self._session = session

    async def get_m365_tenant(self, tenant_id: str) -> M365TenantInfo:
        """Fetch details for a specific M365 tenant.

        Args:
            tenant_id: Azure AD tenant UUID.

        Returns:
            M365TenantInfo with protected_data_bytes set to 0 (usage data is not available
            for this lookup).

        Raises:
            ResourceNotFoundError: The specified tenant was not found.
        """
        raw = await self._session.get(f"/api/v1/application/m365/tenant/{_seg(tenant_id)}")
        if not raw.get("isFound"):
            raise ResourceNotFoundError(
                f"M365 tenant '{tenant_id}' not found.",
                resource_type="M365TenantInfo",
                resource_id=tenant_id,
            )
        return _parse_m365_tenant(raw.get("data") or {}, default_id=tenant_id, with_usage=False)

    async def get_gws_domain(self, domain: str) -> GWSDomainInfo:
        """Fetch details for a specific GWS domain.

        Args:
            domain: Google Workspace domain.

        Returns:
            GWSDomainInfo for the domain.

        Raises:
            ResourceNotFoundError: The specified domain was not found.
        """
        return _parse_gws_domain(await _fetch_gws_domain(self._session, domain), default_domain=domain)

    async def list(
        self, keyword: str | None = None, limit: int = 500, offset: int = 0
    ) -> ListResult[M365TenantInfo | GWSDomainInfo]:
        """List all connected SaaS applications (M365 + GWS).

        Args:
            keyword: Name keyword (partial match).
            limit:   Maximum records to return (default 500).
            offset:  Pagination start offset (default 0).

        Returns:
            (list of M365TenantInfo / GWSDomainInfo (M365 first, GWS after), total count)
        """
        body: dict[str, Any] = {
            "offset": offset,
            "limit": limit,
            "m365First": True,
            "sortBy": "NAME_ASC",
        }
        if keyword:
            body["filter"] = {"cloudappKeyword": keyword}
        raw = await self._session.post("/api/v1/application/cloudapp", json=body)
        apps: list[M365TenantInfo | GWSDomainInfo] = [_parse_m365_tenant(entry) for entry in raw.get("m365") or []]
        apps.extend(_parse_gws_domain(entry) for entry in raw.get("gw") or [])

        # cloudapp endpoint returns total as string — server-side bug
        raw_total = raw.get("total")
        return ListResult(apps, int(raw_total) if raw_total is not None else None)


async def _fetch_gws_domain(session: WebAPISession, domain: str) -> dict[str, Any]:
    """Fetch the raw entry of a GWS domain; its "gwDomain" also holds the domain's global config.

    Raises:
        ResourceNotFoundError: The specified domain was not found.
    """
    raw = await session.get(f"/api/v1/application/gw/domain/{_seg(domain)}")
    if not raw.get("isFound"):
        raise ResourceNotFoundError(
            f"GWS domain '{domain}' not found.",
            resource_type="GWSDomainInfo",
            resource_id=domain,
        )
    entry: dict[str, Any] = raw.get("data") or {}
    return entry


def _parse_data_usage(raw: dict[str, Any]) -> int:
    """Protected data size of a raw tenant or domain."""
    return int((raw.get("dataUsageInfo") or {}).get("dataUsage") or 0)


def _parse_m365_tenant(entry: dict[str, Any], *, default_id: str = "", with_usage: bool = True) -> M365TenantInfo:
    """Convert a raw tenant entry.

    default_id stands in for a missing tenant ID. Without with_usage, protected_data_bytes is 0.
    """
    tenant = entry.get("tenant") or {}
    return M365TenantInfo(
        tenant_id=tenant.get("tenantId") or default_id,
        name=tenant.get("tenantName") or "",
        domain=tenant.get("tenantMail") or "",
        category=WorkloadCategory.M365,
        protected_data_bytes=_parse_data_usage(tenant) if with_usage else 0,
    )


def _parse_gws_domain(entry: dict[str, Any], *, default_domain: str = "") -> GWSDomainInfo:
    """Convert a raw domain entry; default_domain stands in for a missing domain."""
    gw_domain = entry.get("gwDomain") or {}
    domain = gw_domain.get("domain") or default_domain
    return GWSDomainInfo(
        domain=domain,
        name=gw_domain.get("domainName") or domain,
        domain_admin=gw_domain.get("adminEmail") or "",
        category=WorkloadCategory.GWS,
        protected_data_bytes=_parse_data_usage(gw_domain),
    )
