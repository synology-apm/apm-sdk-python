"""Requests shared by the M365 and GWS auto-backup rule collections (private module).

Both products manage per-plan rules, each with one list of group IDs per service, below one
resource path, and one collaboration service settings object per tenant or domain. The
collections add their services' fields and parse the responses.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, ClassVar, TypeVar

from .._transport import WebAPISession
from ..models.gws_auto_backup_rule import GWSAutoBackupRule
from ..models.m365_auto_backup_rule import M365AutoBackupRule
from ._fields import _seg

_AutoBackupRule = M365AutoBackupRule | GWSAutoBackupRule
_RuleT = TypeVar("_RuleT", M365AutoBackupRule, GWSAutoBackupRule)


def _is_terminating(raw: dict[str, Any]) -> bool:
    """Return True if an M365/GWS auto-backup rule is pending deletion.

    Such a rule is still listed, with a non-empty deletionTimestamp, until a server-side finalizer
    has run.
    """
    rule_obj: dict[str, Any] = raw.get("autoBackupRule") or {}
    metadata: dict[str, Any] = rule_obj.get("metadata") or {}
    ts = metadata.get("deletionTimestamp") or "0"
    return ts not in ("", "0")


def _parse_rules(raw: dict[str, Any], parse_rule: Callable[[dict[str, Any]], _RuleT]) -> tuple[_RuleT, ...]:
    """Parse the rules of a list response, leaving out those pending deletion."""
    return tuple(parse_rule(r) for r in raw.get("rulesWithMetas") or [] if not _is_terminating(r))


class _BaseAutoBackupRuleCollection:
    """Rule and settings requests of one product.

    Not part of the public SDK API; use M365AutoBackupRuleCollection or GWSAutoBackupRuleCollection.
    """

    _rules_path: ClassVar[str]
    """Resource path of the product's rules."""

    _owner_key: ClassVar[str]
    """Request field naming the tenant or domain that rules and settings belong to."""

    def __init__(self, session: WebAPISession) -> None:
        self._session = session

    def _rules_url(self, identifier: str) -> str:
        """Path below the rules resource: a tenant's or domain's rules, or one rule."""
        return f"{self._rules_path}/{_seg(identifier)}"

    async def _fetch_rules(self, owner: str) -> dict[str, Any]:
        raw: dict[str, Any] = await self._session.get(self._rules_url(owner))
        return raw

    async def _create_rule(
        self, owner: str, namespace: str, plan_id: str, group_ids: Mapping[str, Sequence[str] | None],
    ) -> None:
        """Create a rule; group_ids maps each service's request field to its groups (None = no groups)."""
        await self._session.post(
            self._rules_path,
            json={
                "namespace": namespace,
                "ruleSpec": {self._owner_key: owner, "backupPlanId": plan_id},
                **{key: ids or [] for key, ids in group_ids.items()},
            },
        )

    async def _update_rule(
        self,
        rule: _AutoBackupRule,
        plan_id: str | None,
        group_ids: Mapping[str, tuple[Sequence[str] | None, tuple[str, ...]]],
    ) -> None:
        """Update a rule; group_ids maps each service's request field to (new groups or None, current groups)."""
        await self._session.put(
            self._rules_url(rule.uid),
            json={
                "namespace": rule.namespace,
                "backupPlanId": plan_id if plan_id is not None else rule.plan_id,
                **{key: new if new is not None else list(current) for key, (new, current) in group_ids.items()},
            },
        )

    async def _delete_rule(self, rule: _AutoBackupRule) -> None:
        await self._session.delete(self._rules_url(rule.uid), params={"namespace": rule.namespace})

    async def _replace_collab_settings(self, owner: str, settings: Mapping[str, Mapping[str, str]]) -> None:
        """Replace the collaboration service settings; settings maps each service's request field to its setting."""
        await self._session.put(f"{self._rules_path}/collab_service", json={self._owner_key: owner, **settings})
