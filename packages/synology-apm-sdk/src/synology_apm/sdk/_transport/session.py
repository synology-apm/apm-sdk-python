"""Low-level HTTP session management (private module).

Handles APM authentication, `id` session-cookie maintenance, and all REST API request dispatch.
APMClient holds one WebAPISession instance; all HTTP operations go through this class.

Authentication flow:
  1. connect(): GET /webapi/entry.cgi — SYNO.API.Auth v6 login: obtain session cookies.
     Optionally carries otp_code (+ enable_device_token) to verify a two-factor
     code and register a trusted device, or device_id to skip the two-factor
     code using an already-registered device.
  2. 401 re-auth: on a 401 response, log in again as in 1 (reusing device_id, never the
     original otp_code — see _login_params) and retry the request once

Console traffic (fetch_cookies(), ws_connect()) goes to hosts that a sandbox console link
authorizes, on a separate client that keeps no cookies; disconnect() closes that client and
every WebSocket ws_connect() opened.
"""
from __future__ import annotations

import asyncio
import contextlib
import copy
import json
import time
import weakref
from collections.abc import Callable, Mapping
from typing import Any, Protocol

import aiohttp

from .._redact import _redact
from ..exceptions import APMError, AuthenticationError, OTPIncorrectError, OTPRequiredError
from .console import fetch_cookies, ws_connect
from .download import download_file
from .errors import (
    CONNECTION_ERRORS,
    LASTING_LOGIN_REJECTION_CODES,
    connection_error,
    login_error,
    not_apm_error,
    not_connected_error,
    response_error,
)
from .trace import Trace


class Calls(Protocol):
    """What a session asks of the APM host: a login, and one logical API request.

    A request is one call however often it is sent; its retry after a 401 stays inside it, while
    the login that retry needs is a call of its own.
    """

    async def login(self) -> None: ...

    async def request(self, method: str, path: str, *, _reauth: bool = True, **kwargs: Any) -> Any: ...


class _DirectCalls:
    """The calls as the session itself performs them."""

    def __init__(self, session: WebAPISession) -> None:
        self._session = session

    async def login(self) -> None:
        await self._session._do_login()  # noqa: SLF001 -- the session's own calls

    async def request(self, method: str, path: str, *, _reauth: bool = True, **kwargs: Any) -> Any:
        return await self._session._request(method, path, _reauth=_reauth, **kwargs)  # noqa: SLF001 -- the session's own calls


