"""Unit tests for synology_apm.sdk._transport.WebAPISession: error handling.

Covers HTTP status code → exception mapping, JSON body error code mapping, and
SSL/connection-level error handling. Uses aiointercept to mock all HTTP requests;
no real APM connection required. The SSL/connection section reproduces real
network failure conditions (a genuinely untrusted TLS cert, a real closed port,
a real slow response past a tiny timeout) rather than injecting fake exception
instances, since aiointercept has no equivalent to aioresponses' exception=<instance>.
"""
from __future__ import annotations

import asyncio
import contextlib
import errno
import re
import ssl
import traceback
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any
from unittest.mock import patch

import aiohttp
import pytest
from aiointercept import CallbackResult, aiointercept

from synology_apm.sdk._transport import WebAPISession
from synology_apm.sdk.exceptions import (
    APIError,
    APMError,
    AuthenticationError,
    BackupServerDisconnectedError,
    ConnectionTimeoutError,
    NotSupportedError,
    PermissionDeniedError,
    ResourceNotFoundError,
)
from tests.unit.sdk.conftest import (
    BASE_URL,
    HOST,
    LOGIN_OK,
    LOGOUT_OK,
    TESTUSER_LOGIN_URL,
    closed_port,
    tls_test_server,
)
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


# ── HTTP status code → exception mapping ──────────────────────────────────


async def test_403_raises_permission_denied_error() -> None:
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(f"{BASE_URL}/api/v1/plan/backup_plan", status=403)
        with pytest.raises(PermissionDeniedError):
            await session.get("/api/v1/plan/backup_plan")
        await session.disconnect()


async def test_404_raises_resource_not_found_error() -> None:
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(f"{BASE_URL}/api/v1/workload/device_workload/bad-id", status=404)
        with pytest.raises(ResourceNotFoundError):
            await session.get("/api/v1/workload/device_workload/bad-id")
        await session.disconnect()


async def test_501_raises_not_supported_error() -> None:
    """HTTP 501 should raise NotSupportedError (as of APM 1.2, returns 501 for M365 workloads)."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(f"{BASE_URL}/api/v1/workload/m365_workload", status=501)
        with pytest.raises(NotSupportedError):
            await session.get("/api/v1/workload/m365_workload")
        await session.disconnect()


async def test_500_raises_api_error() -> None:
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(f"{BASE_URL}/api/v1/workload/device_workload", status=500)
        with pytest.raises(APIError) as exc_info:
            await session.get("/api/v1/workload/device_workload")
        await session.disconnect()

    assert exc_info.value.error_code == 500
    assert exc_info.value.message == "Server error: HTTP 500"


async def test_500_message_prefers_detail_message_over_generic_text() -> None:
    """error.details[0].message (the provider-specific diagnostic, e.g. an auth failure reason)
    is more useful than the generic 'Server error: HTTP 500' and should be preferred."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(
            f"{BASE_URL}/api/v1/workload/device_workload",
            status=500,
            payload={
                "error": {
                    "code": 500,
                    "status": "Internal Server Error",
                    "message": "check storage connect failed",
                    "details": [
                        {
                            "@type": "type.googleapis.com/api.ErrorDetail",
                            "errorCode": 3000,
                            "message": "Invalid access key id or signature.",
                        }
                    ],
                }
            },
        )
        with pytest.raises(APIError) as exc_info:
            await session.get("/api/v1/workload/device_workload")
        await session.disconnect()

    assert exc_info.value.error_code == 3000
    assert exc_info.value.message == "Invalid access key id or signature."


async def test_500_message_falls_back_to_top_level_error_message_without_details() -> None:
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(
            f"{BASE_URL}/api/v1/workload/device_workload",
            status=500,
            payload={"error": {"code": 500, "message": "scan backup server failed"}},
        )
        with pytest.raises(APIError) as exc_info:
            await session.get("/api/v1/workload/device_workload")
        await session.disconnect()

    assert exc_info.value.message == "scan backup server failed"


async def test_error_detail_code_2003_raises_backup_server_disconnected() -> None:
    """error.details[0].errorCode=2003 (backup server disconnected) should raise BackupServerDisconnectedError."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(
            f"{BASE_URL}/api/v1/workload/device_workload",
            status=503,
            payload={
                "error": {
                    "code": 503,
                    "status": "Service Unavailable",
                    "message": "server tunnel invoke failed",
                    "details": [
                        {
                            "@type": "type.googleapis.com/api.ErrorDetail",
                            "errorCode": 2003,
                            "message": "connect node failed",
                        }
                    ],
                }
            },
        )
        with pytest.raises(BackupServerDisconnectedError) as exc_info:
            await session.get("/api/v1/workload/device_workload")
        await session.disconnect()

    assert exc_info.value.error_code == 2003


async def test_error_detail_code_1402_raises_resource_not_found() -> None:
    """error.details[0].errorCode=1402 (backup server ID not found) should raise ResourceNotFoundError."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(
            f"{BASE_URL}/api/v1/workload/device_workload",
            status=500,
            payload={
                "error": {
                    "code": 500,
                    "status": "Internal Server Error",
                    "message": "backup server not found",
                    "details": [
                        {
                            "@type": "type.googleapis.com/api.ErrorDetail",
                            "errorCode": 1402,
                            "message": "backup server not found",
                        }
                    ],
                }
            },
        )
        with pytest.raises(ResourceNotFoundError) as exc_info:
            await session.get("/api/v1/workload/device_workload")
        await session.disconnect()

    assert exc_info.value.error_code == 1402


