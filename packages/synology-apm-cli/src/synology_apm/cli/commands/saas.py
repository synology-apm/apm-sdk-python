"""synology-apm-cli saas — SaaS application (Cloud Application) management commands."""
from __future__ import annotations

import typer

from synology_apm.cli._async import run_async
from synology_apm.cli._columns import SAAS_APPLICATION_COLUMNS, saas_application_to_csv_row
from synology_apm.cli._display import print_list_footer
from synology_apm.cli._helpers import apm_session
from synology_apm.cli._options import (
    LIMIT_OPTION,
    LIST_OUTPUT_OPTION,
    OFFSET_OPTION,
    PAGE_ALL_OPTION,
    SEARCH_OPTION,
    VERBOSE_OPTION,
)
from synology_apm.cli._render import build_table
from synology_apm.cli.output import ListOutputFormat, console, dispatch_paginated_list
from synology_apm.sdk import SaasApplication

app = typer.Typer()


# ── synology-apm-cli saas list ─────────────────────────────────────────────────────────

@app.command("list")
@run_async
async def saas_list(
    ctx: typer.Context,
    search: str | None = SEARCH_OPTION,
    limit: int = LIMIT_OPTION,
    offset: int = OFFSET_OPTION,
    page_all: bool = PAGE_ALL_OPTION,
    output: ListOutputFormat = LIST_OUTPUT_OPTION,
    verbose: bool = VERBOSE_OPTION,
) -> None:
    """List all connected SaaS applications (M365 + GWS)."""
    async with apm_session(ctx) as apm:
        result = await dispatch_paginated_list(
            lambda off, lim: apm.saas.list(keyword=search, limit=lim, offset=off),
            limit=limit, offset=offset, page_all=page_all, output=output,
            to_dict=SaasApplication.to_dict, to_csv_row=saas_application_to_csv_row,
        )

    if result is None:
        return

    applications, total = result
    console.print(build_table(SAAS_APPLICATION_COLUMNS, applications, verbose=verbose))
    print_list_footer(console, len(applications), total, offset)
