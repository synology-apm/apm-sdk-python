"""The debug text of a session's HTTP traffic, on stderr (private module)."""
from __future__ import annotations

import itertools
import json
import sys
from typing import Any

_DEBUG_MAX_BODY = 4096  # response bodies longer than this are truncated


class Trace:
    """Numbers a session's requests and prints them.

    Every flow of the session takes its request ids here. A caller prints only while enabled,
    and masks credentials in what it passes.
    """

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled
        self._ids = itertools.count(1)

    def next_id(self) -> int:
        """Return the next request id, a per-session sequence number."""
        return next(self._ids)

    def request(
        self,
        req_id: int,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        body: Any = None,
        headers: dict[str, Any] | None = None,
    ) -> None:
        """Print HTTP request details to stderr as a single atomic block.

        req_id (see next_id()) is repeated on the matching response block so concurrent
        requests can be paired in the interleaved output.
        """
        lines = [f"\n\033[1;36m→ [#{req_id}] {method} {url}\033[0m"]
        if headers:
            lines.append(f"  \033[36mheaders:\033[0m {json.dumps(headers, ensure_ascii=False)}")
        if params:
            lines.append(f"  \033[36mparams:\033[0m {json.dumps(params, ensure_ascii=False, indent=2)}")
        if body is not None:
            body_str = json.dumps(body, ensure_ascii=False, indent=2)
            lines.append(f"  \033[36mbody:\033[0m {body_str}")
        sys.stderr.write("\n".join(lines) + "\n")

    def response(
        self,
        req_id: int,
        status: int,
        data: Any,
        *,
        method: str,
        url: str,
        duration: float,
    ) -> None:
        """Print HTTP response details to stderr as a single atomic block.

        Repeats req_id, method, and url so the line is self-contained when
        concurrent request/response blocks interleave; duration is seconds.
        """
        color = "\033[1;32m" if status < 400 else "\033[1;31m"
        lines = [f"  {color}← [#{req_id}] {status}\033[0m \033[2m{method} {url} ({duration:.2f}s)\033[0m"]
        if data is not None:
            body_str = json.dumps(data, ensure_ascii=False, indent=2)
            if len(body_str) > _DEBUG_MAX_BODY:
                body_str = body_str[:_DEBUG_MAX_BODY] + f"\n  ... (truncated, {len(body_str)} chars total)"
            lines.append(f"  \033[36mresponse:\033[0m {body_str}")
        sys.stderr.write("\n".join(lines) + "\n")