# ── JSON body error code mapping ───────────────────────────────────────────


async def test_error_code_in_body_format1_raises_api_error() -> None:
    """{"error": {"code": N, "message": "..."}} format should raise the corresponding exception."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(
            f"{BASE_URL}/api/v1/plan/backup_plan",
            payload={"error": {"code": 7003, "message": "workload can not change to backup plan"}},
        )
        with pytest.raises(APIError) as exc_info:
            await session.get("/api/v1/plan/backup_plan")
        await session.disconnect()

    assert exc_info.value.error_code == 7003


async def test_error_code_in_body_format2_raises_api_error() -> None:
    """{"errorCode": N, "message": "..."} format should raise the corresponding exception."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.put(
            f"{BASE_URL}/api/v1/workload/device_workloads/plan",
            payload={"errorCode": 7003, "message": "workload can not change to backup plan"},
        )
        with pytest.raises(APIError) as exc_info:
            await session.put("/api/v1/workload/device_workloads/plan", json={})
        await session.disconnect()

    assert exc_info.value.error_code == 7003


async def test_error_code_7000_in_body_raises_resource_not_found() -> None:
    """errorCode=7000 (resource not found) should raise ResourceNotFoundError."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(
            f"{BASE_URL}/api/v1/workload/device_workload/missing-id",
            payload={"message": "resource not found", "errorCode": 7000},
        )
        with pytest.raises(ResourceNotFoundError) as exc_info:
            await session.get("/api/v1/workload/device_workload/missing-id")
        await session.disconnect()

    assert exc_info.value.error_code == 7000


async def test_error_code_105_in_body_raises_permission_denied() -> None:
    """error.code=105 (permission denied) should raise PermissionDeniedError."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(
            f"{BASE_URL}/api/v1/plan/backup_plan",
            payload={"error": {"code": 105, "message": "permission denied"}},
        )
        with pytest.raises(PermissionDeniedError) as exc_info:
            await session.get("/api/v1/plan/backup_plan")
        await session.disconnect()

    assert exc_info.value.error_code == 105


async def test_error_code_119_in_body_raises_authentication_error() -> None:
    """errorCode=119 (session expired) should raise AuthenticationError."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(
            f"{BASE_URL}/api/v1/workload/device_workload",
            payload={"errorCode": 119, "message": "session expired"},
        )
        with pytest.raises(AuthenticationError) as exc_info:
            await session.get("/api/v1/workload/device_workload")
        await session.disconnect()

    assert exc_info.value.error_code == 119


async def test_zero_error_code_in_body_is_not_an_error() -> None:
    """errorCode=0 is treated as success and should not raise an exception."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(
            f"{BASE_URL}/api/v1/workload/device_workload",
            payload={"workloads": [], "total": 0, "errorCode": 0},
        )
        result = await session.get("/api/v1/workload/device_workload")
        await disconnect_session(m, session)

    assert result["total"] == 0


async def test_success_response_without_error_fields_is_not_an_error() -> None:
    """Normal response (no error / errorCode fields) should not raise an exception."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(
            f"{BASE_URL}/api/v1/infra/backup_server",
            payload={"backupServers": [{"id": "srv-1"}], "total": 1},
        )
        result = await session.get("/api/v1/infra/backup_server")
        await disconnect_session(m, session)

    assert len(result["backupServers"]) == 1


# ── SSL / connection error handling ────────────────────────────────────────
#
# aiointercept intercepts at the DNS/connector layer and never terminates real
# TLS, and its exception= only supports a generic connection-close (no typed
# aiohttp/ssl exception injection) — so these reproduce real network failure
# conditions instead of injecting fake exception instances: a genuinely
# untrusted TLS certificate (tls_test_server), a real closed port
# (closed_port), and a real slow response past a deliberately tiny timeout.


async def test_connect_ssl_cert_error_raises_api_error_with_hint() -> None:
    """SSL certificate verification failure should raise APIError with an actionable hint, not the raw aiohttp exception."""
    async with tls_test_server() as host_port:
        session = WebAPISession(host_port, "testuser", "testpass", verify_ssl=True)
        with pytest.raises(APIError) as exc_info:
            await session.connect()

    assert "ssl certificate verification failed" in exc_info.value.message.lower()
    assert "verify_ssl=false" in exc_info.value.message.lower()
    assert session._connected is False


async def test_connect_connection_refused_raises_api_error() -> None:
    """When the host is unreachable, should raise APIError rather than the raw aiohttp exception."""
    session = WebAPISession(f"127.0.0.1:{closed_port()}", "testuser", "testpass", verify_ssl=False)
    with pytest.raises(APIError) as exc_info:
        await session.connect()

    assert "cannot connect" in exc_info.value.message.lower()
    assert session._connected is False


async def test_request_connection_error_during_api_call_raises_api_error() -> None:
    """Connection error during an API call (after connect) should be wrapped as APIError."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(f"{BASE_URL}/api/v1/workload/device_workload", exception=True)
        with pytest.raises(APIError) as exc_info:
            await session.get("/api/v1/workload/device_workload")
        await disconnect_session(m, session)

    assert "cannot connect" in exc_info.value.message.lower()


