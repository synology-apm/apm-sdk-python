"""Unit tests for synology_apm.sdk._transport.WebAPISession.

Uses aiointercept to mock all HTTP requests; no real APM connection required.
"""
from __future__ import annotations

import asyncio
import gc
import traceback
import weakref
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from aiointercept import aiointercept
from yarl import URL

from synology_apm.sdk._transport import Calls, WebAPISession
from synology_apm.sdk.exceptions import (
    APIError,
    APMError,
    AuthenticationError,
    OTPIncorrectError,
    OTPRequiredError,
    PermissionDeniedError,
)
from tests.unit.sdk.conftest import BASE_URL, LOGIN_OK, LOGOUT_OK, TESTUSER_LOGIN_URL, connected_session
from tests.unit.sdk.conftest import (
    connect_testuser_session as connect_session,
)
from tests.unit.sdk.conftest import (
    disconnect_testuser_session as disconnect_session,
)
from tests.unit.sdk.conftest import (
    make_testuser_session as make_session,
)

# ── Test fixtures & helpers ────────────────────────────────────────────────

# Login failure responses
LOGIN_FAIL_BAD_PASS: dict[str, Any] = {"success": False, "error": {"code": 400}}
LOGIN_FAIL_LOCKED: dict[str, Any] = {"success": False, "error": {"code": 406}}
LOGIN_FAIL_DISABLED: dict[str, Any] = {"success": False, "error": {"code": 401}}


# ── connect() ─────────────────────────────────────────────────────────────


async def test_connect_success_sets_connected_flag() -> None:
    """After a successful login, _connected should be True."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        assert session._connected is True
        await disconnect_session(m, session)


async def test_connect_wrong_password_raises_authentication_error() -> None:
    """Wrong password (error_code=400) should raise AuthenticationError and preserve the error_code."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        m.get(TESTUSER_LOGIN_URL, payload=LOGIN_FAIL_BAD_PASS)
        with pytest.raises(AuthenticationError) as exc_info:
            await session.connect()
    assert exc_info.value.error_code == 400
    assert session._connected is False


async def test_connect_locked_account_raises_authentication_error() -> None:
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        m.get(TESTUSER_LOGIN_URL, payload=LOGIN_FAIL_LOCKED)
        with pytest.raises(AuthenticationError) as exc_info:
            await session.connect()
    assert exc_info.value.error_code == 406


async def test_connect_disabled_account_raises_authentication_error() -> None:
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        m.get(TESTUSER_LOGIN_URL, payload=LOGIN_FAIL_DISABLED)
        with pytest.raises(AuthenticationError) as exc_info:
            await session.connect()
    assert exc_info.value.error_code == 401


async def test_connect_login_failure_raises_authentication_error() -> None:
    """Login failure (success=False) should raise AuthenticationError."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        m.get(
            TESTUSER_LOGIN_URL,
            payload={"success": False, "error": {"code": 400, "message": "no such account"}},
        )
        with pytest.raises(AuthenticationError):
            await session.connect()
    assert session._session is None  # session should be cleaned up


async def test_connect_cleans_up_session_on_failure() -> None:
    """After login failure, _session should be cleaned up to avoid resource leaks."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        m.get(TESTUSER_LOGIN_URL, payload=LOGIN_FAIL_BAD_PASS)
        with pytest.raises(AuthenticationError):
            await session.connect()
    assert session._session is None
    assert session._connected is False


# ── disconnect() ──────────────────────────────────────────────────────────


async def test_disconnect_sends_logout_request() -> None:
    """disconnect() should call GET /api/v1/preference/logout."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(f"{BASE_URL}/api/v1/preference/logout", payload=LOGOUT_OK)
        await session.disconnect()

    assert session._connected is False
    assert session._session is None


async def test_disconnect_without_connect_is_safe() -> None:
    session = make_session()
    await session.disconnect()  # should not raise


async def test_disconnect_twice_is_idempotent() -> None:
    """Calling disconnect() multiple times should be safe."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(f"{BASE_URL}/api/v1/preference/logout", payload=LOGOUT_OK)
        await session.disconnect()
        await session.disconnect()  # second call should not raise


