"""RemoteStorageCollection — collection interface for managing remote storage devices."""
from __future__ import annotations

import builtins
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from .._codec import FallbackEnumCodec
from .._transport import WebAPISession
from ..enums import RemoteStorageStatus, RemoteStorageType
from ..exceptions import (
    APIError,
    RemoteStorageAuthenticationError,
    RemoteStorageConflictError,
    RemoteStorageEncryptionMismatchError,
    RemoteStorageInUseError,
    RemoteStorageUnmanagedCatalogError,
    ResourceNotFoundError,
)
from ..models.list_result import ListResult
from ..models.remote_storage import (
    AccessKeyStorageUpdateRequest,
    AmazonS3ChinaStorageAddRequest,
    AmazonS3StorageAddRequest,
    APVStorageAddRequest,
    AzureBlobChinaStorageAddRequest,
    AzureBlobStorageAddRequest,
    AzureBlobStorageUpdateRequest,
    C2ObjectStorageAddRequest,
    GenericS3StorageAddRequest,
    RemoteStorage,
    RemoteStorageAddResult,
    WasabiCloudStorageAddRequest,
    _AzureBlobStorageAddRequestBase,
    _S3VendorStorageAddRequest,
)
from ._fields import _seg
from ._lookup import _find_by_name, _not_found_as
from ._pagination import _single_page

_REMOTE_STORAGE_STATUS_CODEC = FallbackEnumCodec({
    "Connection":      RemoteStorageStatus.CONNECTED,
    "AuthFailed":      RemoteStorageStatus.AUTH_FAILED,
    "Disconnect":      RemoteStorageStatus.DISCONNECTED,
    "Unknown":         RemoteStorageStatus.UNKNOWN,
    "VaultNotMounted": RemoteStorageStatus.VAULT_NOT_MOUNTED,
    "DataCorrupted":   RemoteStorageStatus.DATA_CORRUPTED,
    "SomeUnmanaged":   RemoteStorageStatus.UNMANAGED_CATALOG,
}, fallback=RemoteStorageStatus.UNKNOWN)

_REMOTE_STORAGE_TYPE_CODEC = FallbackEnumCodec({
    "AEV":              RemoteStorageType.ACTIVE_PROTECT_VAULT,
    "C2_S3":            RemoteStorageType.C2_OBJECT_STORAGE,
    "AWS_S3":           RemoteStorageType.AMAZON_S3,
    "AWS_S3_CHINA":     RemoteStorageType.AMAZON_S3_CHINA,
    "WASABI_S3":        RemoteStorageType.WASABI,
    "AZURE_BLOB":       RemoteStorageType.AZURE_BLOB,
    "AZURE_BLOB_CHINA": RemoteStorageType.AZURE_BLOB_CHINA,
    "COMPATIBLE_S3":    RemoteStorageType.S3_COMPATIBLE,
}, fallback=RemoteStorageType.UNKNOWN)

_ENDPOINT_REQUIRED_TYPES = {
    RemoteStorageType.ACTIVE_PROTECT_VAULT,
    RemoteStorageType.S3_COMPATIBLE,
}  # Only these two types use a caller-supplied endpoint; all others connect to fixed service endpoints.

# Every add request; the private bases stand for the vendor S3 and the Azure request classes.
_StorageAddRequest = (
    GenericS3StorageAddRequest | APVStorageAddRequest | _S3VendorStorageAddRequest | _AzureBlobStorageAddRequestBase
)


async def _fetch_apv_cert(
    session: WebAPISession, endpoint: str, access_key: str, secret_key: str
) -> str:
    """Retrieve the self-signed TLS certificate from an APV server."""
    raw = await session.post("/api/v1/external_storage/cert", json={
        "storageType": "AEV",
        "accessKey":   access_key,
        "secretKey":   secret_key,
        "endpoint":    endpoint,
    })
    return (raw.get("certificate") or {}).get("cert") or ""