async def test_connect_server_timeout_raises_connection_timeout_error() -> None:
    """A login response slower than the session timeout should raise ConnectionTimeoutError, not APIError."""
    session = WebAPISession(HOST, "testuser", "testpass", verify_ssl=False, timeout=0.05)

    async def slow_login(url: Any, **kwargs: Any) -> CallbackResult:
        await asyncio.sleep(1)
        return CallbackResult(payload=LOGIN_OK)

    async with aiointercept(mock_external_urls=True) as m:
        m.get(TESTUSER_LOGIN_URL, callback=slow_login)
        with pytest.raises(ConnectionTimeoutError) as exc_info:
            await session.connect()

    assert "timed out" in exc_info.value.message.lower()
    assert session._connected is False


async def test_request_server_timeout_raises_connection_timeout_error() -> None:
    """A response slower than the session timeout should raise ConnectionTimeoutError.

    timeout=0.5 (not the tighter 0.05 used elsewhere) because this session's
    timeout also governs the plain, non-slow login performed by
    connect_session() during setup — a generous budget avoids that real
    (if fast) loopback round-trip spuriously exceeding the timeout under load,
    while staying comfortably under slow_response's deliberate 1s delay.
    """
    session = make_session(timeout=0.5)

    async def slow_response(url: Any, **kwargs: Any) -> CallbackResult:
        await asyncio.sleep(1)
        return CallbackResult(payload={})

    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(f"{BASE_URL}/api/v1/workload/device_workload", callback=slow_response)
        with pytest.raises(ConnectionTimeoutError) as exc_info:
            await session.get("/api/v1/workload/device_workload")
        await disconnect_session(m, session)

    assert "timed out" in exc_info.value.message.lower()


async def test_request_server_disconnected_raises_api_error_cannot_connect() -> None:
    """A dropped connection mid-request should raise APIError with 'Cannot connect'.

    exception=True force-closes the connection from the server side, which is a
    real aiohttp.ServerDisconnectedError on the client — not a fabricated one.
    """
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(f"{BASE_URL}/api/v1/workload/device_workload", exception=True)
        with pytest.raises(APIError) as exc_info:
            await session.get("/api/v1/workload/device_workload")
        await disconnect_session(m, session)

    assert "cannot connect" in exc_info.value.message.lower()
    assert not isinstance(exc_info.value, ConnectionTimeoutError)


# ── _request() error handling ──────────────────────────────────────────────────


async def test_request_4xx_range_raises_api_error() -> None:
    """_request() raises APIError for 4xx responses not covered by specific handlers (e.g. 408)."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(f"{BASE_URL}/api/v1/workload/device_workload",
              status=408, payload={"message": "Request Timeout"})
        with pytest.raises(APIError) as exc_info:
            await session.get("/api/v1/workload/device_workload")
        await disconnect_session(m, session)

    assert exc_info.value.error_code == 408
    assert "Request Timeout" in exc_info.value.message


async def test_request_400_with_nested_error_message_surfaces_message() -> None:
    """HTTP 400 with {"error": {"message": "..."}} structure should use the nested message, not 'HTTP error 400'."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.post(
            f"{BASE_URL}/api/v1/application/m365/tenant/auto_backup_rule",
            status=400,
            payload={
                "error": {
                    "code": 400,
                    "status": "Bad Request",
                    "message": "should not have multiple 'M365AutoBackupRule' with same plan x backup server x tenant",
                    "details": [],
                }
            },
        )
        with pytest.raises(APIError) as exc_info:
            await session.post("/api/v1/application/m365/tenant/auto_backup_rule", json={})
        await disconnect_session(m, session)

    assert exc_info.value.error_code == 400
    assert "should not have multiple" in exc_info.value.message


async def test_request_4xx_nested_error_message_takes_priority_over_top_level() -> None:
    """When both body["message"] and body["error"]["message"] are present, error.message wins."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(
            f"{BASE_URL}/api/v1/workload/device_workload",
            status=400,
            payload={"message": "generic top-level", "error": {"message": "specific nested"}},
        )
        with pytest.raises(APIError) as exc_info:
            await session.get("/api/v1/workload/device_workload")
        await disconnect_session(m, session)

    assert "specific nested" in exc_info.value.message
    assert "generic top-level" not in exc_info.value.message


async def test_request_4xx_non_dict_error_field_falls_back_to_top_level_message() -> None:
    """When body["error"] is not a dict (e.g. a string), fall back to body["message"]."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(
            f"{BASE_URL}/api/v1/workload/device_workload",
            status=400,
            payload={"error": "plain error string", "message": "top-level message"},
        )
        with pytest.raises(APIError) as exc_info:
            await session.get("/api/v1/workload/device_workload")
        await disconnect_session(m, session)

    assert "top-level message" in exc_info.value.message


async def test_request_ssl_cert_error_raises_api_error() -> None:
    """_request() wraps ClientConnectorCertificateError in APIError with SSL hint.

    A WebAPISession is bound to one host and one verify_ssl setting for its
    whole lifetime, so there is no way for a later request on an
    already-connected session to newly fail cert validation that an earlier
    connect() on the same host already passed — connecting with
    verify_ssl=True against a genuinely untrusted cert fails at connect()
    itself (see test_connect_ssl_cert_error_raises_api_error_with_hint).
    Reproduce the "_request() has its own cert-error handling" scenario
    instead by connecting with verify_ssl=False (succeeds despite the bad
    cert) and then flipping to True for the one subsequent request that
    should fail — session._verify_ssl is used here only to set up the
    scenario, never asserted on.
    """
    async with tls_test_server() as host_port:
        session = WebAPISession(host_port, "testuser", "testpass", verify_ssl=False)
        await session.connect()

        session._verify_ssl = True
        with pytest.raises(APIError, match="SSL certificate"):
            await session.get("/api/v1/workload/device_workload")
        await session.disconnect()


