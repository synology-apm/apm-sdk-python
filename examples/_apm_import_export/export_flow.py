"""One run of the export: a loop over the resource kinds."""
from __future__ import annotations

import asyncio
import os
import sys

from _common import make_client, prompt_yes_no

from .credentials import write_template
from .document import write_document
from .kind import ExportContext, WithCredentials
from .registry import STAGES, in_display_order


async def run_export(
    output: str,
    concurrency: int,
    write_credentials_template: bool = True,
    yes: bool = False,
    profile: str | None = None,
) -> int | None:
    stages = [[kind() for kind in stage] for stage in STAGES]
    kinds = [kind for stage in stages for kind in stage]
    templates = [
        (kind, kind.credential_file, kind.credential_file.path_beside(output))
        for kind in in_display_order(stages)
        if write_credentials_template and isinstance(kind, WithCredentials)
    ]

    paths = [output, *(path for _, _, path in templates)]
    existing = await asyncio.to_thread(lambda: [path for path in paths if os.path.exists(path)])
    if existing:
        print("The following file(s) already exist and will be overwritten:", file=sys.stderr)
        for path in existing:
            print(f"  {path}", file=sys.stderr)
        if not yes and not await prompt_yes_no("Overwrite? [y/N] "):
            print("Aborted.", file=sys.stderr)
            return 1

    async with make_client(profile=profile) as apm:
        ctx = ExportContext(apm, asyncio.Semaphore(concurrency))
        print("Fetching index...", file=sys.stderr)
        await asyncio.gather(*(kind.fetch(ctx) for kind in kinds))
        sections = {kind: await kind.export(ctx) for kind in kinds}

    await asyncio.to_thread(write_document, output, [s for kind in kinds for s in sections[kind]])
    counts = [
        f"{len(section.entries)} {section.counted_as}"
        for kind in in_display_order(stages) for section in sections[kind]
    ]
    print(f"Exported {', '.join(counts)} → {output}", file=sys.stderr)

    for kind, file, path in templates:
        keys = sorted(kind.credential_keys())
        await asyncio.to_thread(write_template, file, path, keys)
        print(f"Wrote {file.label} credentials template: {path}  ({len(keys)} entries)", file=sys.stderr)
    return 0