class WebAPISession:
    """Low-level HTTP session for APM connections.

    Args:
        host: APM hostname or IP, supports host:port, e.g. "apm.corp.com" or "apm.corp.com:10443".
              APM requires HTTPS; the SDK prepends the scheme automatically.
        username: Login account.
        password: Login password.
        otp_code: One-time two-factor authentication code. Only meaningful when
            registering a new trusted device — not needed once a trusted device
            has been registered (see device_id).
        device_id: A previously-obtained trusted-device identifier that lets
            this login skip the two-factor code.
        verify_ssl: Whether to verify the SSL certificate. Defaults to True.
            Set to False for self-signed certificates in test environments.
        timeout: Per-request timeout in seconds. Defaults to 300.
        debug: Print requests and responses (credentials redacted) to stderr. Defaults to False.
    """

    def __init__(
        self,
        host: str,
        username: str,
        password: str,
        *,
        otp_code: str | None = None,
        device_id: str | None = None,
        verify_ssl: bool = True,
        timeout: float = 300.0,
        debug: bool = False,
    ) -> None:
        self._base_url = f"https://{host.rstrip('/')}"
        self._username = username
        self._password = password
        self._otp_code = otp_code
        self._device_id = device_id
        # Captured from a login response's "did" when a fresh otp_code-bearing
        # login registers (or re-confirms) a trusted device.
        self._new_device_id: str | None = None
        self._verify_ssl = verify_ssl
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._trace = Trace(debug)
        self._session: aiohttp.ClientSession | None = None
        # Console traffic (see fetch_cookies()/ws_connect()): created on first use, closed by
        # disconnect(). It keeps no cookies, so console cookies never enter the login jar.
        self._side: aiohttp.ClientSession | None = None
        # Closing a client session leaves its established WebSockets open, so disconnect()
        # closes the ones ws_connect() opened itself.
        self._websockets: weakref.WeakSet[aiohttp.ClientWebSocketResponse] = weakref.WeakSet()
        self._connected: bool = False
        # Serializes 401 re-login across concurrent requests: the epoch marks
        # each successful login, so requests that raced on the same expired
        # session re-login only once and the rest just retry.
        self._reauth_lock = asyncio.Lock()
        self._auth_epoch = 0
        # The last rejected re-login, as a copy without traceback, with the epoch it belongs to:
        # a 401 of that epoch raises it instead of logging in. One of LASTING_LOGIN_REJECTION_CODES
        # stays until connect() succeeds; any other goes when the last caller now inside
        # _relogin() leaves, so a later 401 tries the login again.
        self._relogin_callers = 0
        self._rejected_login: tuple[int, APMError] | None = None
        # Set from the start of disconnect() until the next connect(): no re-login may start.
        # A disconnect() that does not finish withdraws it, as the session is still in use.
        self._closing = False
        # What wrap_calls() installed.
        self._wrapped_calls: Calls | None = None

    # ── Public interface ───────────────────────────────────────────────────

    @property
    def base_url(self) -> str:
        """The APM base URL, ``https://<host>[:port]`` as given, without a trailing slash."""
        return self._base_url

    @property
    def debug(self) -> bool:
        """Whether requests and responses are printed to stderr."""
        return self._trace.enabled

    @property
    def device_id(self) -> str | None:
        """The trusted-device id in effect for this session.

        This is the id supplied at construction, or — after a successful
        otp_code-verified login registered/confirmed one — the id APM issued.
        None if two-factor authentication with a trusted device is not in use.
        """
        return self._current_device_id()

    def wrap_calls(self, make: Callable[[Calls], Calls]) -> None:
        """Put make(current calls) in place of the current calls.

        The result may delegate to the calls it is given (to observe or delay them) or replace
        them, so nothing is sent. It takes effect for every later login and API request;
        downloads and console traffic do not go through it.
        """
        self._wrapped_calls = make(self._calls)

    async def connect(self) -> None:
        """Perform the login flow and establish the session.

        GET /webapi/entry.cgi (SYNO.API.Auth v6 login) — obtain session cookies.

        Raises:
            AuthenticationError: Incorrect credentials, account locked, etc.
            OTPRequiredError: Two-factor authentication is required and no
                otp_code / valid trusted-device id was supplied.
            OTPIncorrectError: The supplied otp_code was rejected.
            APIError: Cannot connect to APM, or the host does not answer like one.
            ConnectionTimeoutError: The login timed out.
        """
        self._connected = False  # first, so that no re-login starts while this runs
        if self._session is not None:
            await self._session.close()

        # unsafe=True allows storing cookies for IP-based URLs (aiohttp disallows this by default)
        self._session = aiohttp.ClientSession(
            cookie_jar=aiohttp.CookieJar(unsafe=True),
            timeout=self._timeout,
        )

        try:
            await self._calls.login()
        except BaseException:
            await self._session.close()
            self._session = None
            raise

        self._rejected_login = None
        # A re-login that began before this login may still be rejected; that is not about this one.
        self._auth_epoch += 1
        self._closing = False
        self._connected = True

    async def disconnect(self) -> None:
        """Log out and clean up the session. Safe to call multiple times (idempotent).

        Also closes the console client, and with it every console WebSocket still open.
        """
        self._closing = True
        try:
            for ws in list(self._websockets):
                with contextlib.suppress(Exception):
                    await ws.close()
            self._websockets.clear()
            if self._side is not None:
                await self._side.close()
                self._side = None
            if self._session is None:
                return

            if self._connected:
                # best-effort: logout failure does not affect cleanup
                with contextlib.suppress(Exception):
                    await self._calls.request("GET", "/api/v1/preference/logout", _reauth=False)

            await self._session.close()
            self._session = None
            self._connected = False
        except BaseException:
            self._closing = False
            raise

    async def get(
        self,
        path: str,
        params: dict[str, Any] | list[tuple[str, str | int]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        """Send a GET request with the session cookie attached.

        Args:
            path: API path, e.g. "/api/v1/workload/device_workload".
            params: URL query parameters.
            headers: Additional request headers merged with the session defaults.

        Returns:
            Parsed JSON object (dict or list).

        Raises:
            AuthenticationError: Not connected, session expired and automatic re-login
                failed, or an authentication errorCode in the JSON body.
            OTPRequiredError: The automatic re-login requires two-factor authentication.
            OTPIncorrectError: The automatic re-login's two-factor code was rejected.
            PermissionDeniedError: HTTP 403 or error_code=105.
            ResourceNotFoundError: HTTP 404, error_code=7000/14000, or a backup server that
                does not exist.
            BackupServerDisconnectedError: The designated backup server is disconnected.
            NotSupportedError: HTTP 501 (feature not supported).
            APIError: Cannot connect to APM, other HTTP errors, non-zero errorCode in the
                JSON body, or a body that is not JSON.
            ConnectionTimeoutError: The request or the re-login timed out.
        """
        return await self._calls.request("GET", path, params=params, headers=headers)

    async def post(
        self,
        path: str,
        *,
        json: Any = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        """Send a POST request.

        Args:
            path: API path.
            json: Request body (automatically serialized to JSON).
            headers: Additional request headers merged with the session defaults.

        Returns:
            Parsed JSON object.
        """
        return await self._calls.request("POST", path, json=json, headers=headers)

    async def put(self, path: str, json: Any = None) -> Any:
        """Send a PUT request.

        Args:
            path: API path.
            json: Request body (automatically serialized to JSON).

        Returns:
            Parsed JSON object.
        """
        return await self._calls.request("PUT", path, json=json)

    async def delete(
        self,
        path: str,
        json: Any = None,
        params: dict[str, Any] | list[tuple[str, str | int]] | None = None,
    ) -> Any:
        """Send a DELETE request.

        Args:
            path: API path.
            json: Optional JSON body (required by batch-delete endpoints).
            params: Optional query parameters (dict or list of (key, value) pairs).

        Returns:
            Parsed JSON object (usually an empty `{}`).
        """
        return await self._calls.request("DELETE", path, json=json, params=params)

    async def download_file(
        self,
        url: str,
        dest_path: str,
        on_progress: Callable[[int, int | None], None] | None = None,
    ) -> None:
        """Download a binary file from a full URL and write it to dest_path (streaming).

        The download is staged in a temporary file next to dest_path and moved
        into place only on success; an existing file at dest_path is never
        touched by a failed download.

        Args:
            url:         Full download URL (as returned by the entries:download endpoint).
            dest_path:   Local filesystem path to write the file to.
            on_progress: Optional callback invoked after each chunk is received (disk writes
                         may be buffered and deferred, so this does not imply the bytes are
                         yet durable on disk).
                         Signature: on_progress(bytes_downloaded, total_bytes_or_none).
                         total_bytes_or_none is None when the server omits Content-Length.

        Raises:
            AuthenticationError: Session is not connected.
            APIError: Server returned an error status or an empty file, or could not be reached.
            ConnectionTimeoutError: Connecting or a read timed out.
            OSError: The file could not be written.
        """
        if not self._session or not self._connected:
            raise not_connected_error()

        await download_file(
            self._session, url, dest_path, on_progress,
            ssl=self._ssl_param(), base_url=self._base_url, trace=self._trace,
        )

    @property
    def _calls(self) -> Calls:
        """Where every login and API request goes; read it for each call (see wrap_calls())."""
        # The default is not stored: it refers back to the session, and that cycle would keep a
        # dropped session alive until the garbage collector runs.
        return self._wrapped_calls if self._wrapped_calls is not None else _DirectCalls(self)

    # ── Login helpers ──────────────────────────────────────────────────────

    def _current_device_id(self) -> str | None:
        """The trusted-device id to report and to log in with: the newly issued one first."""
        return self._new_device_id or self._device_id

    def _login_params(self) -> dict[str, str]:
        """Build the SYNO.API.Auth login query params for the current state.

        Pure (no I/O) so the per-scenario param shape is directly unit-testable.
        otp_code (and enable_device_token) are included only when an otp_code is
        in hand; device_id is included whenever known, regardless — this single
        rule is what lets both a fresh OTP-verified login and every later
        device-token-only login (including automatic 401 re-auth, which never
        has an otp_code to resend) share the same code path.
        """
        params = {
            "api": "SYNO.API.Auth",
            "version": "6",
            "method": "login",
            "account": self._username,
            "passwd": self._password,
            "session": "webui",
            "client": "browser",
            "enable_syno_token": "yes",
        }
        if self._otp_code:
            params["otp_code"] = self._otp_code
            params["enable_device_token"] = "yes"
        device_id = self._current_device_id()
        if device_id:
            params["device_id"] = device_id
        return params

    async def _do_login(self) -> None:
        """Perform DSM login and obtain session cookies.

        Raises:
            AuthenticationError: Incorrect credentials or account locked.
            OTPRequiredError: Two-factor authentication is required and no
                otp_code / valid trusted-device id was supplied.
            OTPIncorrectError: The supplied otp_code was rejected.
            APIError: Cannot connect to APM, or the host does not answer like one.
            ConnectionTimeoutError: The login timed out.
        """
        assert self._session is not None
        url = f"{self._base_url}/webapi/entry.cgi"
        params = self._login_params()
        had_otp_code = bool(self._otp_code)

        req_id = self._trace.next_id()
        start = time.monotonic()
        if self._trace.enabled:
            self._trace.request(req_id, "GET", url, params=_redact(params))

        try:
            async with self._session.get(url, params=params, ssl=self._ssl_param()) as resp:
                try:
                    data = await resp.json(content_type=None)
                except CONNECTION_ERRORS:
                    raise  # the body did not arrive; mapped below
                except Exception as exc:
                    raise not_apm_error(self._base_url) from exc

            if self._trace.enabled:
                self._trace.response(
                    req_id, resp.status, _redact(data),
                    method="GET", url=url, duration=time.monotonic() - start,
                )

            if not isinstance(data, dict):
                raise not_apm_error(self._base_url)
            if not data.get("success"):
                raise login_error(data)

            if had_otp_code:
                response_data = data.get("data")
                new_did = response_data.get("did") if isinstance(response_data, dict) else None
                if new_did and new_did != self._device_id:
                    self._new_device_id = new_did
        except CONNECTION_ERRORS as exc:
            raise connection_error(exc, self._base_url, url=url) from None
        finally:
            # otp_code is single-use: clear it so a later automatic 401 re-auth
            # (which reuses this same _do_login()) never resends it.
            self._otp_code = None

    # ── Request dispatcher ─────────────────────────────────────────────────

    async def _request(
        self,
        method: str,
        path: str,
        *,
        _reauth: bool = True,
        **kwargs: Any,
    ) -> Any:
        """Unified HTTP request dispatcher with automatic 401 re-login logic.

        Args:
            method: HTTP method ("GET" / "POST" / "PUT" / "DELETE").
            path: API path (must start with "/").
            _reauth: Whether to allow an automatic retry on 401 (prevents infinite loops; callers should not pass this).
            **kwargs: Extra arguments forwarded to aiohttp (params / json, etc.).

        Returns:
            Parsed JSON object.

        Raises:
            AuthenticationError: Not connected, 401 retry failed, or re-login itself failed.
            PermissionDeniedError: HTTP 403.
            ResourceNotFoundError: HTTP 404.
            NotSupportedError: HTTP 501.
            APIError: HTTP 5xx, non-zero errorCode in the JSON body, or a success
                status with a non-empty body that is not valid JSON.
        """
        if not self._session or not self._connected:
            raise not_connected_error()

        auth_epoch = self._auth_epoch
        url = f"{self._base_url}{path}"

        req_id = self._trace.next_id()
        start = time.monotonic()
        if self._trace.enabled:
            self._trace.request(
                req_id, method, url,
                params=_redact(kwargs.get("params")),
                body=_redact(kwargs.get("json")),
                headers=_redact(kwargs.get("headers")),
            )

        try:
            async with self._session.request(
                method, url, ssl=self._ssl_param(), **kwargs
            ) as resp:
                body, body_valid = await _safe_json(resp)

                if self._trace.enabled:
                    self._trace.response(
                        req_id, resp.status, _redact(body),
                        method=method, url=url, duration=time.monotonic() - start,
                    )

                if resp.status == 401 and _reauth:
                    await self._relogin(auth_epoch)
                    # Not through self._calls: the caller made one request.
                    return await self._request(method, path, _reauth=False, **kwargs)
                error = response_error(resp.status, body, body_valid=body_valid)
                if error is not None:
                    try:
                        raise error
                    finally:
                        del error  # it would keep itself alive through its traceback's frame
                return body
        except CONNECTION_ERRORS as exc:
            raise connection_error(exc, self._base_url, url=url) from None

    async def _relogin(self, auth_epoch: int) -> None:
        """Log in again unless another caller already did since auth_epoch was read.

        Callers that arrive while one login runs share its outcome when that is a success or a
        rejection. A rejection with one of LASTING_LOGIN_REJECTION_CODES is also raised to every
        later caller, without a login, until connect() succeeds. After any other failure the next
        caller logs in itself.

        Raises:
            AuthenticationError: The credentials were rejected, or the session is not connected
                (which includes a connect() in progress) or closing.
            OTPRequiredError: Two-factor authentication is required.
            OTPIncorrectError: The two-factor code was rejected.
            APIError: Cannot connect to APM.
            ConnectionTimeoutError: The login timed out.
        """
        self._relogin_callers += 1
        try:
            async with self._reauth_lock:
                if self._auth_epoch != auth_epoch:
                    return
                if self._closing or not self._connected:
                    raise not_connected_error()
                if self._rejected_login is not None and self._rejected_login[0] == auth_epoch:
                    # A copy per caller: raising one object in several tasks would mix their
                    # tracebacks, and a caller may change the response body of what it caught.
                    raise copy.deepcopy(self._rejected_login[1])
                try:
                    await self._calls.login()
                except (AuthenticationError, OTPRequiredError, OTPIncorrectError) as exc:
                    # The copy leaves out the traceback, cause and context.
                    self._rejected_login = (auth_epoch, copy.deepcopy(exc))
                    raise
                self._auth_epoch += 1
        finally:
            self._relogin_callers -= 1
            if (
                self._relogin_callers == 0
                and self._rejected_login is not None
                and self._rejected_login[1].error_code not in LASTING_LOGIN_REJECTION_CODES
            ):
                self._rejected_login = None

    # ── Console traffic (hosts a link authorizes, not the login session) ──────

    def _side_client(self) -> aiohttp.ClientSession:
        if self._side is None or self._side.closed:
            self._side = aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(), timeout=self._timeout)
        return self._side

    async def fetch_cookies(self, url: str, *, shown: str) -> tuple[int, dict[str, str]]:
        """GET an absolute ``url`` without the login cookies; return its status and the cookies it set.

        Cookies set by redirects on the way count too. ``shown`` replaces the URL in debug
        output (for URLs that are credentials).

        Raises:
            APIError: The host could not be reached.
            ConnectionTimeoutError: The request timed out.
        """
        return await fetch_cookies(
            self._side_client(), url, shown=shown, ssl=self._ssl_param(), trace=self._trace,
        )

    async def ws_connect(
        self, url: str, *, params: Mapping[str, str], cookies: Mapping[str, str],
    ) -> aiohttp.ClientWebSocketResponse:
        """Open a binary WebSocket to an absolute ``url`` with ``cookies``; the caller closes it.

        It is closed by disconnect() at the latest.

        Raises:
            PermissionDeniedError: The handshake was rejected with 403.
            APIError: The handshake was rejected otherwise (error_code is the HTTP status), or
                the host could not be reached.
            ConnectionTimeoutError: The handshake timed out.
        """
        return await ws_connect(
            self._side_client(), url, params=params, cookies=cookies,
            ssl=self._ssl_param(), trace=self._trace, websockets=self._websockets,
        )

    def _ssl_param(self) -> bool:
        """Return the ssl parameter value for aiohttp.

        False → disable SSL verification (self-signed certificates in test environments)
        True  → use aiohttp default SSL verification
        """
        return self._verify_ssl


async def _safe_json(resp: aiohttp.ClientResponse) -> tuple[Any, bool]:
    """Attempt to parse the response as JSON.

    Returns (body, valid): an empty body yields ({}, True); a non-empty body
    that is not valid JSON yields ({}, False) so the caller can decide whether
    that is fatal (2xx success path) or best-effort (error-message mining).
    """
    try:
        text = await resp.text()
    except UnicodeDecodeError:
        return {}, False
    if not text.strip():
        return {}, True
    try:
        return json.loads(text), True
    except ValueError:
        return {}, False