# ── _get_detail_error_code ────────────────────────────────────────────────────


async def test_get_detail_error_code_error_is_not_dict() -> None:
    """A 500 with {"error": "string"} (not a dict) falls through to generic APIError."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(f"{BASE_URL}/api/v1/workload/device_workload",
              status=500, payload={"error": "plain string error"})
        with pytest.raises(APIError, match="HTTP 500"):
            await session.get("/api/v1/workload/device_workload")
        await disconnect_session(m, session)


async def test_get_detail_error_code_missing_details_key() -> None:
    """A 500 with {"error": {}} (no "details" key) falls through to generic APIError."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(f"{BASE_URL}/api/v1/workload/device_workload",
              status=500, payload={"error": {"code": 9999}})
        with pytest.raises(APIError, match="HTTP 500"):
            await session.get("/api/v1/workload/device_workload")
        await disconnect_session(m, session)


async def test_get_detail_error_code_empty_details_list() -> None:
    """A 500 with {"error": {"details": []}} (empty list) falls through to generic APIError."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(f"{BASE_URL}/api/v1/workload/device_workload",
              status=500, payload={"error": {"details": []}})
        with pytest.raises(APIError, match="HTTP 500"):
            await session.get("/api/v1/workload/device_workload")
        await disconnect_session(m, session)


async def test_get_detail_error_code_first_detail_not_dict() -> None:
    """A 500 with {"error": {"details": ["not-a-dict"]}} falls through to generic APIError."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(f"{BASE_URL}/api/v1/workload/device_workload",
              status=500, payload={"error": {"details": ["not-a-dict"]}})
        with pytest.raises(APIError, match="HTTP 500"):
            await session.get("/api/v1/workload/device_workload")
        await disconnect_session(m, session)


async def test_request_4xx_non_dict_body_falls_back_to_default_message() -> None:
    """A 4xx response whose JSON body is not a dict (e.g. a list) should fall back to the default message."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(f"{BASE_URL}/api/v1/workload/device_workload", status=400, payload=["unexpected", "list", "body"])
        with pytest.raises(APIError) as exc_info:
            await session.get("/api/v1/workload/device_workload")
        await disconnect_session(m, session)

    assert "HTTP error 400" in exc_info.value.message


async def test_success_response_invalid_utf8_body_raises_api_error() -> None:
    """A 2xx response whose body cannot be decoded as UTF-8 should raise APIError, not propagate UnicodeDecodeError."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(
            f"{BASE_URL}/api/v1/workload/device_workload",
            status=200,
            body=b"\xff\xfe\xfd",
            content_type="application/json",
        )
        with pytest.raises(APIError, match="non-JSON response"):
            await session.get("/api/v1/workload/device_workload")
        await disconnect_session(m, session)


async def test_success_response_non_dict_json_body_is_returned_as_is() -> None:
    """A 2xx response whose JSON body is a list (not a dict) should be returned unchanged, skipping error-code checks."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(f"{BASE_URL}/api/v1/workload/device_workload", status=200, payload=["a", "b"])
        result = await session.get("/api/v1/workload/device_workload")
        await disconnect_session(m, session)

    assert result == ["a", "b"]


async def test_error_code_in_body_format3_nested_raises_api_error() -> None:
    """{"error": {"errorCode": N, "message": "..."}} nested format should raise the corresponding exception."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.post(
            f"{BASE_URL}/api/v1/workload/m365_workload/batch",
            payload={"success": False, "error": {"errorCode": 7003, "message": "workload can not change to backup plan"}},
        )
        with pytest.raises(APIError) as exc_info:
            await session.post("/api/v1/workload/m365_workload/batch", json={})
        await session.disconnect()

    assert exc_info.value.error_code == 7003
    assert "workload can not change" in exc_info.value.message


# ── Null vs. absent JSON field handling ────────────────────────────────────
# (see SDK README "Null vs. Absent JSON Field Handling")


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        # Format 1: error.code (Synology WebAPI)
        ("get", "/api/v1/plan/backup_plan",
         {"error": {"code": 7003, "message": None}}),
        # Format 3: error.errorCode (APM REST nested)
        ("post", "/api/v1/workload/m365_workload/batch",
         {"success": False, "error": {"errorCode": 7003, "message": None}}),
        # Format 2: top-level errorCode (APM REST)
        ("put", "/api/v1/workload/device_workloads/plan",
         {"errorCode": 7003, "message": None}),
    ],
)
async def test_api_error_null_message_falls_back_to_default(
    method: str, path: str, payload: dict[str, Any],
) -> None:
    """"message" present as JSON null (not absent) in any of the three error-code body formats
    must fall back to the default "API error" text, not surface None as the exception message."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        getattr(m, method)(f"{BASE_URL}{path}", payload=payload)
        call_kwargs: dict[str, Any] = {} if method == "get" else {"json": {}}
        with pytest.raises(APIError) as exc_info:
            await getattr(session, method)(path, **call_kwargs)
        await session.disconnect()

    assert exc_info.value.error_code == 7003
    assert exc_info.value.message == "API error"


async def test_login_failure_with_null_error_field_raises_generic_message() -> None:
    """success=False with "error": null (present but JSON null, not absent) must not crash
    login; it falls back to the same generic "error code None" message as an absent error
    key."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        m.get(TESTUSER_LOGIN_URL, payload={"success": False, "error": None})
        with pytest.raises(AuthenticationError) as exc_info:
            await session.connect()

    assert exc_info.value.error_code is None
    assert "error code none" in exc_info.value.message.lower()


