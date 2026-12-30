"""GWSCollection — entry collection for Google Workspace SaaS backup resources."""
from __future__ import annotations

from typing import Any

from .._codec import EnumCodec
from .._transport import WebAPISession
from ..enums import GWSWorkloadType, WorkloadCategory, WorkloadStatus
from ..models.list_result import ListResult
from ..models.protection_plan import ProtectionPlan
from ..models.retirement_plan import RetirementPlan
from ..models.workload import GWSInfo, GWSSharedDriveInfo, GWSUserInfo, GWSWorkload
from ._locations import _build_location_info
from ._saas_workloads import (
    _parse_saas_spec,
    _parse_saas_workload_fields,
    _SaasCategory,
    _SaasWorkloads,
)
from ._versions import _VersionMixin
from .gws_auto_backup_rule import GWSAutoBackupRuleCollection
from .protection_plans import GWSPlanCollection

_GWS_WORKLOAD_TYPE_CODEC = EnumCodec({
    "DRIVE":      GWSWorkloadType.DRIVE,
    "MAIL":       GWSWorkloadType.MAIL,
    "CONTACT":    GWSWorkloadType.CONTACT,
    "CALENDAR":   GWSWorkloadType.CALENDAR,
    "TEAM_DRIVE": GWSWorkloadType.SHARED_DRIVE,
})


def _parse_gws_workload(raw: dict[str, Any]) -> GWSWorkload | None:
    """Convert a single object from POST /api/v1/workload/gw_workload/list to the SDK model."""
    workload_type = _GWS_WORKLOAD_TYPE_CODEC.decode(raw.get("workloadType"))
    if workload_type is None:
        return None

    spec = _parse_saas_spec(raw)
    domain: str = raw.get("domain") or ""
    fields = _parse_saas_workload_fields(raw, WorkloadCategory.GWS)

    info: GWSInfo
    backup_user: str | None
    is_anomaly: bool
    if workload_type == GWSWorkloadType.SHARED_DRIVE:
        team_drive_info: dict[str, Any] = spec.get("teamDriveInfo") or {}
        info = GWSSharedDriveInfo(
            drive_id=team_drive_info.get("id") or "",
            drive_name=team_drive_info.get("name") or "",
        )
        name = team_drive_info.get("name") or ""
        backup_user_info: dict[str, Any] = raw.get("backupUserInfo") or {}
        backup_user = backup_user_info.get("mail") or None
        is_anomaly = bool(raw.get("isAnomaly") or False)
    else:
        user_info: dict[str, Any] = spec.get("userInfo") or {}
        info = GWSUserInfo(email=user_info.get("email") or "")
        name = user_info.get("name") or user_info.get("email") or ""
        backup_user = None
        is_anomaly = False

    return GWSWorkload(
        **fields,
        name=name,
        backup_server=_build_location_info(raw.get("backupServerInfo") or {}),
        backup_copy_destination=_build_location_info(raw.get("backupCopyServerInfo") or {}),
        workload_type=workload_type,
        domain=domain,
        info=info,
        backup_user=backup_user,
        is_anomaly=is_anomaly,
    )


def _identifier_of(workload: GWSWorkload) -> str | None:
    """The email of a user's workload; None for a shared drive, whose name is its display name."""
    return workload.info.email if isinstance(workload.info, GWSUserInfo) else None


_CATEGORY = _SaasCategory(
    resource_type="GWSWorkload",
    list_path="/api/v1/workload/gw_workload/list",
    batch_path="/api/v1/workload/gw_workload/batch",
    items_key="gwWorkloads",
    type_filter_keys=("gwWorkloadFilter", "gwWorkloadType"),
    type_codec=_GWS_WORKLOAD_TYPE_CODEC,
    scope_of=lambda workload: workload.domain,
    backup_scope_keys=(),
    change_plan_scope_keys=("domain",),
    delete_scope_keys=("primKey",),
    parse=_parse_gws_workload,
    identifier_of=_identifier_of,
)


