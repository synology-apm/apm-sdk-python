"""How failures become SDK exceptions (private module).

Pure functions: an HTTP status with its parsed body, an API error code in a body, a failed
login's body, or a connection-level exception, each to the exception to raise. They return the
exception and leave raising (and `from None`) to the caller.
"""
from __future__ import annotations

import re
import ssl
from typing import Any

import aiohttp

from ..exceptions import (
    APIError,
    APMError,
    AuthenticationError,
    BackupServerDisconnectedError,
    ConnectionTimeoutError,
    NotSupportedError,
    OTPIncorrectError,
    OTPRequiredError,
    PermissionDeniedError,
    ResourceNotFoundError,
)

# Synology SYNO.API.Auth error codes
_SYNO_AUTH_ERROR_MESSAGES: dict[int, str] = {
    119: "Session expired",
    400: "Incorrect username or password",
    401: "Account is disabled",
    402: "Permission denied",
    403: "Two-step verification required",
    404: "Two-step verification code incorrect",
    406: "Account is locked or expired",
    407: "Email verification required",
    430: "Login challenge token missing (ik_message required)",
}

# Login error codes that are about the account, its credentials or its trusted device: sending the
# same login again gets the same answer, and repeating it can lock the account.
LASTING_LOGIN_REJECTION_CODES: frozenset[int] = frozenset({400, 401, 402, 403, 404, 406, 407})

# APM REST API error codes that map to specific exception subclasses
_AUTH_ERROR_CODES: frozenset[int] = frozenset(_SYNO_AUTH_ERROR_MESSAGES)
_PERMISSION_DENIED_CODES: frozenset[int] = frozenset({105})
_NOT_FOUND_CODES: frozenset[int] = frozenset({7000, 14000})
_DISCONNECTED_SERVER_CODE = 2003
_BACKUP_SERVER_NOT_FOUND_CODE = 1402


def not_connected_error() -> AuthenticationError:
    """The error for a call on a session that is not connected."""
    return AuthenticationError("Session is not connected. Call connect() first.")


# ── Login responses ────────────────────────────────────────────────────────


def login_error(data: dict[str, Any]) -> AuthenticationError | OTPRequiredError | OTPIncorrectError:
    """Map a SYNO.API.Auth login response without success to the exception to raise.

    Only for an actual login response. The two-factor distinction is only meaningful there: an
    unrelated business-API call that happens to carry errorCode 403/404 in its body has nothing
    to do with two-factor authentication, so api_error() keeps returning plain
    AuthenticationError for these codes rather than sharing this function.
    """
    error = data.get("error")
    raw_code = error.get("code") if isinstance(error, dict) else None
    code: int | None = raw_code if isinstance(raw_code, int) else None
    message = (
        _SYNO_AUTH_ERROR_MESSAGES[code]
        if code is not None and code in _SYNO_AUTH_ERROR_MESSAGES
        else f"Login failed (error code {raw_code})"
    )
    if code == 403:
        return OTPRequiredError(message, error_code=code, response_body=data)
    if code == 404:
        return OTPIncorrectError(message, error_code=code, response_body=data)
    return AuthenticationError(message, error_code=code, response_body=data)


def not_apm_error(base_url: str) -> APIError:
    """The error for a login answered with something other than a JSON object."""
    return APIError(
        f"Cannot connect to {base_url}: unexpected response format. "
        "Verify the host is running Synology ActiveProtect Manager."
    )


# ── Business-API responses ─────────────────────────────────────────────────


def response_error(status: int, body: Any, *, body_valid: bool) -> APMError | None:
    """Return the exception for a business-API response; None when it is a success.

    body is the parsed body, ``{}`` when it was not valid JSON (body_valid is False then).
    """
    if status >= 400:
        return _http_error(status, body)
    if not body_valid:
        return APIError(
            f"Unexpected non-JSON response from the server (HTTP {status}).",
            error_code=status,
        )
    return api_error(body) if isinstance(body, dict) else None