# ── Bearer links in connection-error messages ──────────────────────────────
#
# A download link and a sandbox console link are credentials: no error of the flows that open
# them may show the link's path or query.

LINK_ORIGIN = "https://apm2.corp.com"
LINK_PATH = "/dl/SeCrEtPath"
LINK = f"{LINK_ORIGIN}{LINK_PATH}?t=SeCrEtToken"
MASKED_LINK = f"{LINK_ORIGIN}/***"

OpenLink = Callable[[WebAPISession, str, Path], Awaitable[Any]]


async def _download(session: WebAPISession, url: str, tmp_path: Path) -> None:
    await session.download_file(url, str(tmp_path / "out.bin"))


async def _fetch_cookies(session: WebAPISession, url: str, tmp_path: Path) -> None:
    await session.fetch_cookies(url, shown=MASKED_LINK)


both_link_flows = pytest.mark.parametrize(
    "open_link", [pytest.param(_download, id="download_file"), pytest.param(_fetch_cookies, id="fetch_cookies")],
)


def _assert_no_secret(exc: APMError) -> None:
    for text in (exc.message, str(exc), str(exc.to_dict())):
        assert "secret" not in text.lower()


@both_link_flows
async def test_link_connect_timeout_masks_the_link(open_link: OpenLink, tmp_path: Path) -> None:
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        with (
            patch.object(aiohttp.BaseConnector, "connect", side_effect=TimeoutError()),
            pytest.raises(ConnectionTimeoutError) as exc_info,
        ):
            await open_link(session, LINK, tmp_path)
        await disconnect_session(m, session)

    _assert_no_secret(exc_info.value)
    assert exc_info.value.message.endswith(f"timed out: Connection timeout to host {MASKED_LINK}")


@both_link_flows
async def test_link_redirect_connect_timeout_masks_the_redirect_target(open_link: OpenLink, tmp_path: Path) -> None:
    """The host a link redirects to gets the same masking, under its own origin."""
    session = make_session()
    real_connect = aiohttp.BaseConnector.connect

    async def connect(self: Any, req: Any, *args: Any, **kwargs: Any) -> Any:
        if req.url.path == "/next/SeCrEtNext":
            raise TimeoutError
        return await real_connect(self, req, *args, **kwargs)

    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(LINK, status=302, headers={"Location": "https://apm.corp.com/next/SeCrEtNext?t=SeCrEtToken"})
        with (
            patch.object(aiohttp.BaseConnector, "connect", connect),
            pytest.raises(ConnectionTimeoutError) as exc_info,
        ):
            await open_link(session, LINK, tmp_path)
        await disconnect_session(m, session)

    _assert_no_secret(exc_info.value)
    assert exc_info.value.message.endswith("Connection timeout to host https://apm.corp.com/***")


