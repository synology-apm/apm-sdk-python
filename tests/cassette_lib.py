"""Custom cassette system for the integration tests.

Records and replays the SDK's API calls through WebAPISession.wrap_calls().
pytest-recording supplies only the --record-mode option.

Cassette file format  tests/cassettes/<module>__<func>.json:
  {
    "interactions": [
      {"kind": "login"},
      {"kind": "api", "method": "GET", "path": "/api/v1/...",
       "params": {...}, "body": null, "headers": {...} | null,
       "result": {"type": "data", "data": {...}}},
      {"kind": "api", ...,
       "result": {"type": "error", "error_class": "ResourceNotFoundError",
                  "message": "...", "error_code": 404,
                  "resource_type": "unknown", "resource_id": ""}}
    ]
  }

An error result carries every attribute of the exception; response_body is left
out when the error has none (see exc_to_record()).
"""
from __future__ import annotations

import inspect
import json
import pathlib
from collections.abc import Callable, Iterable
from typing import Any

from synology_apm.sdk import exceptions
from synology_apm.sdk._redact import _redact
from synology_apm.sdk._transport import Calls, WebAPISession
from synology_apm.sdk.exceptions import APMError

CASSETTES_DIR = pathlib.Path(__file__).parent / "cassettes"

_LOGOUT_PATH = "/api/v1/preference/logout"

# Time-dependent query param keys, dropped from both sides before replay compares params.
VOLATILE_PARAMS: frozenset[str] = frozenset()


def cassette_path(nodeid: str) -> pathlib.Path:
    """Map a pytest node ID to a cassette file path."""
    # "tests/integration/test_workloads.py::test_list_returns_list"
    # -> "tests/cassettes/test_workloads__test_list_returns_list.json"
    parts = nodeid.split("::")
    module_stem = pathlib.Path(parts[0]).stem
    func_name = parts[-1]
    return CASSETTES_DIR / f"{module_stem}__{func_name}.json"


def orphan_cassettes(nodeids: Iterable[str]) -> list[str]:
    """Return the names of the cassette files that belong to none of the given tests."""
    owned = {cassette_path(nodeid) for nodeid in nodeids}
    return sorted(path.name for path in CASSETTES_DIR.glob("*.json") if path not in owned)


def exc_to_record(exc: APMError, *, transform: Callable[[Any], Any] = lambda x: x) -> dict[str, Any]:
    """Serialize an APMError to a JSON-safe record (shared with the SDK smoke-test trace).

    The record holds the class name and every attribute the exception carries, so new exception
    types are covered automatically. transform is applied to response_body (e.g. the smoke tool
    passes its to_jsonable), which is left out when the exception has none.
    """
    attributes = dict(vars(exc))
    response_body = attributes.pop("response_body")
    if response_body is not None:
        attributes["response_body"] = transform(response_body)
    return {"type": "error", "error_class": type(exc).__name__, **attributes}


def _record_to_exc(record: dict[str, Any]) -> APMError:
    """Rebuild the exception exc_to_record() serialized, or raise AssertionError naming its class."""
    name = record["error_class"]
    cls = getattr(exceptions, name, None)
    if not (isinstance(cls, type) and issubclass(cls, APMError)):
        raise AssertionError(f"Cassette: cannot rebuild {name}: not an APMError of synology_apm.sdk.exceptions")
    attributes = {k: v for k, v in record.items() if k not in ("type", "error_class")}
    accepted = inspect.signature(cls).parameters
    try:
        exc = cls(**{k: v for k, v in attributes.items() if k in accepted})
    except TypeError as err:
        raise AssertionError(f"Cassette: cannot rebuild {name}: {err}") from err
    # An attribute the constructor does not take is restored directly.
    vars(exc).update(attributes)
    return exc


