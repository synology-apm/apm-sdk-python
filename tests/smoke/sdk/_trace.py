"""Install full-fidelity API trace recording on a WebAPISession instance.

Like tests/cassette_lib.py's install_recording(), it wraps the session's calls
(WebAPISession.wrap_calls()), but writes incrementally to a JSONL file and tags each line with the
current ctx.call() step via a contextvar, so concurrent asyncio.gather() calls are correctly
attributed.
"""
from __future__ import annotations

import contextvars
import json
import pathlib
from datetime import UTC, datetime
from typing import IO, Any

from synology_apm.sdk._transport import Calls, WebAPISession
from synology_apm.sdk.exceptions import APMError
from tests.cassette_lib import exc_to_record

from ._serialize import to_jsonable

current_step: contextvars.ContextVar[str] = contextvars.ContextVar("current_step", default="<setup>")


class _TracedCalls:
    """Calls that append one JSON line each to an open trace file."""

    def __init__(self, calls: Calls, f: IO[str]) -> None:
        self._calls = calls
        self._f = f
        self._seq = 0

    async def login(self) -> None:
        try:
            await self._calls.login()
        except APMError as exc:
            self._write({"kind": "login", "result": _exc_record(exc)})
            raise
        self._write({"kind": "login", "result": {"type": "data"}})

    async def request(self, method: str, path: str, *, _reauth: bool = True, **kwargs: Any) -> Any:
        params = kwargs.get("params")
        body = kwargs.get("json")
        try:
            data = await self._calls.request(method, path, _reauth=_reauth, **kwargs)
        except APMError as exc:
            self._write({
                "kind": "api", "method": method, "path": path,
                "params": to_jsonable(params), "body": to_jsonable(body),
                "result": _exc_record(exc),
            })
            raise
        self._write({
            "kind": "api", "method": method, "path": path,
            "params": to_jsonable(params), "body": to_jsonable(body),
            "result": {"type": "data", "status": None, "data": to_jsonable(data)},
        })
        return data

    def _write(self, record: dict[str, Any]) -> None:
        self._seq += 1
        record["seq"] = self._seq
        record["step"] = current_step.get()
        record["timestamp"] = datetime.now(UTC).isoformat()
        self._f.write(json.dumps(record, default=str) + "\n")
        self._f.flush()


def install_trace(session: WebAPISession, jsonl_path: pathlib.Path) -> IO[str]:
    """Append one JSON line per login and API request of session to jsonl_path.

    Returns the open file handle so the caller can close() it when done.
    """
    jsonl_path.parent.mkdir(parents=True, exist_ok=True)
    f: IO[str] = jsonl_path.open("a", encoding="utf-8")
    session.wrap_calls(lambda calls: _TracedCalls(calls, f))
    return f


def _exc_record(exc: APMError) -> dict[str, Any]:
    record = exc_to_record(exc, transform=to_jsonable)
    record["status"] = exc.error_code
    record.setdefault("response_body", None)
    return record