@both_link_flows
@pytest.mark.parametrize(
    ("make_error", "expected"),
    [
        pytest.param(aiohttp.ServerTimeoutError, ConnectionTimeoutError, id="server-timeout"),
        pytest.param(TimeoutError, ConnectionTimeoutError, id="timeout"),
        pytest.param(aiohttp.ServerDisconnectedError, APIError, id="disconnected"),
        pytest.param(lambda text: ssl.SSLError(1, text), APIError, id="ssl"),
    ],
)
@pytest.mark.parametrize(
    ("link", "url_text"),
    [
        pytest.param(LINK, LINK, id="full-url"),
        pytest.param(LINK, LINK.removeprefix(LINK_ORIGIN), id="path-and-query"),
        pytest.param(LINK, LINK_PATH, id="path"),
        pytest.param(f"{LINK_ORIGIN}/?t=SeCrEtToken", "/?t=SeCrEtToken", id="query-on-root-path"),
    ],
)
async def test_link_in_underlying_error_text_is_masked(
    open_link: OpenLink, make_error: Callable[[str], Exception], expected: type[APMError],
    link: str, url_text: str, tmp_path: Path,
) -> None:
    """Every mapped connection error masks the link in whichever form its text holds it."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        with (
            patch.object(aiohttp.ClientSession, "get", side_effect=make_error(f"failed on {url_text} (attempt 1)")),
            pytest.raises(expected) as exc_info,
        ):
            await open_link(session, link, tmp_path)
        await disconnect_session(m, session)

    _assert_no_secret(exc_info.value)
    assert f"failed on {MASKED_LINK} (attempt 1)" in exc_info.value.message


@both_link_flows
async def test_link_connection_refused_and_dropped_do_not_show_the_link(open_link: OpenLink, tmp_path: Path) -> None:
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(LINK, exception=True)
        with pytest.raises(APIError, match="Cannot connect") as dropped:
            await open_link(session, LINK, tmp_path)
        await disconnect_session(m, session)
    _assert_no_secret(dropped.value)

    async with tls_test_server() as host_port:
        session = WebAPISession(host_port, "testuser", "testpass", verify_ssl=False)
        await session.connect()
        with pytest.raises(APIError, match="Cannot connect") as refused:
            await open_link(session, f"https://127.0.0.1:{closed_port()}{LINK_PATH}?t=SeCrEtToken", tmp_path)
        await session.disconnect()
    _assert_no_secret(refused.value)


@both_link_flows
async def test_link_ssl_cert_error_does_not_show_the_link(open_link: OpenLink, tmp_path: Path) -> None:
    async with tls_test_server() as host_port:
        session = WebAPISession(host_port, "testuser", "testpass", verify_ssl=False)
        await session.connect()
        session._verify_ssl = True  # sets up the scenario; see test_request_ssl_cert_error_raises_api_error
        with pytest.raises(APIError, match="SSL certificate verification failed") as exc_info:
            await open_link(session, f"https://{host_port}{LINK_PATH}?t=SeCrEtToken", tmp_path)
        await session.disconnect()

    _assert_no_secret(exc_info.value)


async def test_download_http_error_and_empty_file_do_not_show_the_link(tmp_path: Path) -> None:
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(LINK, status=410, payload={"message": f"{LINK} expired"})
        with pytest.raises(APIError, match="HTTP 410") as status_error:
            await _download(session, LINK, tmp_path)
        m.get(LINK, body=b"")
        with pytest.raises(APIError, match="empty") as empty_error:
            await _download(session, LINK, tmp_path)
        await disconnect_session(m, session)

    _assert_no_secret(status_error.value)
    _assert_no_secret(empty_error.value)


async def test_ws_connect_timeout_masks_the_console_link_id() -> None:
    """The console WebSocket URL carries the console link's id in its query."""
    session = make_session()
    with (
        patch.object(aiohttp.BaseConnector, "connect", side_effect=TimeoutError()),
        pytest.raises(ConnectionTimeoutError) as exc_info,
    ):
        await session.ws_connect(f"{LINK_ORIGIN}/ws/vm-1", params={"sharing_id": "SeCrEtId"}, cookies={})
    await session.disconnect()

    _assert_no_secret(exc_info.value)
    assert exc_info.value.message == (
        f"Request to {LINK_ORIGIN} timed out: Connection timeout to host {MASKED_LINK}"
    )


async def test_api_request_connect_timeout_masks_the_url() -> None:
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        with (
            patch.object(aiohttp.BaseConnector, "connect", side_effect=TimeoutError()),
            pytest.raises(ConnectionTimeoutError) as exc_info,
        ):
            await session.get("/api/v1/plan/backup_plan", params={"limit": 5})
        await disconnect_session(m, session)

    assert exc_info.value.message == (
        f"Request to {BASE_URL} timed out: Connection timeout to host {BASE_URL}/***"
    )


@pytest.mark.parametrize(
    "text", ["Server disconnected", "Cannot write to closing transport", f"No route to {BASE_URL}", "read/write failed"],
)
async def test_api_request_error_text_without_a_url_path_is_unchanged(text: str) -> None:
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        with (
            patch.object(aiohttp.ClientSession, "request", side_effect=aiohttp.ServerDisconnectedError(text)),
            pytest.raises(APIError) as exc_info,
        ):
            await session.get("/api/v1/plan/backup_plan")
        await disconnect_session(m, session)

    assert exc_info.value.message == f"Cannot connect to {BASE_URL}: {text}"


# ── Every flow: masked text, SDK exceptions only, nothing chained ──────────
#
# aiohttp produces the texts here: only the outermost connect or the server's answer is staged.
# Every credential and link part contains "secret", so one check covers them all.

# Tracebacks quote source lines, so the flows below name these values instead of spelling them.
LOGIN_PATH = "/webapi/entry.cgi"
REQUEST_PATH = "/api/v1/SeCrEtPath"
REQUEST_PARAMS = {"q": "SeCrEtQuery"}
LOGIN_PATTERN = re.compile(rf"{re.escape(BASE_URL + LOGIN_PATH)}.*")
EXPIRED_PATH = "/api/v1/expired"
WS_PATH = "/ws/vm-1"
WS_PARAMS = {"sharing_id": "SeCrEtId"}
Flow = Callable[[WebAPISession, Path], Awaitable[Any]]


def _secret_session(host: str = HOST) -> WebAPISession:
    return WebAPISession(host, "SeCrEtUser", "SeCrEtPass", otp_code="SeCrEtOtp", device_id="SeCrEtDevice", verify_ssl=False)


def _assert_mapped(exc: APMError) -> None:
    """The exception, and the traceback a caller would print, show no credential and no login query."""
    assert exc.__cause__ is None
    for text in (exc.message, str(exc), str(exc.to_dict()), "".join(traceback.format_exception(exc))):
        for part in ("SeCrEt", LOGIN_PATH, "passwd=", "SYNO.API.Auth"):
            assert part not in text


async def _login_flow(session: WebAPISession, tmp_path: Path) -> None:
    await session.connect()


async def _request_flow(session: WebAPISession, tmp_path: Path) -> None:
    await session.get(REQUEST_PATH, params=REQUEST_PARAMS)


async def _relogin_flow(session: WebAPISession, tmp_path: Path) -> None:
    await session.get(EXPIRED_PATH)