async def _fetch_apv_info(
    session: WebAPISession, endpoint: str, access_key: str, secret_key: str, cert: str
) -> dict[str, str]:
    """Retrieve vault metadata from an APV server.

    Returns dict with keys: vaultName, serverName, modelName, serverVersion.
    """
    raw: dict[str, str] = await session.post("/api/v1/external_storage/aev/info", json={
        "accessKey":   access_key,
        "secretKey":   secret_key,
        "endpoint":    endpoint,
        "certificate": cert,
    })
    return raw


async def _fetch_s3_cert_and_region(
    session: WebAPISession, endpoint: str, access_key: str, secret_key: str
) -> tuple[str, str]:
    """Detect region and optional self-signed certificate from an S3-compatible endpoint.

    Returns (cert_pem, region). cert_pem is empty for CA-signed endpoints.
    """
    raw = await session.post("/api/v1/external_storage/compatable_s3/region_cert", json={
        "endpoint":  endpoint,
        "accessKey": access_key,
        "secretKey": secret_key,
    })
    cert = (raw.get("certificate") or {}).get("cert") or ""
    region = raw.get("region") or ""
    return cert, region


def _build_azure_info(
    account_name: str, container_name: str, tenant_id: str, client_id: str, secret: str
) -> dict[str, str]:
    """Build the ``azureInfo`` sub-object shared by the add and update request bodies."""
    return {
        "accountName":   account_name,
        "containerName": container_name,
        "tenantId":      tenant_id,
        "clientId":      client_id,
        "secret":        secret,
    }


def _raise_if_auth_failed(exc: APIError, resource_id: str) -> None:
    """Re-raise ``exc`` as RemoteStorageAuthenticationError if it is a credential rejection
    (error_code 3000); otherwise return normally so the caller's own ``raise`` re-raises ``exc``
    unchanged. Shared by add() and update() — resource_id is computed by each caller since its
    fallback differs (add() may not yet know the vault name; update() always has storage_id).
    """
    if exc.error_code == 3000:
        raise RemoteStorageAuthenticationError(
            exc.message,
            resource_type="RemoteStorage",
            resource_id=resource_id,
            error_code=exc.error_code,
            response_body=exc.response_body,
        ) from exc


async def _fetch_s3_support_virtual_host(
    session: WebAPISession, endpoint: str, access_key: str, secret_key: str, bucket_name: str,
    region: str, cert: str,
) -> bool:
    """Check whether the S3-compatible endpoint supports virtual-hosted-style bucket addressing."""
    raw = await session.post("/api/v1/external_storage/bucket/support_virtual_host", json={
        "endpoint":          endpoint,
        "accessKey":         access_key,
        "secretKey":         secret_key,
        "bucketName":        bucket_name,
        "customizedRegion":  region,
        "certificate":       cert,
    })
    return bool(raw.get("supportVirtualHost", True))


# ── Add request bodies ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _AddTarget:
    """What one add request registers, in the terms of the request body.

    Attributes:
        display_name: Display name of the new storage.
        vault_name: Bucket, vault or container name.
        access_key: Access key; "" for a storage that authenticates otherwise.
        secret_key: Secret key; "" likewise.
        connection: Body fields only this kind of storage has.
    """
    display_name: str
    vault_name:   str
    access_key:   str
    secret_key:   str
    connection:   dict[str, Any]


async def _s3_compatible_target(session: WebAPISession, request: GenericS3StorageAddRequest) -> _AddTarget:
    # Fetch region/cert first, then pass region to the virtual-host check — the two calls are
    # NOT independent (support_virtual_host requires the real region to authenticate correctly).
    cert, region = await _fetch_s3_cert_and_region(
        session, request.endpoint, request.access_key, request.secret_key
    )
    supports_vhost = await _fetch_s3_support_virtual_host(
        session, request.endpoint, request.access_key, request.secret_key, request.vault_name, region, cert,
    )
    connection: dict[str, Any] = {
        "endpoint":           request.endpoint,
        "customizedRegion":   region,
        "supportVirtualHost": supports_vhost,
    }
    if request.trust_self_signed and cert:
        connection["certificate"] = cert
    return _AddTarget(request.vault_name, request.vault_name, request.access_key, request.secret_key, connection)


