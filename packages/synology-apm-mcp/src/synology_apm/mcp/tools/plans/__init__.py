"""Protection, retirement, and tiering plan tools."""
from __future__ import annotations

from synology_apm.mcp._registrar import ToolRegistrar
from synology_apm.mcp.tools.plans import protection, retirement, tiering


def register(registrar: ToolRegistrar) -> None:
    protection.register(registrar)
    retirement.register(registrar)
    tiering.register(registrar)