async def _download_flow(session: WebAPISession, tmp_path: Path) -> None:
    await _download(session, LINK, tmp_path)


async def _cookies_flow(session: WebAPISession, tmp_path: Path) -> None:
    await _fetch_cookies(session, LINK, tmp_path)


async def _ws_flow(session: WebAPISession, tmp_path: Path) -> None:
    await session.ws_connect(LINK_ORIGIN + WS_PATH, params=WS_PARAMS, cookies={})


# Each flow with the path its request goes to (the login's, for a re-login) and its origin.
every_flow = pytest.mark.parametrize(
    ("flow", "path", "origin"),
    [
        pytest.param(_login_flow, LOGIN_PATH, BASE_URL, id="login"),
        pytest.param(_request_flow, REQUEST_PATH, BASE_URL, id="request"),
        pytest.param(_relogin_flow, LOGIN_PATH, BASE_URL, id="relogin"),
        pytest.param(_download_flow, LINK_PATH, LINK_ORIGIN, id="download_file"),
        pytest.param(_cookies_flow, LINK_PATH, LINK_ORIGIN, id="fetch_cookies"),
        pytest.param(_ws_flow, WS_PATH, LINK_ORIGIN, id="ws_connect"),
    ],
)


async def _run_flow(m: aiointercept, flow: Flow, tmp_path: Path, stage: Callable[[], Any]) -> APMError:
    """Run flow on a session that is logged in when the flow needs it; return the error it raised.

    stage() sets the failure up, after the first login.
    """
    session = _secret_session()
    if flow is not _login_flow:
        m.get(LOGIN_PATTERN, payload=LOGIN_OK)
        await session.connect()
        m.get(BASE_URL + EXPIRED_PATH, status=401)
    m.get(f"{BASE_URL}/api/v1/preference/logout", payload=LOGOUT_OK)
    with stage(), pytest.raises(APMError) as exc_info:
        await flow(session, tmp_path)
    await session.disconnect()
    return exc_info.value


@every_flow
async def test_connect_timeout_is_mapped_and_masked(flow: Flow, path: str, origin: str, tmp_path: Path) -> None:
    real_connect = aiohttp.BaseConnector.connect

    async def connect(self: Any, req: Any, *args: Any, **kwargs: Any) -> Any:
        if req.url.path == path:
            raise TimeoutError
        return await real_connect(self, req, *args, **kwargs)

    async with aiointercept(mock_external_urls=True) as m:
        exc = await _run_flow(
            m, flow, tmp_path, lambda: patch.object(aiohttp.BaseConnector, "connect", connect),
        )

    _assert_mapped(exc)
    assert isinstance(exc, ConnectionTimeoutError)
    assert exc.message.endswith(f"timed out: Connection timeout to host {origin}/***")


@every_flow
@pytest.mark.parametrize(
    ("location", "shown"),
    [
        # {self} is the request's own URL: aiohttp gives up after following it a number of times.
        pytest.param("{self}?t=SeCrEt", "{origin}/***", id="loop"),
        pytest.param("ftp://SeCrEt:SeCrEt@files.example.com/SeCrEt?t=SeCrEt", "ftp://files.example.com/***", id="non-http"),
        pytest.param("mailto:SeCrEt@example.com", "/***", id="no-host"),
        pytest.param("http://[bad/a SeCrEt", "http://[bad/*** - Server attempted redirecting", id="invalid"),
    ],
)
async def test_failing_redirect_is_mapped_and_masked(
    flow: Flow, path: str, origin: str, location: str, shown: str, tmp_path: Path,
) -> None:
    headers = {"Location": location.replace("{self}", origin + path)}
    async with aiointercept(mock_external_urls=True) as m:

        def stage() -> Any:
            m.get(re.compile(rf"{re.escape(origin + path)}.*"), status=302, headers=headers, repeat=True)
            return contextlib.nullcontext()

        exc = await _run_flow(m, flow, tmp_path, stage)

    _assert_mapped(exc)
    assert type(exc) is APIError
    assert exc.message.startswith("Cannot connect to ")
    assert shown.replace("{origin}", origin) in exc.message


@both_link_flows
async def test_non_http_link_is_mapped_and_masked(open_link: OpenLink, tmp_path: Path) -> None:
    session = make_session()
    link = LINK.replace("https", "ftp")
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        with pytest.raises(APIError, match="Cannot connect") as exc_info:
            await open_link(session, link, tmp_path)
        await disconnect_session(m, session)

    _assert_mapped(exc_info.value)
    assert exc_info.value.message.endswith(MASKED_LINK.replace("https", "ftp"))


async def test_non_http_ws_url_is_mapped_and_masked() -> None:
    session = make_session()
    with pytest.raises(APIError, match="Cannot connect") as exc_info:
        await session.ws_connect(LINK.replace("https", "ftp"), params=WS_PARAMS, cookies={})
    await session.disconnect()

    _assert_mapped(exc_info.value)


async def test_login_to_a_malformed_host_is_mapped_and_masked() -> None:
    with pytest.raises(APIError, match="Cannot connect") as exc_info:
        await _secret_session("[bad").connect()

    _assert_mapped(exc_info.value)
    assert exc_info.value.message == "Cannot connect to https://[bad: https://[bad/***"