def _http_error(status: int, body: Any) -> APMError:
    """Map an HTTP error status (400 and up) and its parsed body to the exception to raise."""
    if status == 401:
        return AuthenticationError(
            "Session expired and re-authentication failed.",
            response_body=body,
        )
    if status == 403:
        return PermissionDeniedError(
            _extract_error_message(body, "Permission denied"),
            error_code=403, response_body=body,
        )
    if status == 404:
        return ResourceNotFoundError(
            _extract_error_message(body, "Resource not found"),
            resource_type="unknown", resource_id="", error_code=404, response_body=body,
        )
    if status == 501:
        return NotSupportedError(
            "Feature not supported by this APM version.",
            error_code=501,
            response_body=body,
        )
    if status >= 500:
        detail_code = _get_detail_error_code(body)
        if detail_code == _DISCONNECTED_SERVER_CODE:
            return BackupServerDisconnectedError(
                "The designated backup server is disconnected.",
                error_code=_DISCONNECTED_SERVER_CODE,
                response_body=body,
            )
        if detail_code == _BACKUP_SERVER_NOT_FOUND_CODE:
            return ResourceNotFoundError(
                "Backup server not found.",
                resource_type="BackupServer",
                resource_id="",
                error_code=_BACKUP_SERVER_NOT_FOUND_CODE,
                response_body=body,
            )
        return APIError(
            _get_detail_error_message(body)
            or _extract_error_message(body, f"Server error: HTTP {status}"),
            error_code=detail_code if detail_code else status,
            response_body=body,
        )
    return APIError(
        _extract_error_message(body, f"HTTP error {status}"),
        error_code=status, response_body=body,
    )


def api_error(data: dict[str, Any]) -> APMError | None:
    """Return the exception for the API error code in a JSON body; None when it has none.

    Applies to every response with a status below 400, because APM returns HTTP 200 even for
    certain errors (e.g. name conflicts on create/update) and signals them via a non-zero
    errorCode in the body instead of an HTTP error status.

    APM REST API uses three error formats:
    - {"error": {"code": N, "message": "..."}}          (Synology WebAPI format)
    - {"errorCode": N, "message": "..."}                 (APM REST format)
    - {"success": false, "error": {"errorCode": N, ...}} (APM REST nested format)
    All three may return errorCode 0 for success; only non-zero codes are errors.
    """
    code: int | None = None
    msg: str = "API error"

    error_obj = data.get("error")
    if isinstance(error_obj, dict):
        # Format 1: error.code (Synology WebAPI)
        c = error_obj.get("code")
        if c is not None and int(c) != 0:
            code = int(c)
            msg = error_obj.get("message") or "API error"
        # Format 3: error.errorCode (APM REST nested)
        if code is None:
            c = error_obj.get("errorCode")
            if c is not None and int(c) != 0:
                code = int(c)
                msg = error_obj.get("message") or "API error"

    # Format 2: top-level errorCode (APM REST)
    if code is None:
        c = data.get("errorCode")
        if c is not None and int(c) != 0:
            code = int(c)
            msg = data.get("message") or "API error"

    return None if code is None else _error_for_code(code, msg, data)


def _error_for_code(code: int, message: str, response_body: Any) -> APMError:
    """Map a known business-API error code to the exception to raise.

    Codes 403/404 always give plain AuthenticationError here, never
    OTPRequiredError/OTPIncorrectError: this is not a login response, so a numeric-code
    collision with the login-specific two-factor codes must not be misreported as a two-factor
    failure. Only login_error() makes that distinction.
    """
    if code in _AUTH_ERROR_CODES:
        return AuthenticationError(message, error_code=code, response_body=response_body)

    if code in _PERMISSION_DENIED_CODES:
        return PermissionDeniedError(message, error_code=code, response_body=response_body)

    if code in _NOT_FOUND_CODES:
        return ResourceNotFoundError(
            message, resource_type="unknown", resource_id="", error_code=code, response_body=response_body
        )

    return APIError(message, error_code=code, response_body=response_body)


def _extract_error_message(body: Any, default: str) -> str:
    """Extract the most specific error message from an API response body.

    Checks body["error"]["message"] first (nested format), then body["message"]
    (flat format), then falls back to *default*.
    """
    if not isinstance(body, dict):
        return default
    error_obj = body.get("error")
    if isinstance(error_obj, dict) and error_obj.get("message"):
        return str(error_obj["message"])
    return str(body.get("message")) if body.get("message") else default


def _get_details_list(body: Any) -> list[Any] | None:
    """Extract error.details as a list from an APM error response body, if present."""
    if not isinstance(body, dict):
        return None
    error = body.get("error")
    if not isinstance(error, dict):
        return None
    details = error.get("details")
    return details if isinstance(details, list) else None


def _get_first_detail(body: Any) -> dict[str, Any] | None:
    """Return error.details[0] as a dict from an APM error response body, if present."""
    details = _get_details_list(body)
    if not details:
        return None
    first = details[0]
    return first if isinstance(first, dict) else None


