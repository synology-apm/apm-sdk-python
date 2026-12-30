"""Streaming a download to disk (private module)."""
from __future__ import annotations

import asyncio
import contextlib
import os
import time
from collections.abc import Callable

import aiohttp

from ..exceptions import APIError
from .errors import CONNECTION_ERRORS, connection_error, masked_url, origin_of
from .trace import Trace

# download_file() batches network chunks up to this size before each threaded disk
# write, so a large download doesn't pay a thread-pool dispatch per 64KB network chunk.
_DOWNLOAD_WRITE_BUFFER_SIZE = 4 * 1024 * 1024


async def download_file(
    client: aiohttp.ClientSession,
    url: str,
    dest_path: str,
    on_progress: Callable[[int, int | None], None] | None,
    *,
    ssl: bool,
    base_url: str,
    trace: Trace,
) -> None:
    """Implement WebAPISession.download_file() on client, the login session's."""
    req_id = trace.next_id()
    start = time.monotonic()
    shown = masked_url(origin_of(url))  # the URL is a bearer link
    if trace.enabled:
        trace.request(req_id, "GET", shown)

    part_path = dest_path + ".part"
    try:
        async with client.get(
            url,
            ssl=ssl,
            # No total timeout (file size is unpredictable), but bound the
            # connect and per-read idle time so a stalled server cannot
            # hang the download forever.
            timeout=aiohttp.ClientTimeout(total=None, sock_connect=30, sock_read=300),
        ) as resp:
            if trace.enabled:
                trace.response(
                    req_id, resp.status, None,
                    method="GET", url=shown, duration=time.monotonic() - start,
                )
            if resp.status >= 400:
                raise APIError(
                    f"Download failed: HTTP {resp.status}",
                    error_code=resp.status,
                )
            total: int | None = int(resp.headers["Content-Length"]) if "Content-Length" in resp.headers else None
            downloaded = 0
            try:
                f = await asyncio.to_thread(open, part_path, "wb")
                try:
                    buffer = bytearray()
                    async for chunk in resp.content.iter_chunked(65536):
                        buffer.extend(chunk)
                        downloaded += len(chunk)
                        if on_progress is not None:
                            on_progress(downloaded, total)
                        if len(buffer) >= _DOWNLOAD_WRITE_BUFFER_SIZE:
                            await asyncio.to_thread(f.write, buffer)
                            buffer.clear()
                    if buffer:
                        await asyncio.to_thread(f.write, buffer)
                    if downloaded == 0:
                        raise APIError(
                            "Downloaded file is empty; the export may not be ready for download yet."
                        )
                    await asyncio.to_thread(f.flush)
                    await asyncio.to_thread(os.fsync, f.fileno())
                finally:
                    await asyncio.to_thread(f.close)
                os.replace(part_path, dest_path)
            except BaseException:
                # Remove the partial file so a subsequent attempt starts clean.
                with contextlib.suppress(OSError):
                    os.unlink(part_path)
                raise
    except CONNECTION_ERRORS as exc:
        raise connection_error(exc, base_url, url=url, context="Download") from None