async def test_disconnect_ignores_logout_errors() -> None:
    """When the logout request fails, disconnect() should still complete cleanup normally."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(f"{BASE_URL}/api/v1/preference/logout", status=500)
        await session.disconnect()  # should not raise

    assert session._session is None
    assert session._connected is False


# ── get() / post() / put() / delete() ─────────────────────────────────────


async def test_get_returns_parsed_json() -> None:
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(
            f"{BASE_URL}/api/v1/workload/device_workload",
            payload={"workloads": [], "total": 0},
        )
        result = await session.get("/api/v1/workload/device_workload")
        await disconnect_session(m, session)

    assert result == {"workloads": [], "total": 0}


async def test_get_with_params_passes_query_string() -> None:
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        # aiointercept matches on the full URL including query string
        m.get(
            f"{BASE_URL}/api/v1/workload/device_workload?namespace=ns-abc",
            payload={"workloads": [], "total": 0},
        )
        result = await session.get(
            "/api/v1/workload/device_workload",
            params={"namespace": "ns-abc"},
        )
        await disconnect_session(m, session)

    assert result["total"] == 0


async def test_post_sends_json_body() -> None:
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.post(
            f"{BASE_URL}/api/v1/workload/device_workload/backup",
            payload={"succeeded": {"namespaceWorkloadListMap": {}}, "failed": {"entries": []}},
        )
        result = await session.post(
            "/api/v1/workload/device_workload/backup",
            json={"workloadRefs": [{"uid": "uid-abc", "namespace": "ns-abc"}]},
        )
        await disconnect_session(m, session)

    assert "succeeded" in result
    assert result["failed"]["entries"] == []


async def test_put_sends_json_body() -> None:
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.put(
            f"{BASE_URL}/api/v1/workload/device_workloads/plan",
            payload={},
        )
        result = await session.put(
            "/api/v1/workload/device_workloads/plan",
            json={"nsWorkloadMap": {}, "planId": "plan-abc"},
        )
        await disconnect_session(m, session)

    assert result == {}


async def test_delete_sends_delete_request() -> None:
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.delete(
            f"{BASE_URL}/api/v1/plan/backup_plan/plan-abc",
            payload={},
        )
        result = await session.delete("/api/v1/plan/backup_plan/plan-abc")
        await disconnect_session(m, session)

    assert result == {}


async def test_request_without_connect_raises_authentication_error() -> None:
    """Calling get() without connecting first should raise AuthenticationError."""
    session = make_session()
    with pytest.raises(AuthenticationError, match="not connected"):
        await session.get("/api/v1/workload/device_workload")


# ── 401 automatic re-auth ──────────────────────────────────────────────────


async def test_401_triggers_reauth_and_retries_original_request() -> None:
    """HTTP 401 should automatically re-authenticate and retry the original request."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)

        # First request → 401
        m.get(f"{BASE_URL}/api/v1/workload/device_workload", status=401)
        # re-auth: another login (GET)
        m.get(TESTUSER_LOGIN_URL, payload=LOGIN_OK)
        # retry → success
        m.get(
            f"{BASE_URL}/api/v1/workload/device_workload",
            payload={"workloads": [], "total": 0},
        )
        result = await session.get("/api/v1/workload/device_workload")
        await disconnect_session(m, session)

    assert result["total"] == 0


async def test_401_reauth_fails_raises_authentication_error() -> None:
    """When re-authentication also fails (e.g. account locked), should raise AuthenticationError without retrying."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)

        m.get(f"{BASE_URL}/api/v1/workload/device_workload", status=401)
        m.get(TESTUSER_LOGIN_URL, payload=LOGIN_FAIL_LOCKED)

        with pytest.raises(AuthenticationError) as exc_info:
            await session.get("/api/v1/workload/device_workload")

        await session.disconnect()

    assert exc_info.value.error_code == 406


async def test_401_after_reauth_raises_not_retried_again() -> None:
    """When re-auth succeeds but the retry still returns 401, should raise AuthenticationError immediately (no third retry)."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)

        m.get(f"{BASE_URL}/api/v1/workload/device_workload", status=401)
        m.get(TESTUSER_LOGIN_URL, payload=LOGIN_OK)  # re-auth succeeds
        m.get(f"{BASE_URL}/api/v1/workload/device_workload", status=401)  # retry still 401

        with pytest.raises(AuthenticationError):
            await session.get("/api/v1/workload/device_workload")

        await session.disconnect()


class _HeldLogins:
    """Calls whose logins wait for ``release``, so a test decides when a re-login finishes."""

    def __init__(self, calls: Calls) -> None:
        self.inner = calls
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.holders: list[asyncio.Task[Any]] = []

    @property
    def count(self) -> int:
        return len(self.holders)

    async def login(self) -> None:
        task = asyncio.current_task()
        assert task is not None
        self.holders.append(task)
        self.started.set()
        await self.release.wait()
        await self.inner.login()

    async def request(self, method: str, path: str, *, _reauth: bool = True, **kwargs: Any) -> Any:
        return await self.inner.request(method, path, _reauth=_reauth, **kwargs)


def _hold_logins(session: WebAPISession) -> _HeldLogins:
    """Hold every login of session from now on."""
    installed: list[_HeldLogins] = []

    def make(calls: Calls) -> _HeldLogins:
        installed.append(_HeldLogins(calls))
        return installed[0]

    session.wrap_calls(make)
    return installed[0]


