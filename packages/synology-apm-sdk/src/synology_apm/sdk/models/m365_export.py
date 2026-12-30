"""Models for M365 mailbox export."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ._base import _Model
from .version import VersionLocation, WorkloadVersion
from .workload import M365Workload


@dataclass(frozen=True)
class M365ExportStartResult(_Model):
    """Return value of ExchangeExportCollection.start() and GroupExportCollection.start().

    Attributes:
        execution_id:      Internal export task execution identifier; used by SDK methods only.
        ready_to_download: If True, the export is immediately available; call
                           get_download_url_by_ready_result() directly. If False, poll
                           get_activity_by_result() until status is READY_TO_DOWNLOAD,
                           then call get_download_url_by_activity().
        export_name:       PST filename used for this export.
        location:          Storage location from which this export was started.
        workload:          The M365Workload passed to start().
        version:           The WorkloadVersion passed to start().
    """
    execution_id: str
    ready_to_download: bool
    export_name: str
    location: VersionLocation
    workload: M365Workload
    version: WorkloadVersion

    _dict_exclude = frozenset({"execution_id", "location", "workload", "version"})

    def _dict_extra(self) -> dict[str, Any]:
        return {"workload_id": self.workload.workload_id, "version_id": self.version.version_id}