class GWSWorkloadCollection(_VersionMixin):
    """Collection interface for managing Google Workspace SaaS backup Workloads.

    Accessed via APMClient.gws.workloads; should not be instantiated directly.
    """

    def __init__(self, session: WebAPISession) -> None:
        self._session = session
        self._shared = _SaasWorkloads(session, _CATEGORY)

    async def list(
        self,
        domain: str,
        workload_type: GWSWorkloadType,
        namespace: list[str] | None = None,
        plan: list[ProtectionPlan | RetirementPlan] | None = None,
        keyword: str | None = None,
        is_retired: bool = False,
        status: list[WorkloadStatus] | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> ListResult[GWSWorkload]:
        """List GWS Workloads of a given service sub-type for a domain.

        Args:
            domain:        Google Workspace domain (required).
            workload_type: Service sub-type to list (MAIL / DRIVE / CONTACT / CALENDAR / SHARED_DRIVE).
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
            (list of GWSWorkload, total count).

        Raises:
            ValueError: WorkloadStatus.RETIRED was passed in `status`.
        """
        return await self._shared.list(
            domain,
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
        domain: str,
        workload_type: GWSWorkloadType,
    ) -> GWSWorkload:
        """Fetch a GWS Workload by workload ID and backup server namespace.

        Args:
            workload_id:   Workload ID.
            namespace:     Backup server namespace.
            domain:        Google Workspace domain.
            workload_type: Service sub-type (MAIL / DRIVE / CONTACT / CALENDAR / SHARED_DRIVE).

        Raises:
            ResourceNotFoundError: No workload matches the given workload_id + namespace.
        """
        return await self._shared.get(workload_id, namespace, domain, workload_type)

    async def get_by_name(
        self,
        name: str,
        domain: str,
        workload_type: GWSWorkloadType,
        is_retired: bool = False,
    ) -> GWSWorkload:
        """Fetch a GWS Workload by name or email (keyword search + exact match).

        Returns the first workload whose display name, email, or shared drive name matches
        exactly (case-insensitive), without fetching further pages.

        Args:
            name:          Display name or email (exact match, case-insensitive).
            domain:        Google Workspace domain; required to scope the search.
            workload_type: Service sub-type (MAIL / DRIVE / CONTACT / CALENDAR / SHARED_DRIVE).
            is_retired:    True=retired only, False=protected workloads only (default).

        Raises:
            ResourceNotFoundError: No workload with an exact match was found.
        """
        return await self._shared.get_by_name(name, domain, workload_type, is_retired=is_retired)

    async def backup_now(self, workload: GWSWorkload) -> None:
        """Trigger an on-demand backup for a GWS Workload.

        Args:
            workload: GWSWorkload object (obtained via get()).

        Raises:
            InvalidOperationError: The workload is already retired.
            APIError: APM rejected the backup request.
        """
        await self._shared.backup_now(workload)

    async def cancel_backup(self, workload: GWSWorkload) -> None:
        """Cancel the running backup for a GWS Workload.

        Args:
            workload: GWSWorkload object (obtained via get()).

        Raises:
            InvalidOperationError: The workload is already retired.
            APIError: No backup in progress, or APM rejected the cancel request.
        """
        await self._shared.cancel_backup(workload)

    async def retire(
        self,
        workload: GWSWorkload,
        plan: RetirementPlan,
    ) -> None:
        """Retire a GWS Workload (apply a retirement policy; irreversible).

        Args:
            workload: GWSWorkload object (obtained via get(); must not be already retired).
            plan:     RetirementPlan object (obtained via apm.retirement_plans.get() or get_by_name()).

        Raises:
            InvalidOperationError: The workload is already retired, or APM rejected the
                retirement because the workload is in a state that does not allow it
                (e.g., still initializing).
        """
        await self._shared.retire(workload, plan)

    async def change_plan(self, workload: GWSWorkload, plan: ProtectionPlan | RetirementPlan) -> None:
        """Change the Protection Plan or Retirement Plan assigned to a GWS Workload.

        Args:
            workload: GWSWorkload object (obtained via get() or get_by_name()).
            plan:     ProtectionPlan (workload must not be retired, and its category must match
                      the workload's category) or RetirementPlan (workload must already be retired).

        Raises:
            InvalidOperationError: The plan type does not match the workload's retirement state,
                the plan's category does not match the workload's category, or APM rejected
                the change because the workload is in a state that does not allow it
                (e.g., still initializing).
        """
        await self._shared.change_plan(workload, plan)

    async def delete(self, workload: GWSWorkload) -> None:
        """Delete a GWS Workload from APM.

        Args:
            workload: GWSWorkload to delete. Active and retired workloads are both supported.
                      If the workload no longer exists, the call succeeds silently.

        Raises:
            InvalidOperationError: APM rejected the delete request.
        """
        await self._shared.delete(workload)


class GWSCollection:
    """Entry collection for Google Workspace SaaS backup resources.

    Accessed via APMClient.gws; should not be instantiated directly.
    Provides workloads, plans, and auto_backup_rules sub-collections.
    """

    def __init__(self, session: WebAPISession) -> None:
        self._workloads = GWSWorkloadCollection(session)
        self._plans = GWSPlanCollection(session)
        self._auto_backup_rules = GWSAutoBackupRuleCollection(session)

    @property
    def workloads(self) -> GWSWorkloadCollection:
        """Access the GWSWorkloadCollection."""
        return self._workloads

    @property
    def plans(self) -> GWSPlanCollection:
        """Access the GWSPlanCollection."""
        return self._plans

    @property
    def auto_backup_rules(self) -> GWSAutoBackupRuleCollection:
        """Access the GWSAutoBackupRuleCollection for managing auto-backup rules."""
        return self._auto_backup_rules