async def _apv_target(session: WebAPISession, request: APVStorageAddRequest) -> _AddTarget:
    cert = ""
    if request.trust_self_signed:
        cert = await _fetch_apv_cert(session, request.endpoint, request.access_key, request.secret_key)
    info = await _fetch_apv_info(session, request.endpoint, request.access_key, request.secret_key, cert)
    server_name = info.get("serverName") or ""
    vault_name = info.get("vaultName") or ""
    if not server_name or not vault_name:
        raise APIError(
            f"APV server at {request.endpoint!r} did not return the expected server name and vault name",
            error_code=0,
            response_body=info,
        )
    connection = {"endpoint": request.endpoint}
    if cert:
        connection["certificate"] = cert
    return _AddTarget(server_name, vault_name, request.access_key, request.secret_key, connection)


async def _s3_vendor_target(session: WebAPISession, request: _S3VendorStorageAddRequest) -> _AddTarget:
    # Vendor-managed endpoint: APM derives endpoint/region server-side; no pre-flights.
    return _AddTarget(
        request.vault_name, request.vault_name, request.access_key, request.secret_key, {"endpoint": ""}
    )


async def _azure_target(session: WebAPISession, request: _AzureBlobStorageAddRequestBase) -> _AddTarget:
    # No endpoint input, no pre-flights: APM derives the endpoint/region from the storage account.
    azure_info = _build_azure_info(
        request.account_name, request.vault_name, request.tenant_id, request.client_id, request.secret,
    )
    return _AddTarget(request.vault_name, request.vault_name, "", "", {"azureInfo": azure_info})


# Storage type each request class registers, and how its body is filled in.
_ADD_TARGETS: Mapping[type, tuple[RemoteStorageType, Callable[[WebAPISession, Any], Awaitable[_AddTarget]]]] = {
    GenericS3StorageAddRequest:      (RemoteStorageType.S3_COMPATIBLE, _s3_compatible_target),
    APVStorageAddRequest:            (RemoteStorageType.ACTIVE_PROTECT_VAULT, _apv_target),
    AmazonS3StorageAddRequest:       (RemoteStorageType.AMAZON_S3, _s3_vendor_target),
    AmazonS3ChinaStorageAddRequest:  (RemoteStorageType.AMAZON_S3_CHINA, _s3_vendor_target),
    C2ObjectStorageAddRequest:       (RemoteStorageType.C2_OBJECT_STORAGE, _s3_vendor_target),
    WasabiCloudStorageAddRequest:    (RemoteStorageType.WASABI, _s3_vendor_target),
    AzureBlobStorageAddRequest:      (RemoteStorageType.AZURE_BLOB, _azure_target),
    AzureBlobChinaStorageAddRequest: (RemoteStorageType.AZURE_BLOB_CHINA, _azure_target),
}


async def _build_add_body(session: WebAPISession, request: _StorageAddRequest) -> dict[str, Any]:
    """Build the create-request body, asking the storage for what the caller does not supply."""
    # Looked up along the MRO, so that a caller's subclass of a request class is accepted.
    request_class = next((cls for cls in type(request).__mro__ if cls in _ADD_TARGETS), None)
    if request_class is None:
        raise TypeError(f"Not a remote storage add request: {type(request).__name__}")
    storage_type, build_target = _ADD_TARGETS[request_class]
    target = await build_target(session, request)
    return {
        "storageType":           _REMOTE_STORAGE_TYPE_CODEC.encode(storage_type),
        "displayName":           target.display_name,
        "storageEncryptionType": "Encryption" if request.encryption_enabled else "NoEncryption",
        "storageEncryptionKey":  request.relink_encryption_key,
        "accessKey":             target.access_key,
        "secretKey":             target.secret_key,
        "vaultName":             target.vault_name,
        **target.connection,
    }