async def test_concurrent_401s_relogin_only_once() -> None:
    """Concurrent requests that hit 401 on the same expired session share a single re-login.

    Uses the same deterministic asyncio.Event rendezvous as
    test_concurrent_401_second_waiter_skips_relogin_when_epoch_already_advanced
    to force the exact interleaving, but counts the login requests on the network
    (m.requests), not the session's login calls.
    """
    session = make_session()

    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)

        m.get(f"{BASE_URL}/api/v1/slow", status=401)
        m.get(f"{BASE_URL}/api/v1/fast", status=401)
        m.get(TESTUSER_LOGIN_URL, payload=LOGIN_OK)
        m.get(f"{BASE_URL}/api/v1/slow", payload={"which": "slow"})
        m.get(f"{BASE_URL}/api/v1/fast", payload={"which": "fast"})

        logins = _hold_logins(session)
        slow_task = asyncio.create_task(session.get("/api/v1/slow"))
        await logins.started.wait()  # slow has taken the True branch and is stuck in its login

        fast_task = asyncio.create_task(session.get("/api/v1/fast"))
        await asyncio.sleep(0)  # let fast reach its own 401 and queue on the (held) re-auth lock

        logins.release.set()  # let slow finish: bumps the epoch, then releases the lock
        r_slow, r_fast = await asyncio.gather(slow_task, fast_task)

        await session.disconnect()

    assert r_slow == {"which": "slow"}
    assert r_fast == {"which": "fast"}
    login_calls = sum(len(v) for k, v in m.requests.items() if "SYNO.API.Auth" in str(k[1]))
    assert login_calls == 2  # one for connect(), one shared re-login — not one per request


async def test_concurrent_401_second_waiter_skips_relogin_when_epoch_already_advanced() -> None:
    """The second of two concurrent 401s must detect the epoch already advanced (while it
    was queued on the re-auth lock) and skip logging in a second time — deterministic
    variant of test_concurrent_401s_relogin_only_once, using explicit events instead of
    incidental event-loop scheduling to force the exact interleaving onto the skip branch."""
    session = make_session()

    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)

        m.get(f"{BASE_URL}/api/v1/slow", status=401)
        m.get(f"{BASE_URL}/api/v1/fast", status=401)
        m.get(
            TESTUSER_LOGIN_URL,
            payload=LOGIN_OK,
        )
        m.get(f"{BASE_URL}/api/v1/slow", payload={"which": "slow"})
        m.get(f"{BASE_URL}/api/v1/fast", payload={"which": "fast"})

        logins = _hold_logins(session)
        slow_task = asyncio.create_task(session.get("/api/v1/slow"))
        await logins.started.wait()  # slow has taken the True branch and is stuck in its login

        fast_task = asyncio.create_task(session.get("/api/v1/fast"))
        await asyncio.sleep(0)  # let fast reach its own 401 and queue on the (held) re-auth lock

        logins.release.set()  # let slow finish: bumps the epoch, then releases the lock
        r_slow, r_fast = await asyncio.gather(slow_task, fast_task)

        await session.disconnect()

    assert r_slow == {"which": "slow"}
    assert r_fast == {"which": "fast"}
    assert logins.count == 1  # fast must have skipped its own login


async def _wait_for_401s(capsys: pytest.CaptureFixture[str], expected: int) -> None:
    """Wait until ``expected`` requests of a debug session were answered 401.

    A request goes on to the re-login in the same step that prints its response, so all of them
    then share the re-login that is being held.
    """
    seen = 0
    async with asyncio.timeout(5):
        while seen < expected:
            seen += capsys.readouterr().err.count("] 401\033")
            await asyncio.sleep(0.001)


def _login_count(m: aiointercept) -> int:
    """The login requests sent, connect()'s included."""
    return len(m.requests.get(("GET", URL(TESTUSER_LOGIN_URL)), []))


async def _expire(
    m: aiointercept, session: WebAPISession, capsys: pytest.CaptureFixture[str], count: int,
) -> tuple[_HeldLogins, list[asyncio.Task[Any]]]:
    """Send ``count`` requests that are answered 401; the first re-login is held, the rest wait for it."""
    for i in range(count):
        m.get(f"{BASE_URL}/api/v1/item/{i}", status=401)
    logins = _hold_logins(session)
    tasks = [asyncio.create_task(session.get(f"/api/v1/item/{i}")) for i in range(count)]
    await _wait_for_401s(capsys, count)
    return logins, tasks


@pytest.mark.parametrize(("login_code", "error"), [
    (400, AuthenticationError), (401, AuthenticationError), (402, AuthenticationError),
    (403, OTPRequiredError), (404, OTPIncorrectError),
    (406, AuthenticationError), (407, AuthenticationError),
])
async def test_concurrent_401s_share_one_rejected_relogin(
    login_code: int, error: type[APMError], capsys: pytest.CaptureFixture[str],
) -> None:
    """Rejected credentials are sent once, for a burst of 401s and later ones: repeating them can lock the account."""
    session = make_session(debug=True)
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        body = {"success": False, "error": {"code": login_code}}
        m.get(TESTUSER_LOGIN_URL, payload=body, repeat=True)
        logins, tasks = await _expire(m, session, capsys, 4)
        logins.release.set()
        errors = await asyncio.gather(*tasks, return_exceptions=True)
        assert _login_count(m) == 2  # connect() and one re-login

        m.get(f"{BASE_URL}/api/v1/later", status=401)
        with pytest.raises(error) as later:
            await session.get("/api/v1/later")
        assert _login_count(m) == 2
        await disconnect_session(m, session)

    errors.append(later.value)
    assert len({id(e) for e in errors}) == 5
    for e in errors:
        assert type(e) is error
        assert e.error_code == login_code
        assert e.response_body == body
        assert e.message == errors[0].message  # type: ignore[union-attr]
        assert e.__cause__ is None
        assert e.__context__ is None


