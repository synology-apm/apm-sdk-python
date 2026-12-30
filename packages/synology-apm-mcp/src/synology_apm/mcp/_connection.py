"""The server's connection to APM: made at startup, and again by the calls that find it missing."""
from __future__ import annotations

import asyncio
import copy
import functools
from collections.abc import Awaitable, Callable
from typing import Any

from synology_apm.mcp._errors import describe
from synology_apm.sdk import (
    APIError,
    APMClient,
    APMError,
    AuthenticationError,
    NotManagementServerError,
    OTPIncorrectError,
    OTPRequiredError,
)

# Trying the same settings again cannot succeed, and an account locks after repeated rejected sign-ins.
_FINAL_FAILURES = (AuthenticationError, OTPRequiredError, OTPIncorrectError, NotManagementServerError)


class APMConnection:
    """Connects a client on demand.

    An attempt runs as its own task, so it does not end with the call that started it: callers
    that arrive meanwhile wait for the same attempt and share its outcome.

    A failure that only different settings can mend (rejected credentials, not the management
    server) is final: every later call gets it again, and no further attempt is made. After any
    other failure the next call starts a new attempt.
    """

    def __init__(self, client: APMClient) -> None:
        self._client = client
        self._connected = False
        self._closed = False
        self._final_failure: APMError | None = None
        self._attempt: asyncio.Task[Exception | None] | None = None

    async def acquire(self) -> APMClient:
        """Return the connected client, connecting it first if needed.

        Raises:
            APMError: The attempt this call started or waited for failed, an earlier one failed
                for good, or the connection is closed.
        """
        self._raise_if_unavailable()
        if not self._connected:
            if self._attempt is None:
                self._attempt = asyncio.create_task(self._connect())
            attempt = self._attempt
            # Unlike awaiting the task, this raises CancelledError only when the caller is
            # cancelled, and leaves the attempt running then.
            await asyncio.wait([attempt])
            self._raise_if_unavailable()
            failure = attempt.result()
            if failure is not None:
                raise failure
        return self._client

    def _raise_if_unavailable(self) -> None:
        if self._closed:
            raise APIError("Cannot connect to APM: the MCP server is shutting down.")
        if self._final_failure is not None:
            # A copy for each call: raising one object repeatedly would grow its traceback.
            raise copy.copy(self._final_failure)

    async def _connect(self) -> Exception | None:
        """Connect once. The failure is returned, since there may be no caller left to raise it to."""
        try:
            await self._client.connect()
        except _FINAL_FAILURES as exc:
            self._final_failure = exc
            return exc
        except Exception as exc:  # noqa: BLE001 -- returned to acquire(), which raises it to its caller
            return exc
        else:
            self._connected = True
            return None
        finally:
            self._attempt = None

    async def close(self) -> None:
        """Give up an attempt in flight, and disconnect if connected. No later call connects."""
        self._closed = True
        if self._attempt is not None:
            attempt = self._attempt
            attempt.cancel()
            await asyncio.wait([attempt])
        if self._connected:
            self._connected = False
            await self._client.disconnect()


class DeferredClient:
    """Stands in for an APMClient that is not connected yet.

    Tools and resources use it like the client itself (``apm.<collection>.<method>(...)``): each
    awaited method call first acquires the connected client, so the call either proceeds or
    raises why there is no connection. An unexpected failure to connect is raised as a
    RuntimeError naming it, so that it is not taken for a fault in the call's arguments.
    """

    def __init__(self, acquire: Callable[[], Awaitable[APMClient]], path: tuple[str, ...] = ()) -> None:
        self._acquire = acquire
        self._path = path

    def __getattr__(self, name: str) -> DeferredClient:
        if name.startswith("_"):
            raise AttributeError(name)
        return DeferredClient(self._acquire, (*self._path, name))

    async def __call__(self, *args: Any, **kwargs: Any) -> Any:
        try:
            client = await self._acquire()
        except APMError:
            raise
        except Exception as exc:
            raise RuntimeError(f"Connecting to APM failed unexpectedly: {describe(exc)}") from exc
        method: Any = functools.reduce(getattr, self._path, client)
        return await method(*args, **kwargs)