class _Cassette:
    def __init__(self) -> None:
        self.interactions: list[dict[str, Any]] = []

    # ── Recording ────────────────────────────────────────────────────────────

    def push_login(self) -> None:
        self.interactions.append({"kind": "login"})

    def push_api(
        self,
        method: str,
        path: str,
        params: Any,
        body: Any,
        data: Any,
        exc: APMError | None,
        headers: Any = None,
    ) -> None:
        entry: dict[str, Any] = {
            "kind": "api",
            "method": method,
            "path": path,
            "params": params,
            "body": body,
            "headers": headers,
        }
        entry["result"] = exc_to_record(exc) if exc is not None else {"type": "data", "data": data}
        self.interactions.append(entry)

    def save(self, path: pathlib.Path) -> None:
        text = json.dumps({"interactions": self.interactions}, indent=2, default=str)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    # ── Replay ───────────────────────────────────────────────────────────────

    @classmethod
    def load(cls, path: pathlib.Path) -> _Cassette:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        c = cls()
        c.interactions = data["interactions"]
        return c

    def consume_login(self) -> None:
        """Consume the recorded login, which must be the next remaining entry."""
        if not self.interactions:
            raise AssertionError("Cassette exhausted: expected login")
        kind = self.interactions[0]["kind"]
        if kind != "login":
            raise AssertionError(f"Cassette: expected 'login', got {kind!r}")
        self.interactions.pop(0)

    def consume_api(
        self, method: str, path: str, params: Any = None, body: Any = None, headers: Any = None,
    ) -> Any:
        """Consume and replay the recorded entry for one API request.

        The request takes the first remaining entry with the same method and path whose
        params, body and headers also match, so concurrent requests may replay in a different
        order than recorded while identical requests replay in recorded order. Params are
        compared without the VOLATILE_PARAMS keys, and an entry recorded without a headers key
        matches any headers. A request that matches no entry raises AssertionError, naming the
        parts in which the nearest entry with the same method and path differs. Once the
        cassette is exhausted, a logout replays as an empty response.
        """
        if not self.interactions:
            if path == _LOGOUT_PATH:
                return {}
            raise AssertionError(f"Cassette exhausted: expected api({method} {path})")

        candidates = [
            i for i, entry in enumerate(self.interactions)
            if entry["kind"] == "api" and entry["method"] == method and entry["path"] == path
        ]
        if not candidates:
            next_entry = self.interactions[0]
            raise AssertionError(
                f"Cassette: no recorded entry for api({method} {path}); "
                f"next is {next_entry['kind']} {next_entry.get('method')} {next_entry.get('path')!r}"
            )
        request = {"params": params, "body": body, "headers": headers}
        mismatches = [(i, _mismatches(self.interactions[i], request)) for i in candidates]
        chosen = next((i for i, diff in mismatches if not diff), None)
        if chosen is None:
            _, nearest = min(mismatches, key=lambda item: len(item[1]))
            details = "; ".join(
                f"{part}: expected {_redacted(expected)!r}, got {_redacted(actual)!r}"
                for part, expected, actual in nearest
            )
            raise AssertionError(
                f"Cassette: api({method} {path}) matches no recorded entry; "
                f"nearest entry differs in {details}"
            )
        result = self.interactions.pop(chosen)["result"]
        if result["type"] == "error":
            raise _record_to_exc(result)
        return result["data"]

    def unused_requests(self) -> list[str]:
        """Return "METHOD path" for each recorded request that was not replayed.

        A login left over is not one: a login repeated after an expired session belongs to the
        request it was recorded in, so a replay does not ask for it.
        """
        return [f"{entry['method']} {entry['path']}" for entry in self.interactions if entry["kind"] == "api"]


def _normalize(value: Any) -> Any:
    """Return value as it reads back from a cassette file (tuples become lists, etc.)."""
    return json.loads(json.dumps(value, default=str))


def _stable_params(params: Any) -> Any:
    """Return normalized params without the VOLATILE_PARAMS keys."""
    params = _normalize(params)
    if isinstance(params, dict):
        return {k: v for k, v in params.items() if k not in VOLATILE_PARAMS}
    if isinstance(params, list):
        return [pair for pair in params if not (isinstance(pair, list) and pair and pair[0] in VOLATILE_PARAMS)]
    return params


def _mismatches(entry: dict[str, Any], request: dict[str, Any]) -> list[tuple[str, Any, Any]]:
    """Return (part, expected, actual) for each request part that differs from entry."""
    diffs: list[tuple[str, Any, Any]] = []
    if _stable_params(entry.get("params")) != _stable_params(request["params"]):
        diffs.append(("params", entry.get("params"), request["params"]))
    if entry.get("body") != _normalize(request["body"]):
        diffs.append(("body", entry.get("body"), request["body"]))
    if "headers" in entry and entry["headers"] != _normalize(request["headers"]):
        diffs.append(("headers", entry["headers"], request["headers"]))
    return diffs


def _redacted(value: Any) -> Any:
    """Mask secrets in a request part; list-of-[key, value] params are masked like param tuples."""
    value = _normalize(value)
    if isinstance(value, list) and value and all(
        isinstance(pair, list) and len(pair) == 2 and isinstance(pair[0], str) for pair in value
    ):
        value = [tuple(pair) for pair in value]
    return _redact(value)


class _RecordingCalls:
    """Calls that go to the APM and are recorded into a cassette."""

    def __init__(self, calls: Calls, cassette: _Cassette) -> None:
        self._calls = calls
        self._cassette = cassette

    async def login(self) -> None:
        await self._calls.login()
        self._cassette.push_login()

    async def request(self, method: str, path: str, *, _reauth: bool = True, **kwargs: Any) -> Any:
        params = kwargs.get("params")
        body = kwargs.get("json")
        headers = kwargs.get("headers")
        try:
            data = await self._calls.request(method, path, _reauth=_reauth, **kwargs)
        except APMError as exc:
            self._cassette.push_api(method, path, params, body, None, exc, headers)
            raise
        self._cassette.push_api(method, path, params, body, data, None, headers)
        return data


class _ReplayCalls:
    """Calls answered from a cassette, without any connection."""

    def __init__(self, cassette: _Cassette) -> None:
        self._cassette = cassette

    async def login(self) -> None:
        self._cassette.consume_login()

    async def request(self, method: str, path: str, *, _reauth: bool = True, **kwargs: Any) -> Any:
        return self._cassette.consume_api(
            method, path, kwargs.get("params"), kwargs.get("json"), kwargs.get("headers"),
        )


def install_recording(session: WebAPISession, cassette: _Cassette) -> None:
    """Record every call of session into cassette."""
    session.wrap_calls(lambda calls: _RecordingCalls(calls, cassette))


def install_replay(session: WebAPISession, cassette: _Cassette) -> None:
    """Answer every call of session from cassette."""
    session.wrap_calls(lambda _: _ReplayCalls(cassette))