async def test_concurrent_401s_retry_a_relogin_that_failed_to_connect(capsys: pytest.CaptureFixture[str]) -> None:
    """A connection error says nothing about the credentials, so the next waiter logs in."""
    session = make_session(debug=True)
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        # A redirect aiohttp cannot follow: unlike a dropped connection, it does not send the
        # request again by itself.
        m.get(TESTUSER_LOGIN_URL, status=302, headers={"Location": "ftp://files.example.com/"})
        m.get(TESTUSER_LOGIN_URL, payload=LOGIN_OK)
        logins, tasks = await _expire(m, session, capsys, 3)
        for i in range(3):
            m.get(f"{BASE_URL}/api/v1/item/{i}", payload={"item": i})
        logins.release.set()
        results = await asyncio.gather(*tasks, return_exceptions=True)
        assert logins.count == 2
        await disconnect_session(m, session)

    failed = [r for r in results if isinstance(r, Exception)]
    assert [type(e) for e in failed] == [APIError]
    assert "Cannot connect" in str(failed[0])
    assert len([r for r in results if isinstance(r, dict)]) == 2


async def test_cancelled_relogin_is_taken_over_by_the_next_waiter(capsys: pytest.CaptureFixture[str]) -> None:
    session = make_session(debug=True)
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(TESTUSER_LOGIN_URL, payload=LOGIN_OK)
        logins, tasks = await _expire(m, session, capsys, 2)
        for i in range(2):
            m.get(f"{BASE_URL}/api/v1/item/{i}", payload={"item": i})
        # Which of the two holds the login depends on whose 401 arrived first.
        holder = logins.holders[0]
        [waiter] = [t for t in tasks if t is not holder]
        holder.cancel()
        with pytest.raises(asyncio.CancelledError):
            await holder
        logins.release.set()
        assert await waiter == {"item": tasks.index(waiter)}
        assert logins.count == 2
        await disconnect_session(m, session)


class _HeldLogout:
    """Calls whose API requests to the logout path wait for ``release``."""

    def __init__(self, calls: Calls, started: asyncio.Event, release: asyncio.Event) -> None:
        self._calls = calls
        self._started = started
        self._release = release

    async def login(self) -> None:
        await self._calls.login()

    async def request(self, method: str, path: str, *, _reauth: bool = True, **kwargs: Any) -> Any:
        if path == "/api/v1/preference/logout":
            self._started.set()
            await self._release.wait()
        return await self._calls.request(method, path, _reauth=_reauth, **kwargs)


async def test_401_while_disconnecting_does_not_log_in_again() -> None:
    """A re-login after disconnect() began would leave a session logged in behind the logout."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        started, release = asyncio.Event(), asyncio.Event()
        session.wrap_calls(lambda calls: _HeldLogout(calls, started, release))
        m.get(TESTUSER_LOGIN_URL, payload=LOGIN_OK, repeat=True)
        m.get(f"{BASE_URL}/api/v1/late", status=401)
        m.get(f"{BASE_URL}/api/v1/late", payload={"late": True})
        m.get(f"{BASE_URL}/api/v1/preference/logout", payload=LOGOUT_OK)

        disconnecting = asyncio.create_task(session.disconnect())
        await started.wait()
        try:
            with pytest.raises(AuthenticationError) as exc_info:
                await session.get("/api/v1/late")
        finally:
            release.set()
            await disconnecting
        assert exc_info.value.message == "Session is not connected. Call connect() first."
        assert _login_count(m) == 1

        # A new connect() makes re-login work again.
        await session.connect()
        m.get(f"{BASE_URL}/api/v1/again", status=401)
        m.get(f"{BASE_URL}/api/v1/again", payload={"again": True})
        assert await session.get("/api/v1/again") == {"again": True}
        await disconnect_session(m, session)


async def test_401_queued_behind_a_relogin_when_disconnect_ends_the_session(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """disconnect() closes the client under the running re-login; the waiter does not start another."""
    session = make_session(debug=True)
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        logins, tasks = await _expire(m, session, capsys, 2)
        holder = logins.holders[0]
        [waiter] = [t for t in tasks if t is not holder]
        await disconnect_session(m, session)
        holder.cancel()
        logins.release.set()
        with pytest.raises(AuthenticationError, match="not connected"):
            await waiter
        assert logins.count == 1
        assert _login_count(m) == 1


async def test_401_after_a_cancelled_disconnect_logs_in_again() -> None:
    """A disconnect() that did not finish leaves the session usable, re-login included."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        started, release = asyncio.Event(), asyncio.Event()
        session.wrap_calls(lambda calls: _HeldLogout(calls, started, release))
        disconnecting = asyncio.create_task(session.disconnect())
        await started.wait()
        disconnecting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await disconnecting

        m.get(f"{BASE_URL}/api/v1/later", status=401)
        m.get(TESTUSER_LOGIN_URL, payload=LOGIN_OK)
        m.get(f"{BASE_URL}/api/v1/later", payload={"later": True})
        try:
            assert await session.get("/api/v1/later") == {"later": True}
            assert _login_count(m) == 2  # connect() and one re-login
        finally:
            release.set()
            await disconnect_session(m, session)