async def test_connection_refused_at_login_and_relogin_shows_no_credential() -> None:
    session = _secret_session(f"127.0.0.1:{closed_port()}")
    with pytest.raises(APIError, match=r"Cannot connect to host 127\.0\.0\.1") as login:
        await session.connect()
    _assert_mapped(login.value)

    refused = OSError(errno.ECONNREFUSED, "Connection refused")
    async with aiointercept(mock_external_urls=True) as m:
        session = _secret_session()
        m.get(LOGIN_PATTERN, payload=LOGIN_OK)
        await session.connect()

        async def expire_and_stop_listening(url: Any, **kwargs: Any) -> CallbackResult:
            stack.enter_context(patch.object(aiohttp.TCPConnector, "_wrap_create_connection", side_effect=refused))
            return CallbackResult(status=401, headers={"Connection": "close"})

        m.get(BASE_URL + EXPIRED_PATH, callback=expire_and_stop_listening)
        with contextlib.ExitStack() as stack, pytest.raises(APIError, match="Cannot connect") as relogin:
            await session.get(EXPIRED_PATH)
        m.get(f"{BASE_URL}/api/v1/preference/logout", payload=LOGOUT_OK)
        await session.disconnect()
    _assert_mapped(relogin.value)


@pytest.mark.parametrize(("status", "expected"), [(403, PermissionDeniedError), (404, APIError)])
async def test_rejected_ws_handshake_does_not_chain_the_url(status: int, expected: type[APMError]) -> None:
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        m.get(re.compile(rf"{re.escape(LINK_ORIGIN + WS_PATH)}.*"), status=status)
        with pytest.raises(expected) as exc_info:
            await session.ws_connect(LINK_ORIGIN + WS_PATH, params=WS_PARAMS, cookies={})
        await session.disconnect()

    _assert_mapped(exc_info.value)
    assert exc_info.value.error_code == status


async def test_truncated_download_raises_an_sdk_error(tmp_path: Path) -> None:
    """A body that ends early is a connection error like any other, not a raw aiohttp one."""
    session = make_session()
    async with aiointercept(mock_external_urls=True) as m:
        await connect_session(m, session)
        m.get(LINK, body=b"data")
        with (
            patch.object(
                aiohttp.StreamReader, "iter_chunked", side_effect=aiohttp.ClientPayloadError(f"{LINK} ended early"),
            ),
            pytest.raises(APIError, match="Cannot connect to Download URL") as exc_info,
        ):
            await _download(session, LINK, tmp_path)
        await disconnect_session(m, session)

    _assert_mapped(exc_info.value)
    assert list(tmp_path.iterdir()) == []


async def test_login_debug_output_does_not_show_the_credentials(capsys: pytest.CaptureFixture[str]) -> None:
    session = WebAPISession(
        HOST, "admin", "SeCrEtPass", otp_code="SeCrEtOtp", device_id="SeCrEtDevice", verify_ssl=False, debug=True,
    )
    async with aiointercept(mock_external_urls=True) as m:
        m.get(LOGIN_PATTERN, payload=LOGIN_OK)
        m.get(f"{BASE_URL}/api/v1/preference/logout", payload=LOGOUT_OK)
        await session.connect()
        await session.disconnect()

    err = capsys.readouterr().err
    assert '"passwd": "***"' in err
    assert "SeCrEt" not in err


# ── Login responses that end early or are not a login answer ───────────────

NOT_APM = (
    f"Cannot connect to {BASE_URL}: unexpected response format. "
    "Verify the host is running Synology ActiveProtect Manager."
)


async def _stalling_body() -> AsyncIterator[bytes]:
    yield b'{"success": '
    await asyncio.sleep(5)


async def _breaking_body() -> AsyncIterator[bytes]:
    yield b'{"success": '
    raise ConnectionResetError


@pytest.mark.parametrize(("body", "expected", "text"), [
    pytest.param(_stalling_body, ConnectionTimeoutError, f"Request to {BASE_URL} timed out: ", id="timeout"),
    pytest.param(_breaking_body, APIError, f"Cannot connect to {BASE_URL}: Response payload is not completed", id="cut-off"),
])
async def test_login_body_that_does_not_arrive_is_a_connection_error(
    body: Callable[[], AsyncIterator[bytes]], expected: type[APMError], text: str,
) -> None:
    session = WebAPISession(HOST, "SeCrEtUser", "SeCrEtPass", verify_ssl=False, timeout=0.5)
    async with aiointercept(mock_external_urls=True) as m:
        m.get(LOGIN_PATTERN, body=body())
        with pytest.raises(expected) as exc_info:
            await session.connect()

    assert type(exc_info.value) is expected
    assert exc_info.value.message.startswith(text)
    _assert_mapped(exc_info.value)


@pytest.mark.parametrize("body", ["[]", '["a"]', "null", '"text"', "", "<html></html>"])
async def test_login_answer_that_is_not_an_object_names_the_wrong_host(
    body: str, capsys: pytest.CaptureFixture[str],
) -> None:
    session = make_session(debug=True)
    async with aiointercept(mock_external_urls=True) as m:
        m.get(TESTUSER_LOGIN_URL, body=body)
        with pytest.raises(APIError) as exc_info:
            await session.connect()

    assert type(exc_info.value) is APIError
    assert exc_info.value.message == NOT_APM
    assert exc_info.value.error_code is None
    assert exc_info.value.response_body is None
    # A body that is JSON is shown in the debug output; it tells what answered.
    assert ("] 200" in capsys.readouterr().err) is (body != "<html></html>")
