"""The resource kinds, in the order they depend on each other."""
from __future__ import annotations

import itertools
from collections.abc import Sequence
from typing import TypeVar

from .backup_servers import BackupServers
from .file_servers import FileServers
from .gws_rules import GWSAutoBackupRules
from .kind import ImportKind, Kind
from .m365_rules import M365AutoBackupRules
from .protection_plans import ProtectionPlans
from .remote_storages import RemoteStorages
from .retirement_plans import RetirementPlans
from .tiering_plans import TieringPlans

_T = TypeVar("_T")

# A stage uses what the stages before it created. The kinds of one stage are applied at the same time.
STAGES: tuple[tuple[type[Kind], ...], ...] = (
    (BackupServers, RemoteStorages),
    (ProtectionPlans, RetirementPlans, TieringPlans, FileServers),
    (M365AutoBackupRules,),
    (GWSAutoBackupRules,),
)

IMPORT_KINDS: tuple[type[ImportKind], ...] = tuple(
    kind for kind in itertools.chain.from_iterable(STAGES) if issubclass(kind, ImportKind)
)

# The values of the import's --type.
IMPORT_TYPES: tuple[str, ...] = tuple(kind.option for kind in IMPORT_KINDS)


def in_display_order(stages: Sequence[Sequence[_T]]) -> list[_T]:
    """The kinds of *stages* as tables and summaries list them: plans and file servers come first."""
    storages, plans, *rules = stages
    return list(itertools.chain(plans, storages, *rules))
