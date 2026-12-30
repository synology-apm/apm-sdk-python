"""Unit tests for synology_apm.sdk.exceptions — to_dict(), repr() and str() of APMError, and error codes."""
from __future__ import annotations

import itertools

from synology_apm.sdk.exceptions import (
    ERROR_CODES,
    APIError,
    APMError,
    AuthenticationError,
    InvalidOperationError,
    OTPIncorrectError,
    OTPRequiredError,
    PlanInUseError,
    RemoteStorageUnmanagedCatalogError,
    ResourceNotFoundError,
    classify_error,
)


def test_apm_error_to_dict() -> None:
    exc = APMError("something went wrong", error_code=500)
    assert exc.to_dict() == {"message": "something went wrong"}


def test_resource_error_subclass_inherits_to_dict_unchanged() -> None:
    """A _ResourceError subclass that adds no fields needs no to_dict() override."""
    for exc in (
        ResourceNotFoundError("not found", resource_type="Workload", resource_id="wl-123"),
        InvalidOperationError("bad state", resource_type="Workload", resource_id="wl-123"),
    ):
        assert exc.to_dict() == {
            "message": exc.message,
            "resource_type": "Workload",
            "resource_id": "wl-123",
        }


def test_plan_in_use_error_to_dict() -> None:
    exc = PlanInUseError(
        "plan in use",
        resource_type="ProtectionPlan",
        resource_id="plan-123e4567",
        has_workloads=True,
        has_server_template=False,
        has_backup_servers=True,
    )
    assert exc.to_dict() == {
        "message": "plan in use",
        "resource_type": "ProtectionPlan",
        "resource_id": "plan-123e4567",
        "has_workloads": True,
        "has_server_template": False,
        "has_backup_servers": True,
    }


def test_remote_storage_unmanaged_catalog_error_to_dict() -> None:
    exc = RemoteStorageUnmanagedCatalogError("unmanaged catalogs found", vault_name="MyVault", catalog_count=3)
    assert exc.to_dict() == {
        "message": "unmanaged catalogs found",
        "vault_name": "MyVault",
        "catalog_count": 3,
    }


# ── APMError.__repr__ ──────────────────────────────────────────────────────


def test_api_error_repr_without_response_body() -> None:
    exc = APIError("disk full", error_code=500)
    r = repr(exc)
    assert "APIError" in r
    assert "disk full" in r
    assert "500" in r
    assert "response_body" not in r


def test_api_error_repr_with_response_body() -> None:
    exc = APIError("bad request", error_code=400, response_body={"detail": "x"})
    r = repr(exc)
    assert "APIError" in r
    assert "bad request" in r
    assert "response_body" in r


# ── APMError.__str__ with non-serializable body ────────────────────────────


def test_api_error_str_with_non_serializable_body() -> None:
    exc = APIError("oops", error_code=500, response_body=b"\xff\xfe")
    s = str(exc)
    assert "oops" in s
    assert "Response body" in s


def test_api_error_str_with_non_string_keys() -> None:
    assert '"1": "x"' in str(APIError("oops", response_body={1: "x"}))


# ── APMError.__str__ masks credentials ─────────────────────────────────────


def test_api_error_str_masks_credentials_in_response_body() -> None:
    """str() masks the fields debug output masks; response_body and repr() keep the real values."""
    body = {"errorCode": 7003, "data": [{"secretKey": "SeCrEt1", "name": "MyVault"}], "url": "SeCrEt2"}
    exc = APIError("bad request", error_code=400, response_body=body)

    text = str(exc)
    assert "SeCrEt" not in text
    assert '"secretKey": "***"' in text
    assert '"url": "***"' in text
    assert '"name": "MyVault"' in text
    assert exc.response_body == {
        "errorCode": 7003, "data": [{"secretKey": "SeCrEt1", "name": "MyVault"}], "url": "SeCrEt2",
    }
    assert "SeCrEt1" in repr(exc)


def test_api_error_str_masks_credentials_in_non_serializable_body() -> None:
    text = str(APIError("oops", response_body={"password": "SeCrEt1", "raw": b"\xff"}))
    assert "SeCrEt1" not in text
    assert "xff" in text


# ── ERROR_CODES and classify_error() ───────────────────────────────────────


def _leaf_subclasses(cls: type[APMError]) -> set[type[APMError]]:
    """Recursively collect concrete (leaf) subclasses of cls — classes with no
    subclasses of their own. Intermediate bases like ``_ResourceError`` are excluded
    structurally (they still have subclasses), without needing to name them."""
    subclasses = cls.__subclasses__()
    if not subclasses:
        return {cls}
    leaves: set[type[APMError]] = set()
    for sub in subclasses:
        leaves |= _leaf_subclasses(sub)
    return leaves


def test_error_codes_covers_every_individually_classified_exception() -> None:
    """ERROR_CODES is the single source of truth both synology-apm-mcp and
    synology-apm-cli dispatch off of — a new APMError subclass that should get its
    own classification (as opposed to falling into the generic APIError/bare-APMError
    fallback both consumers already handle separately) must be added here, or this
    test fails as a reminder.

    The expected set is computed from the class hierarchy, so a leaf subclass missing
    from ERROR_CODES always fails here.
    APIError is the only leaf excluded (both consumers have their own generic
    fallback for it — see ERROR_CODES's docstring); bare APMError and intermediate
    bases like _ResourceError are excluded automatically because they are not leaves.
    """
    expected = _leaf_subclasses(APMError) - {APIError}
    assert set(ERROR_CODES) == expected


def test_error_codes_keys_have_no_subclass_relationships() -> None:
    """classify_error() does an exact type() lookup rather than an isinstance walk,
    which is only correct as long as no two ERROR_CODES keys are related by
    subclassing. This enforces in code the invariant that classify_error()'s
    docstring currently only asserts in prose."""
    for a, b in itertools.combinations(ERROR_CODES, 2):
        assert not issubclass(a, b), f"{a.__name__} must not subclass {b.__name__}"
        assert not issubclass(b, a), f"{b.__name__} must not subclass {a.__name__}"


def test_classify_error_returns_code_for_classified_exception() -> None:
    exc = ResourceNotFoundError("not found", resource_type="Workload", resource_id="wl-123")
    assert classify_error(exc) == "not_found"


def test_classify_error_returns_none_for_unclassified_exception() -> None:
    assert classify_error(APIError("unexpected")) is None
    assert classify_error(APMError("generic")) is None


def test_classify_error_distinguishes_otp_errors_from_authentication_error() -> None:
    """OTPRequiredError/OTPIncorrectError are siblings of AuthenticationError (not subclasses —
    see their docstrings), each classified individually rather than falling into
    AuthenticationError's classification."""
    assert classify_error(AuthenticationError("bad password")) == "authentication_error"
    assert classify_error(OTPRequiredError("two-factor code required")) == "otp_required"
    assert classify_error(OTPIncorrectError("two-factor code incorrect")) == "otp_incorrect"
    assert not issubclass(OTPRequiredError, AuthenticationError)
    assert not issubclass(OTPIncorrectError, AuthenticationError)