def _get_detail_error_code(body: Any) -> int | None:
    """Extract error.details[0].errorCode from an APM error response body, if present."""
    first = _get_first_detail(body)
    if first is None:
        return None
    code = first.get("errorCode")
    return int(code) if isinstance(code, int) else None


def _get_detail_error_message(body: Any) -> str | None:
    """Extract error.details[0].message from an APM error response body, if present.

    This is the provider-specific diagnostic text (e.g. describing an invalid access key or
    an unrecognized tenant/application) — more specific than error.message (the
    operation-level text, e.g. "check storage connect failed").
    """
    first = _get_first_detail(body)
    if first is None:
        return None
    msg = first.get("message")
    return str(msg) if msg else None


def all_detail_codes(body: Any) -> set[int]:
    """Extract all errorCode values from error.details[*].errorCode."""
    details = _get_details_list(body)
    if details is None:
        return set()
    result: set[int] = set()
    for entry in details:
        if isinstance(entry, dict):
            code = entry.get("errorCode")
            if isinstance(code, int):
                result.add(code)
    return result


def has_detail_code(body: Any, code: int) -> bool:
    """Return True if the given errorCode appears in error.details[*].errorCode."""
    return code in all_detail_codes(body)


# ── Connection errors and URL masking ──────────────────────────────────────

# Every flow that talks to a server (login, API request, download_file(), fetch_cookies(),
# ws_connect()) catches this tuple and raises what connection_error() returns `from None`:
# the original's text names the request URL, which can hold credentials, and a chained exception
# would print it in tracebacks.
CONNECTION_ERRORS = (aiohttp.ClientError, ssl.SSLError, TimeoutError)


def connection_error(
    exc: BaseException, base_url: str, *, url: str, context: str = "",
) -> APMError:
    """Map an aiohttp/ssl/timeout exception to the SDK exception to raise.

    url is the request URL; it and every other URL in the exception's text are masked
    (see _masked_error_text()).
    context overrides the connect/timeout wording for non-request flows (e.g. downloads).
    """
    detail = _masked_error_text(exc, url)
    if isinstance(exc, aiohttp.ClientConnectorCertificateError):
        return APIError(
            f"SSL certificate verification failed for {base_url}. "
            "Use verify_ssl=False for self-signed certificates."
        )
    if isinstance(exc, (aiohttp.ServerTimeoutError, TimeoutError)):
        msg = f"{context} timed out: {detail}" if context else f"Request to {base_url} timed out: {detail}"
        return ConnectionTimeoutError(msg)
    target = f"{context} URL" if context else base_url
    return APIError(f"Cannot connect to {target}: {detail}")


# A URL's scheme and host, without the user info in between.
_URL_ORIGIN = r"([a-z][a-z0-9+.-]*://)(?:[^/?#\s]*@)?([^/?#\s]*)"


def origin_of(url: str) -> str:
    """Return <scheme>://<host[:port]> of url, or "" when it has none (it may be malformed)."""
    match = re.match(_URL_ORIGIN, url, flags=re.IGNORECASE)
    return match[1] + match[2] if match else ""


def masked_url(origin: str) -> str:
    return f"{origin}/***"


def _masked_error_text(exc: BaseException, url: str) -> str:
    """Return exc's text with every URL, and url's path and query on their own, as origin/***.

    Every URL, not only url: aiohttp names the URL it was requesting, which is normalized,
    carries the query params, and after a redirect is another URL.
    """
    # These hold a URL that may be malformed or have no host, so no pattern would find its end.
    if isinstance(exc, aiohttp.InvalidURL):
        masked = masked_url(origin_of(str(exc.url)))
        return f"{masked} - {exc.description}" if exc.description else masked
    if isinstance(exc, aiohttp.NonHttpUrlClientError):
        return masked_url(origin_of(str(exc)))

    pattern = rf"{_URL_ORIGIN}[/?#]\S*"
    path, _, query = re.sub(_URL_ORIGIN, "", url, count=1, flags=re.IGNORECASE).partition("?")
    # A bare "/" is no secret and would match unrelated text, so it counts only with its query.
    target = path if len(path) > 1 else f"/?{query}" if query else ""
    if target:
        pattern += rf"|{re.escape(target)}\S*"
    return re.sub(
        pattern,
        lambda m: masked_url(m[1] + m[2] if m[1] else origin_of(url)),
        str(exc),
        flags=re.IGNORECASE,
    )