def _build_catalog_query(body: dict[str, Any]) -> dict[str, Any]:
    """Build the query for pre-existing backup catalogs from the create-request body.

    Endpoint-free types have body["endpoint"]="" so they naturally send endpoint:"" here. S3
    Compatible and APV use the full endpoint and also require customizedRegion/supportVirtualHost
    when present. Azure has an entirely different shape (azureInfo, no accessKey/secretKey).
    """
    if "azureInfo" in body:
        return {
            "storageType":        body["storageType"],
            "vaultName":          body["vaultName"],
            "supportVirtualHost": True,
            "azureInfo":          body["azureInfo"],
        }
    return {
        "storageType": body["storageType"],
        "accessKey":   body["accessKey"],
        "secretKey":   body["secretKey"],
        "vaultName":   body["vaultName"],
        "endpoint":    body.get("endpoint") or "",
        "certificate": body.get("certificate") or "",
        **{key: body[key] for key in ("customizedRegion", "supportVirtualHost") if key in body},
    }


class RemoteStorageCollection:
    """Collection interface for managing remote storage devices in APM.

    Accessed via APMClient.remote_storages; should not be instantiated directly.
    """

    def __init__(self, session: WebAPISession) -> None:
        self._session = session

    async def list(self) -> ListResult[RemoteStorage]:
        """List all remote storage devices.

        Returns all results at once; pagination is not available for this resource.

        Returns:
            ListResult of (list of RemoteStorage, total count)
        """
        raw = await self._session.get("/api/v1/external_storage/detail")
        items = [_parse_remote_storage(s) for s in raw.get("storages") or []]
        return ListResult(items, len(items))

    async def get(self, storage_id: str) -> RemoteStorage:
        """Fetch a remote storage device by ID.

        Args:
            storage_id: Remote storage UUID.

        Raises:
            ResourceNotFoundError: The specified remote storage does not exist.
        """
        with _not_found_as("RemoteStorage", storage_id):
            raw = await self._session.get(f"/api/v1/external_storage/{_seg(storage_id)}")
            if not raw.get("id"):
                raise ResourceNotFoundError("empty response", resource_type="unknown", resource_id="")
        return _parse_remote_storage(raw)

    async def get_by_name(self, name: str) -> RemoteStorage:
        """Fetch a remote storage device by display name or endpoint.

        Returns the first storage that has the name as either of them.

        Args:
            name: Display name or endpoint (exact match, case-insensitive).

        Raises:
            ResourceNotFoundError: No remote storage with an exact match was found.
        """
        return await _find_by_name(_single_page(self.list), name, lambda s: (s.name, s.endpoint), "RemoteStorage")

    async def add(
        self,
        request: (
            GenericS3StorageAddRequest
            | APVStorageAddRequest
            | AmazonS3StorageAddRequest
            | AmazonS3ChinaStorageAddRequest
            | C2ObjectStorageAddRequest
            | WasabiCloudStorageAddRequest
            | AzureBlobStorageAddRequest
            | AzureBlobChinaStorageAddRequest
        ),
    ) -> RemoteStorageAddResult:
        """Register a new remote storage device.

        For S3 Compatible storages, no region or virtual-host configuration is required.
        For ActiveProtect Vault storages, only credentials and endpoint are required — no
        vault name or display name input is needed.
        For Amazon S3, Amazon S3 China, C2 Object Storage, and Wasabi storages, only
        credentials and bucket name are required — no endpoint input is needed.
        For Azure Blob Storage and Azure Blob Storage China, register using the target Microsoft
        Entra application's tenant ID, application (client) ID, and client secret, along with the
        storage account and container name.

        Set trust_self_signed=True on GenericS3StorageAddRequest or APVStorageAddRequest when the
        endpoint uses a self-signed certificate. Endpoint-free request types do not expose
        this field — their endpoints use CA-signed certificates.

        For re-adding a previously encrypted vault, pass the saved encryption key in
        relink_encryption_key; leave it "" for a fresh vault — the returned result will
        include the newly issued key.

        If the vault contains pre-existing backup catalogs from a previous APM setup, provide
        unmanaged_retirement_plan to relink them. If catalogs are detected and
        unmanaged_retirement_plan is not set, RemoteStorageUnmanagedCatalogError is raised
        before any storage is created.

        Returns:
            RemoteStorageAddResult with the registered storage, the encryption key (if
            encryption_enabled is True; store it securely — it cannot be retrieved later),
            and relink_warning (non-None when catalog relinking was attempted but failed;
            the storage is registered but the catalogs remain unlinked).

        Raises:
            RemoteStorageUnmanagedCatalogError: Pre-existing catalogs found; unmanaged_retirement_plan required.
            RemoteStorageConflictError: The vault is already registered.
            RemoteStorageEncryptionMismatchError: The vault was registered with encryption;
                relink_encryption_key required.
            RemoteStorageAuthenticationError: The provider rejected the given credentials.
            APIError: Other errors (e.g. certificate issue, key format error).
        """
        # Code after a successful create (extracting the id, the best-effort catalog relink, the
        # final get()) intentionally sits outside _create_storage() — those failures are
        # unrelated to credential verification and must not be misreported as such.
        raw, connections = await self._create_storage(request)

        storage_id = raw.get("id") or ""
        raw_key = raw.get("encryptionKey") or ""
        encryption_key: str | None = raw_key if raw_key else None

        relink_warning: str | None = None
        if connections and request.unmanaged_retirement_plan is not None:
            relink_items = [
                {
                    "connectionId":    c["id"],
                    "namespace":       c["backupServerNamespace"],
                    "archivePlanUuid": request.unmanaged_retirement_plan.plan_id,
                }
                for c in connections
            ]
            try:
                await self._session.post("/api/v1/storage_connection/batch_relink", json={
                    "storageUuid": storage_id,
                    "items":       relink_items,
                })
            except Exception as exc:  # noqa: BLE001 -- the storage exists: its key must still be returned
                relink_warning = str(exc)

        storage = await self.get(storage_id)
        return RemoteStorageAddResult(storage=storage, encryption_key=encryption_key,
                                      relink_warning=relink_warning)

    async def update(
        self,
        storage: RemoteStorage,
        request: AccessKeyStorageUpdateRequest | AzureBlobStorageUpdateRequest,
    ) -> RemoteStorage:
        """Update the access credentials for a remote storage device.

        Only credentials and endpoint can be changed. Display name, storage type,
        and encryption settings are immutable once set at registration.

        trust_self_signed applies to S3_COMPATIBLE and ACTIVE_PROTECT_VAULT storages — set True
        to auto-fetch and pin the endpoint's self-signed TLS certificate. Leave False for all other
        storage types; their endpoints are CA-signed.

        For AZURE_BLOB and AZURE_BLOB_CHINA storages, pass an AzureBlobStorageUpdateRequest with
        the Microsoft Entra application's tenant ID, application (client) ID, and secret; the
        storage account and container are immutable and carried over automatically.

        Args:
            storage: RemoteStorage to update (obtained via get() or get_by_name()).
            request: AccessKeyStorageUpdateRequest (or, for Azure storages,
                     AzureBlobStorageUpdateRequest) with the new credentials/endpoint.

        Returns:
            Updated RemoteStorage reflecting the current connection state.

        Raises:
            ValueError: request's type does not match storage.storage_type (e.g. an
                AzureBlobStorageUpdateRequest for a non-Azure storage, or vice versa), or the
                endpoint is missing for an S3 Compatible or ActiveProtect Vault storage.
            ResourceNotFoundError: The storage no longer exists.
            RemoteStorageAuthenticationError: The provider rejected the given credentials.
            APIError: Other credential or certificate validation failures.
        """
        try:
            body = await self._build_update_body(storage, request)
            await self._session.post("/api/v1/external_storage/update", json=body)
        except APIError as exc:
            _raise_if_auth_failed(exc, storage.storage_id)
            raise
        return await self.get(storage.storage_id)

    async def delete(self, storage: RemoteStorage) -> None:
        """Delete a remote storage device.

        Args:
            storage: RemoteStorage to delete (obtained via get() or get_by_name()).

        Raises:
            ResourceNotFoundError:   The storage does not exist.
            RemoteStorageInUseError: The storage is referenced by active plans.
        """
        try:
            await self._session.delete(
                f"/api/v1/external_storage/{_seg(storage.storage_id)}", json={}
            )
        except APIError as exc:
            if exc.error_code == 3014:
                raise RemoteStorageInUseError(
                    f"RemoteStorage '{storage.name}' is referenced by active plans.",
                    resource_type="RemoteStorage",
                    resource_id=storage.storage_id,
                    error_code=exc.error_code,
                    response_body=exc.response_body,
                ) from exc
            raise

    async def _create_storage(
        self, request: _StorageAddRequest
    ) -> tuple[dict[str, Any], builtins.list[dict[str, Any]]]:
        """Build the add-request body, run the unmanaged-catalog pre-flight check, and create
        the storage. Returns (raw create response, unmanaged catalog connections found during
        the pre-flight — empty when none).

        Credential verification (error_code 3000, raised by the provider) can happen at any of
        several points depending on storage type: inside _build_add_body()'s own pre-flight
        fetches (GenericS3StorageAddRequest, APVStorageAddRequest only), at the catalog
        pre-flight check, or at the final create call — so everything from body-build
        through the create call is wrapped in one handler for it. body starts as None
        since _build_add_body() itself may be where credentials first get checked, before a
        vault name is even known.

        Raises:
            RemoteStorageUnmanagedCatalogError, RemoteStorageConflictError,
            RemoteStorageEncryptionMismatchError, RemoteStorageAuthenticationError, APIError.
        """
        body: dict[str, Any] | None = None
        try:
            body = await _build_add_body(self._session, request)
            catalog_raw = await self._session.post(
                "/api/v1/storage_connection/remote", json=_build_catalog_query(body)
            )
            connections = catalog_raw.get("connections") or []
            if connections and request.unmanaged_retirement_plan is None:
                raise RemoteStorageUnmanagedCatalogError(
                    f"Found {len(connections)} unmanaged catalog(s) in vault '{body['vaultName']}'; "
                    f"provide unmanaged_retirement_plan to relink them.",
                    vault_name=body["vaultName"],
                    catalog_count=len(connections),
                )
            raw = await self._post_new_storage(body)
        except APIError as exc:
            resource_id = body["vaultName"] if body is not None else (
                getattr(request, "vault_name", "") or getattr(request, "endpoint", "")
            )
            _raise_if_auth_failed(exc, resource_id)
            raise
        return raw, connections

    async def _post_new_storage(self, body: dict[str, Any]) -> dict[str, Any]:
        """Send the create request, mapping an already registered vault and a missing encryption key."""
        try:
            raw: dict[str, Any] = await self._session.post("/api/v1/external_storage", json=body)
        except APIError as exc:
            if exc.error_code == 3004:
                raise RemoteStorageConflictError(
                    f"RemoteStorage vault '{body['vaultName']}' is already registered.",
                    resource_type="RemoteStorage",
                    resource_id=body["vaultName"],
                    error_code=exc.error_code,
                    response_body=exc.response_body,
                ) from exc
            if exc.error_code == 3006:
                raise RemoteStorageEncryptionMismatchError(
                    f"Vault '{body['vaultName']}' was registered with encryption; "
                    "provide relink_encryption_key from the original registration.",
                    resource_type="RemoteStorage",
                    resource_id=body["vaultName"],
                    error_code=exc.error_code,
                    response_body=exc.response_body,
                ) from exc
            raise
        return raw

    async def _build_update_body(
        self, storage: RemoteStorage, request: AccessKeyStorageUpdateRequest | AzureBlobStorageUpdateRequest
    ) -> dict[str, Any]:
        # UPDATE is a pure credential re-auth endpoint — minimal body.
        # displayName, storageType, vaultName, encryption fields are silently ignored.
        # Endpoint-free types (Amazon S3, Amazon S3 China, C2, Wasabi): endpoint NOT sent
        # (the body is only {id, accessKey, secretKey}).
        is_azure_storage = storage.storage_type in (RemoteStorageType.AZURE_BLOB, RemoteStorageType.AZURE_BLOB_CHINA)
        is_azure_request = isinstance(request, AzureBlobStorageUpdateRequest)
        if is_azure_request != is_azure_storage:
            wrong = "AzureBlobStorageUpdateRequest" if is_azure_request else "AccessKeyStorageUpdateRequest"
            right = "AccessKeyStorageUpdateRequest" if is_azure_request else "AzureBlobStorageUpdateRequest"
            raise ValueError(
                f"Cannot update {storage.storage_type.value} storage {storage.name!r} with a "
                f"{wrong}; use {right} instead."
            )
        if isinstance(request, AzureBlobStorageUpdateRequest):
            # Azure re-auth resends the immutable accountName/containerName alongside the new
            # tenantId/clientId/secret — pulled from the existing storage, not the caller.
            return {
                "id": storage.storage_id,
                "azureInfo": _build_azure_info(
                    storage.account_name, storage.vault_name, request.tenant_id,
                    request.client_id, request.secret,
                ),
            }
        is_endpoint_free = storage.storage_type not in _ENDPOINT_REQUIRED_TYPES
        is_apv = storage.storage_type == RemoteStorageType.ACTIVE_PROTECT_VAULT
        if not is_endpoint_free and not request.endpoint:
            raise ValueError(
                f"Updating {storage.storage_type.value} storage {storage.name!r} requires endpoint "
                "— it is not optional for this storage type."
            )
        body: dict[str, Any] = {
            "id":        storage.storage_id,
            "accessKey": request.access_key,
            "secretKey": request.secret_key,
        }
        if not is_endpoint_free:
            body["endpoint"] = request.endpoint
        if request.trust_self_signed and not is_endpoint_free:
            if is_apv:
                cert = await _fetch_apv_cert(
                    self._session, request.endpoint, request.access_key, request.secret_key
                )
            else:
                cert, _ = await _fetch_s3_cert_and_region(
                    self._session, request.endpoint, request.access_key, request.secret_key
                )
            if cert:
                body["certificate"] = cert
        return body


def _parse_remote_storage(raw: dict[str, Any]) -> RemoteStorage:
    """Convert a storage object from an API response to the SDK RemoteStorage model."""
    used_raw = raw.get("usedSpace")
    remaining_raw = raw.get("remainingSpace")
    used_bytes = int(used_raw) if used_raw is not None and used_raw != "" else None
    remaining_bytes = int(remaining_raw) if remaining_raw is not None and remaining_raw != "" else None
    return RemoteStorage(
        storage_id=raw.get("id") or "",
        name=raw.get("displayName") or "",
        storage_type=_REMOTE_STORAGE_TYPE_CODEC.decode(raw.get("storageType")),
        device_model=raw.get("modelName") or "",
        endpoint=raw.get("endpoint") or "",
        status=_REMOTE_STORAGE_STATUS_CODEC.decode(raw.get("connectionStatus")),
        used_bytes=used_bytes,
        remaining_bytes=remaining_bytes,
        encryption_enabled=bool(raw.get("isEncryption") or False),
        vault_name=raw.get("vaultName") or "",
        account_name=raw.get("azureAccountName") or "",
        client_id=raw.get("azureEntraAppId") or "",
    )
