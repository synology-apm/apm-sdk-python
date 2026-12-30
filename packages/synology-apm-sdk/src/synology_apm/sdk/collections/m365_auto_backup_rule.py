"""M365AutoBackupRuleCollection — manage M365 auto-backup rules."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ..models.m365_auto_backup_rule import (
    M365AutoBackupRule,
    M365AutoBackupRuleListResult,
    M365CollabServiceSetting,
)
from ._auto_backup_rules import _BaseAutoBackupRuleCollection, _parse_rules


def _parse_collab_setting(raw: dict[str, Any]) -> M365CollabServiceSetting:
    return M365CollabServiceSetting(
        plan_id=raw.get("planId") or "",
        namespace=raw.get("namespace") or "",
    )


def _build_collab_setting(setting: M365CollabServiceSetting | None) -> dict[str, str]:
    if setting is None or not setting.enabled:
        return {"planId": "", "namespace": ""}
    return {"planId": setting.plan_id, "namespace": setting.namespace}


def _parse_rule(raw: dict[str, Any]) -> M365AutoBackupRule:
    rule_obj: dict[str, Any] = raw.get("autoBackupRule") or {}
    spec: dict[str, Any] = rule_obj.get("spec") or {}
    return M365AutoBackupRule(
        uid=raw.get("uid") or "",
        namespace=raw.get("namespace") or "",
        tenant_id=spec.get("tenantId") or "",
        plan_id=spec.get("backupPlanId") or "",
        exchange_group_ids=tuple(raw.get("exchangeGroupIds") or []),
        onedrive_group_ids=tuple(raw.get("onedriveGroupIds") or []),
        chat_group_ids=tuple(raw.get("chatGroupIds") or []),
    )


class M365AutoBackupRuleCollection(_BaseAutoBackupRuleCollection):
    """Collection interface for managing M365 auto-backup rules.

    Accessed via APMClient.m365.auto_backup_rules; should not be instantiated directly.

    Auto-backup rules have two independently-managed sections:

    - **User Services** (CRUD on per-plan rules): Exchange / OneDrive / Chat workloads
      are added automatically when their Azure AD group membership changes.
    - **Collaboration Services** (single settings object per tenant): Microsoft 365 Groups,
      SharePoint Sites, SharePoint Personal Sites, and Teams — all items of the enabled
      types are included automatically.
    """

    _rules_path = "/api/v1/application/m365/tenant/auto_backup_rule"
    _owner_key = "tenantId"

    async def list(self, tenant_id: str) -> M365AutoBackupRuleListResult:
        """Return all auto-backup rules and collaboration service settings for a tenant.

        Args:
            tenant_id: Azure AD tenant ID.

        Returns:
            M365AutoBackupRuleListResult containing user-service rules and per-type
            collaboration service settings. Rules pending deletion are excluded.
        """
        raw = await self._fetch_rules(tenant_id)
        return M365AutoBackupRuleListResult(
            rules=_parse_rules(raw, _parse_rule),
            group_exchange=_parse_collab_setting(raw.get("groupExchangeSetting") or {}),
            mysite=_parse_collab_setting(raw.get("mySiteSetting") or {}),
            sharepoint=_parse_collab_setting(raw.get("generalSiteSetting") or {}),
            teams=_parse_collab_setting(raw.get("teamsSetting") or {}),
        )

    async def create(
        self,
        tenant_id: str,
        namespace: str,
        plan_id: str,
        exchange_group_ids: Sequence[str] | None = None,
        onedrive_group_ids: Sequence[str] | None = None,
        chat_group_ids: Sequence[str] | None = None,
    ) -> None:
        """Create a new User Services auto-backup rule for an M365 tenant.

        A single rule associates one protection plan and one backup server with a set of
        Azure AD groups for Exchange, OneDrive, and/or Chat service types.

        Args:
            tenant_id:          Azure AD tenant ID.
            namespace:          Backup server namespace (= BackupServer.namespace).
            plan_id:            Protection plan ID to apply (= ProtectionPlan.plan_id).
            exchange_group_ids: Azure AD group IDs whose Exchange members are auto-protected.
            onedrive_group_ids: Azure AD group IDs whose OneDrive members are auto-protected.
            chat_group_ids:     Azure AD group IDs whose Chat members are auto-protected.
        """
        await self._create_rule(tenant_id, namespace, plan_id, {
            "exchangeGroupIds": exchange_group_ids,
            "onedriveGroupIds": onedrive_group_ids,
            "chatGroupIds": chat_group_ids,
        })

    async def update(
        self,
        rule: M365AutoBackupRule,
        plan_id: str | None = None,
        exchange_group_ids: Sequence[str] | None = None,
        onedrive_group_ids: Sequence[str] | None = None,
        chat_group_ids: Sequence[str] | None = None,
    ) -> None:
        """Update an existing User Services auto-backup rule.

        Only the supplied fields are changed; omit a parameter to keep its current value.

        Args:
            rule:               Existing rule to update (obtained via list()).
            plan_id:            Replacement protection plan ID, or None to keep current.
            exchange_group_ids: Replacement Exchange group IDs, or None to keep current.
            onedrive_group_ids: Replacement OneDrive group IDs, or None to keep current.
            chat_group_ids:     Replacement Chat group IDs, or None to keep current.
        """
        await self._update_rule(rule, plan_id, {
            "exchangeGroupIds": (exchange_group_ids, rule.exchange_group_ids),
            "onedriveGroupIds": (onedrive_group_ids, rule.onedrive_group_ids),
            "chatGroupIds": (chat_group_ids, rule.chat_group_ids),
        })

    async def delete(self, rule: M365AutoBackupRule) -> None:
        """Delete a User Services auto-backup rule.

        Args:
            rule: Rule to delete (obtained via list()).
        """
        await self._delete_rule(rule)

    async def update_collab_settings(
        self,
        tenant_id: str,
        group_exchange: M365CollabServiceSetting | None = None,
        mysite: M365CollabServiceSetting | None = None,
        sharepoint: M365CollabServiceSetting | None = None,
        teams: M365CollabServiceSetting | None = None,
    ) -> None:
        """Replace the Collaboration Services auto-backup settings for an M365 tenant.

        Replaces all four service-type settings atomically; any type not provided (or
        None) is set to disabled (empty plan). Pass the current M365CollabServiceSetting
        values from list() to preserve unmodified types.

        Args:
            tenant_id:     Azure AD tenant ID.
            group_exchange: Setting for Microsoft 365 Groups; None = disabled.
            mysite:        Setting for SharePoint Personal Sites; None = disabled.
            sharepoint:    Setting for SharePoint Sites; None = disabled.
            teams:         Setting for Teams; None = disabled.
        """
        await self._replace_collab_settings(tenant_id, {
            "groupExchangeSetting": _build_collab_setting(group_exchange),
            "mySiteSetting": _build_collab_setting(mysite),
            "generalSiteSetting": _build_collab_setting(sharepoint),
            "teamsSetting": _build_collab_setting(teams),
        })
