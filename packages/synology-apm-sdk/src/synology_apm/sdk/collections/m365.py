"""M365Collection — entry collection for M365 SaaS backup resources."""
from __future__ import annotations

from typing import Any

from .._codec import EnumCodec
from .._transport import WebAPISession
from ..enums import M365WorkloadType, WorkloadCategory, WorkloadStatus
from ..models.list_result import ListResult
from ..models.protection_plan import ProtectionPlan
from ..models.retirement_plan import RetirementPlan
from ..models.workload import (
    M365GroupInfo,
    M365SiteInfo,
    M365TeamInfo,
    M365UserInfo,
    M365Workload,
)
from ._locations import _build_location_info
from ._saas_workloads import (
    _parse_saas_spec,
    _parse_saas_workload_fields,
    _SaasCategory,
    _SaasWorkloads,
)
from ._versions import _VersionMixin
from .m365_auto_backup_rule import M365AutoBackupRuleCollection
from .m365_mail_export import ExchangeExportCollection, GroupExportCollection
from .protection_plans import M365PlanCollection

_M365_WORKLOAD_TYPE_CODEC = EnumCodec({
    "USER_EXCHANGE":  M365WorkloadType.EXCHANGE,
    "USER_DRIVE":     M365WorkloadType.ONEDRIVE,
    "USER_CHAT":      M365WorkloadType.CHAT,
    "SITE":           M365WorkloadType.SHAREPOINT,
    "TEAMS":          M365WorkloadType.TEAMS,
    "GROUP_EXCHANGE": M365WorkloadType.GROUP,
})


def _parse_m365_workload(raw: dict[str, Any]) -> M365Workload | None:
    """Convert a single object from POST /api/v1/workload/m365_workload to the SDK model."""
    workload_type = _M365_WORKLOAD_TYPE_CODEC.decode(raw.get("workloadType"))
    if workload_type is None:
        return None

    spec = _parse_saas_spec(raw)
    tenant_id: str = spec.get("tenantId") or ""
    fields = _parse_saas_workload_fields(raw, WorkloadCategory.M365)

    info: M365UserInfo | M365SiteInfo | M365TeamInfo | M365GroupInfo
    if workload_type in (M365WorkloadType.EXCHANGE, M365WorkloadType.ONEDRIVE, M365WorkloadType.CHAT):
        user_info: dict[str, Any] = spec.get("userInfo") or {}
        info = M365UserInfo(user_principal_name=user_info.get("email") or "")
        name = user_info.get("userName") or user_info.get("email") or ""
    elif workload_type == M365WorkloadType.SHAREPOINT:
        site_info: dict[str, Any] = spec.get("siteInfo") or {}
        info = M365SiteInfo(
            site_url=site_info.get("url") or "",
            site_name=site_info.get("siteName") or "",
        )
        name = site_info.get("siteName") or ""
    elif workload_type == M365WorkloadType.TEAMS:
        team_info: dict[str, Any] = spec.get("teamInfo") or {}
        info = M365TeamInfo(
            team_id=team_info.get("id") or "",
            team_name=team_info.get("name") or "",
            web_url=team_info.get("webUrl") or "",
        )
        name = team_info.get("name") or ""
    else:  # GROUP_EXCHANGE
        group_info: dict[str, Any] = spec.get("groupInfo") or {}
        info = M365GroupInfo(
            group_id=group_info.get("id") or "",
            display_name=group_info.get("displayName") or "",
            mail=group_info.get("mail") or "",
        )
        name = group_info.get("displayName") or ""

    return M365Workload(
        **fields,
        name=name,
        backup_server=_build_location_info(raw.get("backupServerInfo") or {}),
        backup_copy_destination=_build_location_info(raw.get("backupCopyServerInfo") or {}),
        workload_type=workload_type,
        tenant_id=tenant_id,
        info=info,
    )