async def test_401_queued_behind_a_relogin_when_a_second_connect_fails(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed connect() leaves no client to log in with; the waiter reports that."""
    session = make_session(debug=True)
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        logins, tasks = await _expire(m, session, capsys, 2)
        holder = logins.holders[0]
        [waiter] = [t for t in tasks if t is not holder]
        logins.started.clear()
        connecting = asyncio.create_task(session.connect())
        await asyncio.wait_for(logins.started.wait(), 5)  # connect()'s login is held too
        connecting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await connecting
        holder.cancel()
        logins.release.set()
        with pytest.raises(AuthenticationError) as exc_info:
            await waiter
        assert exc_info.value.message == "Session is not connected. Call connect() first."
        assert logins.count == 2  # the first re-login and connect(), none by the waiter
        assert _login_count(m) == 1
        await session.disconnect()


async def _reject_relogin(m: aiointercept, session: WebAPISession) -> None:
    """Let the session expire and its re-login be rejected for a wrong password."""
    m.get(f"{BASE_URL}/api/v1/rejected", status=401)
    m.get(TESTUSER_LOGIN_URL, payload=LOGIN_FAIL_BAD_PASS)
    with pytest.raises(AuthenticationError) as exc_info:
        await session.get("/api/v1/rejected")
    assert exc_info.value.error_code == 400


async def _get_after_relogin(m: aiointercept, session: WebAPISession, path: str) -> Any:
    """Send a request that is answered 401 first, then succeeds after an accepted re-login."""
    m.get(f"{BASE_URL}{path}", status=401)
    m.get(TESTUSER_LOGIN_URL, payload=LOGIN_OK)
    m.get(f"{BASE_URL}{path}", payload={"path": path})
    return await session.get(path)


async def test_connect_makes_relogin_work_again_after_a_rejection() -> None:
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        await _reject_relogin(m, session)
        m.get(f"{BASE_URL}/api/v1/later", status=401)
        with pytest.raises(AuthenticationError) as exc_info:
            await session.get("/api/v1/later")
        assert exc_info.value.error_code == 400
        assert _login_count(m) == 2

        await connect_session(m, session)
        assert await _get_after_relogin(m, session, "/api/v1/again") == {"path": "/api/v1/again"}
        assert _login_count(m) == 4  # connect() and one re-login more
        await disconnect_session(m, session)


async def test_request_the_server_accepts_is_served_after_a_rejected_relogin() -> None:
    """Only a 401 brings the rejection up: a request the server answers is not refused for it."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        await _reject_relogin(m, session)
        m.get(f"{BASE_URL}/api/v1/item", payload={"item": 1})
        assert await session.get("/api/v1/item") == {"item": 1}
        assert _login_count(m) == 2
        await disconnect_session(m, session)


async def test_401_after_a_relogin_that_failed_to_connect_logs_in_again() -> None:
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(f"{BASE_URL}/api/v1/item", status=401)
        m.get(TESTUSER_LOGIN_URL, status=302, headers={"Location": "ftp://files.example.com/"})
        with pytest.raises(APIError, match="Cannot connect"):
            await session.get("/api/v1/item")

        assert await _get_after_relogin(m, session, "/api/v1/later") == {"path": "/api/v1/later"}
        assert _login_count(m) == 3
        await disconnect_session(m, session)


@pytest.mark.parametrize(("error_body", "code"), [
    ({"code": 100}, 100), ({"code": 119}, 119), ({"code": 430}, 430), ({}, None),
])
async def test_401_after_a_relogin_refused_for_another_reason_logs_in_again(
    error_body: dict[str, Any], code: int | None,
) -> None:
    """A refusal that is not about the account may pass, so a later 401 tries the login again."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(f"{BASE_URL}/api/v1/item", status=401)
        m.get(TESTUSER_LOGIN_URL, payload={"success": False, "error": error_body})
        with pytest.raises(AuthenticationError) as exc_info:
            await session.get("/api/v1/item")
        assert exc_info.value.error_code == code

        assert await _get_after_relogin(m, session, "/api/v1/later") == {"path": "/api/v1/later"}
        assert _login_count(m) == 3
        await disconnect_session(m, session)


@pytest.mark.parametrize("error_body", [{"code": 100}, {"code": 119}, {"code": 430}, {}])
async def test_concurrent_401s_share_a_relogin_refused_for_another_reason(
    error_body: dict[str, Any], capsys: pytest.CaptureFixture[str],
) -> None:
    """The burst shares any refusal; only a later 401 tries the login again."""
    session = make_session(debug=True)
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        body = {"success": False, "error": error_body}
        m.get(TESTUSER_LOGIN_URL, payload=body, repeat=True)
        logins, tasks = await _expire(m, session, capsys, 4)
        logins.release.set()
        errors = await asyncio.gather(*tasks, return_exceptions=True)
        assert _login_count(m) == 2  # connect() and one re-login
        for e in errors:
            assert isinstance(e, AuthenticationError)
            assert e.response_body == body

        m.get(f"{BASE_URL}/api/v1/later", status=401)
        with pytest.raises(AuthenticationError):
            await session.get("/api/v1/later")
        assert _login_count(m) == 3
        await disconnect_session(m, session)


async def test_changing_a_caught_rejection_does_not_change_later_ones() -> None:
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(TESTUSER_LOGIN_URL, payload=LOGIN_FAIL_BAD_PASS)
        # The first error is the login's own, the others are raised from the kept one.
        for i in range(3):
            m.get(f"{BASE_URL}/api/v1/item/{i}", status=401)
            with pytest.raises(AuthenticationError) as exc_info:
                await session.get(f"/api/v1/item/{i}")
            assert exc_info.value.response_body == {"success": False, "error": {"code": 400}}
            exc_info.value.response_body["error"]["code"] = "changed"
            exc_info.value.response_body["note"] = "changed"
        assert _login_count(m) == 2
        await disconnect_session(m, session)


async def test_kept_rejection_does_not_hold_the_call_it_came_from() -> None:
    """An exception's traceback keeps the locals of every frame it passed, the caller's included."""
    session = make_session()

    async def rejected(path: str) -> tuple[weakref.ref[AuthenticationError], list[str]]:
        m.get(f"{BASE_URL}{path}", status=401)
        try:
            await session.get(path)
        except AuthenticationError as exc:
            return weakref.ref(exc), [frame.name for frame in traceback.extract_tb(exc.__traceback__)]
        raise AssertionError("not rejected")

    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(TESTUSER_LOGIN_URL, payload=LOGIN_FAIL_BAD_PASS)
        first, first_frames = await rejected("/api/v1/first")
        gc.collect()
        assert first() is None

        _, second_frames = await rejected("/api/v1/second")
        _, third_frames = await rejected("/api/v1/third")
        assert "_do_login" in first_frames
        assert "_do_login" not in second_frames
        assert third_frames == second_frames  # nothing is added from call to call
        assert _login_count(m) == 2
        await disconnect_session(m, session)


async def test_401_waiter_released_as_connect_starts_does_not_log_in(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The waiter runs while connect() is still closing the previous client."""
    session = make_session(debug=True)
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        logins, tasks = await _expire(m, session, capsys, 2)
        holder = logins.holders[0]
        [waiter] = [t for t in tasks if t is not holder]
        m.get(TESTUSER_LOGIN_URL, payload=LOGIN_OK, repeat=True)
        holder.cancel()
        connecting = asyncio.create_task(session.connect())
        try:
            with pytest.raises(AuthenticationError) as exc_info:
                await asyncio.wait_for(waiter, 5)
        finally:
            logins.release.set()
            await connecting
        assert exc_info.value.message == "Session is not connected. Call connect() first."
        assert logins.count == 2  # the first re-login and connect(), none by the waiter
        assert _login_count(m) == 2  # the two connect() calls
        await disconnect_session(m, session)


async def test_401_queued_while_connect_is_in_progress_does_not_log_in(
    capsys: pytest.CaptureFixture[str],
) -> None:
    session = make_session(debug=True)
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        logins, tasks = await _expire(m, session, capsys, 2)
        holder = logins.holders[0]
        [waiter] = [t for t in tasks if t is not holder]
        m.get(TESTUSER_LOGIN_URL, payload=LOGIN_OK, repeat=True)
        logins.started.clear()
        connecting = asyncio.create_task(session.connect())
        await asyncio.wait_for(logins.started.wait(), 5)  # connect()'s login is held too
        holder.cancel()
        try:
            with pytest.raises(AuthenticationError) as exc_info:
                await asyncio.wait_for(waiter, 5)
        finally:
            logins.release.set()
            await connecting
        assert exc_info.value.message == "Session is not connected. Call connect() first."
        assert logins.count == 2  # the first re-login and connect(), none by the waiter
        assert _login_count(m) == 2  # the two connect() calls
        await disconnect_session(m, session)


async def test_rejected_connect_after_a_rejected_relogin_leaves_the_session_not_connected() -> None:
    """connect() sends its own login, and its failure is what later requests report."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        await _reject_relogin(m, session)
        m.get(TESTUSER_LOGIN_URL, payload=LOGIN_FAIL_LOCKED)
        with pytest.raises(AuthenticationError) as exc_info:
            await session.connect()
        assert exc_info.value.error_code == 406
        for _ in range(2):
            with pytest.raises(AuthenticationError) as exc_info:
                await session.get("/api/v1/later")
            assert exc_info.value.message == "Session is not connected. Call connect() first."
        assert _login_count(m) == 3
        await session.disconnect()


async def test_rejection_that_arrives_after_a_new_connect_is_not_kept(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A re-login begun before connect() says nothing about the login connect() made."""
    session = make_session(debug=True)
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        logins, tasks = await _expire(m, session, capsys, 2)
        holder = logins.holders[0]
        [waiter] = [t for t in tasks if t is not holder]
        session.wrap_calls(lambda _: logins.inner)  # connect()'s login is not held
        await connect_session(m, session)

        m.get(TESTUSER_LOGIN_URL, payload=LOGIN_FAIL_BAD_PASS)
        m.get(f"{BASE_URL}/api/v1/item/{tasks.index(waiter)}", payload={"item": "waiter"})
        logins.release.set()
        with pytest.raises(AuthenticationError) as exc_info:
            await holder
        assert exc_info.value.error_code == 400
        assert await waiter == {"item": "waiter"}  # retried on the new login
        assert _login_count(m) == 3

        assert await _get_after_relogin(m, session, "/api/v1/later") == {"path": "/api/v1/later"}
        assert _login_count(m) == 4
        await disconnect_session(m, session)


# ── wrap_calls() ───────────────────────────────────────────────────────────


class _EmptyCalls:
    """Calls that answer by themselves and are falsy, like an empty recording."""

    def __len__(self) -> int:
        return 0

    async def login(self) -> None:
        pass

    async def request(self, method: str, path: str, *, _reauth: bool = True, **kwargs: Any) -> Any:
        return {"answered": f"{method} {path}"}


async def test_wrap_calls_uses_a_falsy_wrapper() -> None:
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        session.wrap_calls(lambda _: _EmptyCalls())
        await session.connect()
        assert await session.get("/api/v1/item") == {"answered": "GET /api/v1/item"}
        await session.disconnect()
        assert not m.requests


# ── URL format ─────────────────────────────────────────────────────────────


async def test_host_trailing_slash_is_stripped() -> None:
    """Trailing slash in host should be stripped to avoid double-slash paths."""
    session = WebAPISession(
        "fake-apm.test/",
        "user",
        "pass",
        verify_ssl=False,
    )
    async with aiointercept(mock_external_urls=True) as m:
        m.get("https://fake-apm.test/webapi/entry.cgi?account=user&api=SYNO.API.Auth&client=browser&enable_syno_token=yes&method=login&passwd=pass&session=webui&version=6", payload=LOGIN_OK)
        await session.connect()
        m.get(f"{BASE_URL}/api/v1/workload/device_workload", payload={"total": 0})
        await session.get("/api/v1/workload/device_workload")
        m.get(f"{BASE_URL}/api/v1/preference/logout", payload=LOGOUT_OK)
        await session.disconnect()


# ── connect() edge cases ───────────────────────────────────────────────────────


async def test_connect_second_call_reconnects() -> None:
    """connect() called on an already-connected session performs a fresh login."""
    session = make_session()
    login_url = TESTUSER_LOGIN_URL
    async with aiointercept(mock_external_urls=True) as m:
        m.get(login_url, payload=LOGIN_OK)
        await session.connect()
        m.get(login_url, payload=LOGIN_OK)
        await session.connect()
        await disconnect_session(m, session)

    assert len(m.requests.get(("GET", URL(login_url)), [])) == 2


# ── debug-mode redaction (non-login endpoints) ─────────────────────────────


async def test_debug_mode_masks_secret_fields_in_non_login_request_and_response(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A credential-like field (e.g. a remote storage secretKey) in a request body or
    response body must be masked in debug output, not just the login endpoint's own
    passwd/otp_code fields."""
    async with connected_session(debug=True) as (session, m):
        m.post(
            f"{BASE_URL}/api/v1/external_storage",
            payload={"id": "abc", "secretKey": "resp-secret-value"},
        )
        await session.post(
            "/api/v1/external_storage",
            json={"accessKey": "AKIA-real-value", "secretKey": "req-secret-value"},
        )
    captured = capsys.readouterr()
    assert "req-secret-value" not in captured.err
    assert "resp-secret-value" not in captured.err
    assert "AKIA-real-value" not in captured.err
    assert '"accessKey": "***"' in captured.err
    assert '"secretKey": "***"' in captured.err


async def test_debug_mode_masks_vault_encryption_key_in_request_and_response(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A remote storage vault's client-side encryption key (storageEncryptionKey on the
    request, encryptionKey on the response) is at least as sensitive as accessKey/secretKey
    — it must be masked in debug output too."""
    async with connected_session(debug=True) as (session, m):
        m.post(
            f"{BASE_URL}/api/v1/external_storage",
            payload={"id": "abc", "encryptionKey": "resp-encryption-key-value"},
        )
        await session.post(
            "/api/v1/external_storage",
            json={"storageEncryptionKey": "req-encryption-key-value"},
        )
    captured = capsys.readouterr()
    assert "req-encryption-key-value" not in captured.err
    assert "resp-encryption-key-value" not in captured.err
    assert '"storageEncryptionKey": "***"' in captured.err
    assert '"encryptionKey": "***"' in captured.err


async def test_debug_mode_masks_secret_fields_in_tuple_list_params(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Query params are sometimes a list of (key, value) tuples rather than a dict
    (WebAPISession.get()/.delete()'s documented `params` type) — a credential-like key in
    that shape must be masked too, not just dict-shaped params."""
    async with connected_session(debug=True) as (session, m):
        m.get(f"{BASE_URL}/api/v1/some_endpoint?limit=5&passwd=leaked-tuple-value", payload={})
        await session.get(
            "/api/v1/some_endpoint",
            params=[("passwd", "leaked-tuple-value"), ("limit", 5)],
        )
    captured = capsys.readouterr()
    assert "leaked-tuple-value" not in captured.err
    assert '"passwd"' in captured.err
    assert '"***"' in captured.err


# ── Console traffic: fetch_cookies() / ws_connect() ───────────────────────

LINK_ORIGIN = "https://apm2.corp.com"
WS_URL = f"{LINK_ORIGIN}/ws/vm-1"


async def test_fetch_cookies_keeps_the_cookies_apart_from_the_login() -> None:
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(f"{LINK_ORIGIN}/link", headers={"Set-Cookie": "side_cookie=1; path=/"})
        login_cookies = {c.key for c in session._session.cookie_jar}  # type: ignore[union-attr]

        assert await session.fetch_cookies(f"{LINK_ORIGIN}/link", shown=LINK_ORIGIN) == (200, {"side_cookie": "1"})
        assert {c.key for c in session._session.cookie_jar} == login_cookies  # type: ignore[union-attr]
        # The login's own cookies are not sent along.
        assert "Cookie" not in (m.requests[("GET", URL(f"{LINK_ORIGIN}/link"))][0].kwargs.get("headers") or {})
        await disconnect_session(m, session)


async def test_fetch_cookies_returns_the_status_without_cookies() -> None:
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        m.get(f"{LINK_ORIGIN}/link", status=404)
        assert await session.fetch_cookies(f"{LINK_ORIGIN}/link", shown=LINK_ORIGIN) == (404, {})
        await session.disconnect()


@pytest.mark.parametrize(("status", "error"), [
    (400, APIError), (401, APIError), (403, PermissionDeniedError), (502, APIError),
])
async def test_ws_connect_rejections(status: int, error: type[APIError]) -> None:
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        m.get(f"{WS_URL}?sharing_id=abc", status=status)
        try:
            with pytest.raises(error) as exc_info:
                await session.ws_connect(WS_URL, params={"sharing_id": "abc"}, cookies={"sharing_sid": "s1"})
        finally:
            await session.disconnect()
    assert type(exc_info.value) is error
    assert exc_info.value.error_code == status
    [request] = m.requests[("GET", URL(f"{WS_URL}?sharing_id=abc"))]
    assert request.kwargs["headers"]["Cookie"] == "sharing_sid=s1"


async def test_console_traffic_debug_output_hides_credentials(capsys: pytest.CaptureFixture[str]) -> None:
    session = make_session(debug=True)
    async with aiointercept(mock_external_urls=True) as m:
        m.get(f"{LINK_ORIGIN}/sharing/SeCrEt1", headers={"Set-Cookie": "c=1; path=/"})
        m.get(f"{WS_URL}?sharing_id=SeCrEt2", status=400)
        try:
            await session.fetch_cookies(f"{LINK_ORIGIN}/sharing/SeCrEt1", shown=f"{LINK_ORIGIN}/sharing/***")
            with pytest.raises(APIError):
                await session.ws_connect(WS_URL, params={"sharing_id": "SeCrEt2"}, cookies={"c": "1"})
        finally:
            await session.disconnect()

    err = capsys.readouterr().err
    assert f"GET {LINK_ORIGIN}/sharing/***" in err
    assert f"WEBSOCKET {WS_URL}" in err
    assert "SeCrEt" not in err


async def test_disconnect_closes_open_console_websockets() -> None:
    server_saw_close = asyncio.Event()

    async def handler(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(protocols=("binary",))
        await ws.prepare(request)
        async for _ in ws:
            pass
        server_saw_close.set()
        return ws

    app = web.Application()
    app.router.add_get("/ws", handler)
    server = TestServer(app)
    await server.start_server()
    try:
        session = make_session()
        ws = await session.ws_connect(
            f"http://{server.host}:{server.port}/ws", params={"sharing_id": "abc"}, cookies={},
        )
        await session.disconnect()

        assert ws.closed
        await asyncio.wait_for(server_saw_close.wait(), 1)
    finally:
        await server.close()