def _identifier_of(workload: M365Workload) -> str | None:
    """The UPN of a user's workload or the email of a group; None for a site or a team."""
    info = workload.info
    if isinstance(info, M365UserInfo):
        return info.user_principal_name
    if isinstance(info, M365GroupInfo):
        return info.mail
    return None


_CATEGORY = _SaasCategory(
    resource_type="M365Workload",
    list_path="/api/v1/workload/m365_workload",
    batch_path="/api/v1/workload/m365_workload/batch",
    items_key="m365Workloads",
    type_filter_keys=("m365WorkloadFilter", "m365WorkloadType"),
    type_codec=_M365_WORKLOAD_TYPE_CODEC,
    scope_of=lambda workload: workload.tenant_id,
    backup_scope_keys=("tenantId",),
    change_plan_scope_keys=("tenantId",),
    # APM's tenant identifier field name differs by server version; both are sent
    # so the request works against either.
    delete_scope_keys=("tenantId", "primKey"),
    parse=_parse_m365_workload,
    identifier_of=_identifier_of,
)


class M365WorkloadCollection(_VersionMixin):
    """Collection interface for managing M365 SaaS backup Workloads.

    Accessed via APMClient.m365.workloads; should not be instantiated directly.
    """

    def __init__(self, session: WebAPISession) -> None:
        self._session = session
        self._shared = _SaasWorkloads(session, _CATEGORY)

    async def list(
        self,
        tenant_id: str,
        workload_type: M365WorkloadType,
        namespace: list[str] | None = None,
        plan: list[ProtectionPlan | RetirementPlan] | None = None,
        keyword: str | None = None,
        is_retired: bool = False,
        status: list[WorkloadStatus] | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> ListResult[M365Workload]:
        """List M365 Workloads of a given service sub-type for a tenant.

        Args:
            tenant_id:     Azure AD tenant ID (required).
            workload_type: Service sub-type to list (EXCHANGE / ONEDRIVE / etc.).
            namespace:     Return only workloads on one or more backup servers (OR logic; =
                           workload.namespace). A namespace with no matching backup server
                           contributes no matches rather than raising.
            plan:          Restrict results to workloads assigned to one of the given plans (OR logic).
            keyword:       Name keyword (partial match).
            is_retired:    True = retired only; False = protected workloads only (default).
            status:        Filter by one or more backup statuses (OR logic); None returns all statuses.
                           WorkloadStatus.RETIRED is not accepted here — use is_retired=True instead.
            limit:         Maximum records to return (default 500).
            offset:        Pagination start offset (default 0).

        Returns:
            (list of M365Workload, total count).

        Raises:
            ValueError: WorkloadStatus.RETIRED was passed in `status`.
        """
        return await self._shared.list(
            tenant_id,
            workload_type,
            namespace=namespace,
            plan=plan,
            keyword=keyword,
            is_retired=is_retired,
            status=status,
            limit=limit,
            offset=offset,
        )

    async def get(
        self,
        workload_id: str,
        namespace: str,
        tenant_id: str,
        workload_type: M365WorkloadType,
    ) -> M365Workload:
        """Fetch an M365 Workload by workload ID and backup server namespace.

        Args:
            workload_id:   Workload ID.
            namespace:     Backup server namespace.
            tenant_id:     Azure AD tenant ID.
            workload_type: Service sub-type (EXCHANGE / ONEDRIVE / etc.).

        Raises:
            ResourceNotFoundError: No workload matches the given workload_id + namespace.
        """
        return await self._shared.get(workload_id, namespace, tenant_id, workload_type)

    async def get_by_name(
        self,
        name: str,
        tenant_id: str,
        workload_type: M365WorkloadType,
        is_retired: bool = False,
    ) -> M365Workload:
        """Fetch an M365 Workload by name, UPN, or group email (keyword search + exact match).

        Returns the first workload whose display name, UPN, or group email matches
        exactly (case-insensitive), without fetching further pages.

        Args:
            name:          Display name, UPN, or group email (exact match, case-insensitive).
            tenant_id:     Azure AD tenant ID; required to scope the search.
            workload_type: Service sub-type (EXCHANGE / ONEDRIVE / etc.).
            is_retired:    True=retired only, False=protected workloads only (default).

        Raises:
            ResourceNotFoundError: No workload with an exact match was found.
        """
        return await self._shared.get_by_name(name, tenant_id, workload_type, is_retired=is_retired)

    async def backup_now(self, workload: M365Workload) -> None:
        """Trigger an on-demand backup for an M365 Workload.

        Args:
            workload: M365Workload object (obtained via get()).

        Raises:
            InvalidOperationError: The workload is already retired.
            APIError: APM rejected the backup request.
        """
        await self._shared.backup_now(workload)

    async def cancel_backup(self, workload: M365Workload) -> None:
        """Cancel the running backup for an M365 Workload.

        Args:
            workload: M365Workload object (obtained via get()).

        Raises:
            InvalidOperationError: The workload is already retired.
            APIError: No backup in progress, or APM rejected the cancel request.
        """
        await self._shared.cancel_backup(workload)

    async def retire(
        self,
        workload: M365Workload,
        plan: RetirementPlan,
    ) -> None:
        """Retire an M365 Workload (apply a retirement policy; irreversible).

        Args:
            workload: M365Workload object (obtained via get(); must not be already retired).
            plan:     RetirementPlan object (obtained via apm.retirement_plans.get() or get_by_name()).

        Raises:
            InvalidOperationError: The workload is already retired, or APM rejected the
                retirement because the workload is in a state that does not allow it
                (e.g., still initializing).
        """
        await self._shared.retire(workload, plan)

    async def change_plan(self, workload: M365Workload, plan: ProtectionPlan | RetirementPlan) -> None:
        """Change the Protection Plan or Retirement Plan assigned to an M365 Workload.

        Args:
            workload: M365Workload object (obtained via get() or get_by_name()).
            plan:     ProtectionPlan (workload must not be retired, and its category must match
                      the workload's category) or RetirementPlan (workload must already be retired).

        Raises:
            InvalidOperationError: The plan type does not match the workload's retirement state,
                the plan's category does not match the workload's category, or APM rejected
                the change because the workload is in a state that does not allow it
                (e.g., still initializing).
        """
        await self._shared.change_plan(workload, plan)

    async def delete(self, workload: M365Workload) -> None:
        """Delete an M365 Workload from APM.

        Args:
            workload: M365Workload to delete. Active and retired workloads are both supported.
                      If the workload no longer exists, the call succeeds silently.

        Raises:
            InvalidOperationError: APM rejected the delete request.
        """
        await self._shared.delete(workload)


class M365Collection:
    """Entry collection for M365 SaaS backup resources.

    Accessed via APMClient.m365; should not be instantiated directly.
    Provides workloads, plans, exchange_export, group_export, and auto_backup_rules
    sub-collections.
    """

    def __init__(self, session: WebAPISession) -> None:
        self._workloads = M365WorkloadCollection(session)
        self._plans = M365PlanCollection(session)
        self._exchange_export = ExchangeExportCollection(session)
        self._group_export = GroupExportCollection(session)
        self._auto_backup_rules = M365AutoBackupRuleCollection(session)

    @property
    def workloads(self) -> M365WorkloadCollection:
        """Access the M365WorkloadCollection."""
        return self._workloads

    @property
    def plans(self) -> M365PlanCollection:
        """Access the M365PlanCollection."""
        return self._plans

    @property
    def exchange_export(self) -> ExchangeExportCollection:
        """Access the ExchangeExportCollection for Exchange mailbox PST export."""
        return self._exchange_export

    @property
    def group_export(self) -> GroupExportCollection:
        """Access the GroupExportCollection for Group mailbox PST export."""
        return self._group_export

    @property
    def auto_backup_rules(self) -> M365AutoBackupRuleCollection:
        """Access the M365AutoBackupRuleCollection for managing auto-backup rules."""
        return self._auto_backup_rules
