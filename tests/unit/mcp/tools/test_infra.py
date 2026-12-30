"""Tests for tools/infra.py."""
from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

from synology_apm.sdk import (
    AccessKeyStorageUpdateRequest,
    AzureBlobStorageAddRequest,
    AzureBlobStorageUpdateRequest,
    GenericS3StorageAddRequest,
    RemoteStorage,
    RemoteStorageAddResult,
    RemoteStorageType,
)
from tests.unit.factories import (
    make_backup_server,
    make_hypervisor,
    make_remote_storage,
    make_retirement_plan,
)
from tests.unit.mcp.conftest import (
    assert_destructive_preview_then_execute,
    audit_entries,
    call_tool,
    client_error,
    make_tiering_plan,
    tool_error,
)

_KEYS = {"access_key": "key", "secret_key": "secret"}
_AZURE = {"tenant_id": "tenant-1", "client_secret": "secret-1"}
_S3 = {"storage_type": "s3_compatible", **_KEYS, "vault_name": "vault", "endpoint": "ep:8080"}


class TestGetSiteInfo:
    @pytest.mark.asyncio
    async def test_calls_sdk_and_returns_json(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        from synology_apm.sdk import SiteInfo, SiteStorageStats, WorkloadUsageSummary

        mock_apm.get_site_info.return_value = SiteInfo(
            site_uuid="uuid-001",
            external_address="apm.corp.com",
            port="443",
            primary_management_server=None,
            secondary_management_server=None,
            site_storage=SiteStorageStats(logical_backup_data_bytes=0, physical_backup_data_bytes=0),
            workload_usage=WorkloadUsageSummary(by_type=()),
        )

        result = await call_tool(admin_server, "get_site_info", mock_ctx)

        assert result["site_uuid"] == "uuid-001"
        assert result["external_address"] == "apm.corp.com"


_LIST_CASES = [
    # (tool_name, collection_attr, resource_factory, check_field, check_value)
    ("list_backup_servers", "backup_servers", make_backup_server, "name", "apm-server-01"),
    ("list_remote_storages", "remote_storages", make_remote_storage, "name", "DSM-Storage"),
    ("list_hypervisors", "hypervisors", make_hypervisor, "hostname", "esxi1.example.com"),
]

_GET_CASES = [
    # (tool_name, collection_attr, resource_factory, id_kwarg, id_value, check_field, check_value)
    ("get_backup_server", "backup_servers", make_backup_server, "server_id", "srv-001", "name", "apm-server-01"),
    ("get_remote_storage", "remote_storages", make_remote_storage, "storage_id", "stor-001", "name", "DSM-Storage"),
    ("get_hypervisor", "hypervisors", make_hypervisor, "hypervisor_id", "hyp-001", "hypervisor_id", "hyp-001"),
]


class TestListInfraResources:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("tool_name", "collection_attr", "resource_factory", "check_field", "check_value"),
        _LIST_CASES, ids=[c[0] for c in _LIST_CASES],
    )
    async def test_returns_items_and_total(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, tool_name: str,
        collection_attr: str, resource_factory: Callable[[], Any], check_field: str, check_value: str,
    ) -> None:
        resource = resource_factory()
        getattr(mock_apm, collection_attr).list.return_value = ([resource], 1)

        result = await call_tool(admin_server, tool_name, mock_ctx)

        assert result["total"] == 1
        assert len(result["items"]) == 1
        assert result["items"][0][check_field] == check_value


class TestListBackupServersFilters:
    @pytest.mark.asyncio
    async def test_forwards_name_status_and_type_filters(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        from synology_apm.sdk import BackupServerType, ServerStatus

        mock_apm.backup_servers.list.return_value = ([], 0)

        await call_tool(
            admin_server, "list_backup_servers", mock_ctx,
            keyword="apm-server", status=["healthy", "warning"], server_type=["dp"],
        )

        _, kwargs = mock_apm.backup_servers.list.call_args
        assert kwargs["keyword"] == "apm-server"
        assert kwargs["status_filter"] == [ServerStatus.HEALTHY, ServerStatus.WARNING]
        assert kwargs["type_filter"] == [BackupServerType.DP]

    @pytest.mark.asyncio
    async def test_filters_default_to_none(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        mock_apm.backup_servers.list.return_value = ([], 0)

        await call_tool(admin_server, "list_backup_servers", mock_ctx)

        _, kwargs = mock_apm.backup_servers.list.call_args
        assert kwargs["keyword"] is None
        assert kwargs["status_filter"] is None
        assert kwargs["type_filter"] is None


class TestGetInfraResource:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("tool_name", "collection_attr", "resource_factory", "id_kwarg", "id_value", "check_field", "check_value"),
        _GET_CASES, ids=[c[0] for c in _GET_CASES],
    )
    async def test_resolves_by_id_and_returns_dict(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, tool_name: str,
        collection_attr: str, resource_factory: Callable[[], Any], id_kwarg: str, id_value: str,
        check_field: str, check_value: str,
    ) -> None:
        resource = resource_factory()
        getattr(mock_apm, collection_attr).get.return_value = resource

        result = await call_tool(admin_server, tool_name, mock_ctx, **{id_kwarg: id_value})

        assert result[check_field] == check_value
        getattr(mock_apm, collection_attr).get.assert_called_once_with(id_value)


class TestChangeTieringPlan:
    @pytest.mark.asyncio
    async def test_removes_tiering_plan_when_no_plan_provided(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        server = make_backup_server()
        mock_apm.backup_servers.get.return_value = server
        mock_apm.backup_servers.change_tiering_plan.return_value = None

        result = await call_tool(admin_server, "change_backup_server_tiering_plan", mock_ctx, server_id="srv-001", tiering_plan_id=None)

        assert result["ok"] is True
        assert result["tiering_plan_id"] is None
        mock_apm.backup_servers.change_tiering_plan.assert_called_once_with(server, None)

    @pytest.mark.asyncio
    async def test_sets_tiering_plan_when_provided(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        server = make_backup_server()
        plan = make_tiering_plan()
        mock_apm.backup_servers.get.return_value = server
        mock_apm.tiering_plans.get.return_value = plan

        result = await call_tool(
            admin_server, "change_backup_server_tiering_plan", mock_ctx,
            server_id="srv-001", tiering_plan_id="tier-001",
        )

        assert result["ok"] is True
        assert result["tiering_plan_id"] == "tier-001"
        mock_apm.backup_servers.change_tiering_plan.assert_called_once_with(server, plan)

    @pytest.mark.asyncio
    async def test_plan_not_found_returns_structured_error(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        from synology_apm.sdk import ResourceNotFoundError

        server = make_backup_server()
        mock_apm.backup_servers.get.return_value = server
        mock_apm.tiering_plans.get.side_effect = ResourceNotFoundError(
            "not found", resource_type="TieringPlan", resource_id="tier-missing",
        )

        with pytest.raises(ToolError) as exc_info:
            await call_tool(
                admin_server, "change_backup_server_tiering_plan", mock_ctx,
                server_id="srv-001", tiering_plan_id="tier-missing",
            )
        result = json.loads(str(exc_info.value))

        assert result["error"] == "not_found"
        mock_apm.backup_servers.change_tiering_plan.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("plan", [{}, {"tiering_plan_id": ""}], ids=["left-out", "empty"])
    async def test_only_null_removes_the_plan(
        self, mock_apm: MagicMock, client_server: Callable[[str], FastMCP], plan: dict[str, Any]
    ) -> None:
        error = await client_error(
            client_server("admin"), "change_backup_server_tiering_plan", {"server_id": "srv-001", **plan},
        )

        assert (error["error"], error["argument"]) == ("invalid_argument", "tiering_plan_id")
        assert mock_apm.mock_calls == []


class TestAddRemoteStorage:
    @pytest.mark.asyncio
    async def test_calls_sdk_and_returns_dict(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        mock_apm.remote_storages.add.return_value = RemoteStorageAddResult(
            storage=make_remote_storage(storage_id="stor-new"), encryption_key=None,
        )

        result = await call_tool(admin_server, "add_remote_storage", mock_ctx, storage=_S3)

        assert result["storage"]["storage_id"] == "stor-new"
        assert result["encryption_key"] is None
        mock_apm.remote_storages.add.assert_called_once_with(
            GenericS3StorageAddRequest(access_key="key", secret_key="secret", vault_name="vault", endpoint="ep:8080"),
        )
        mock_apm.retirement_plans.get.assert_not_called()

    @pytest.mark.asyncio
    async def test_resolves_retirement_plan_and_forwards_to_request(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        plan = make_retirement_plan()
        mock_apm.retirement_plans.get.return_value = plan
        mock_apm.remote_storages.add.return_value = RemoteStorageAddResult(
            storage=make_remote_storage(storage_id="stor-new"), encryption_key=None,
        )

        await call_tool(
            admin_server, "add_remote_storage", mock_ctx, storage={**_S3, "unmanaged_retirement_plan_id": "ret-001"},
        )

        mock_apm.retirement_plans.get.assert_called_once_with("ret-001")
        (request,), _ = mock_apm.remote_storages.add.call_args
        assert request.unmanaged_retirement_plan is plan

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("storage_type", "field", "value", "used"), [
        ("active_protect_vault", "vault_name", "MyVault", "access_key endpoint secret_key trust_self_signed"),
        ("amazon_s3", "endpoint", "https://s3.example.com:443", "access_key secret_key vault_name"),
        ("amazon_s3_china", "trust_self_signed", True, "access_key secret_key vault_name"),
        ("c2_object_storage", "endpoint", "https://s3.example.com:443", "access_key secret_key vault_name"),
        ("wasabi", "client_secret", "azure-secret-01", "access_key secret_key vault_name"),
        (
            "s3_compatible", "account_name", "azurestorage01",
            "access_key endpoint secret_key trust_self_signed vault_name",
        ),
        ("azure_blob", "access_key", "key", "account_name client_id client_secret tenant_id vault_name"),
        (
            "azure_blob_china", "endpoint", "https://s3.example.com:443",
            "account_name client_id client_secret tenant_id vault_name",
        ),
    ])
    async def test_field_the_type_does_not_use_is_rejected_before_any_request(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        storage_type: str, field: str, value: str | bool, used: str,
    ) -> None:
        error = await tool_error(
            admin_server, "add_remote_storage", mock_ctx,
            storage={"storage_type": storage_type, "unmanaged_retirement_plan_id": "ret-001", field: value},
        )

        paths = ", ".join(f"storage.{name}" for name in used.split())
        assert error == {
            "error": "invalid_argument", "argument": f"storage.{field}",
            "message": f"storage.{field}: no effect on {storage_type} storage, which takes {paths}.",
        }
        assert mock_apm.mock_calls == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("storage", "argument"), [
        ({"storage_type": "unknown", **_KEYS}, "storage.storage_type"),
        ({"storage_type": "amazon_s3", "vault_name": "vault"}, "storage.access_key"),
        ({"storage_type": "amazon_s3", **_KEYS}, "storage.vault_name"),
    ], ids=["unknown-type", "no-credentials", "no-bucket"])
    async def test_storage_that_cannot_be_added_is_rejected_before_any_request(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, storage: dict[str, str], argument: str
    ) -> None:
        error = await tool_error(
            admin_server, "add_remote_storage", mock_ctx,
            storage={**storage, "unmanaged_retirement_plan_id": "ret-001"},
        )

        assert (error["error"], error["argument"]) == ("invalid_argument", argument)
        assert mock_apm.mock_calls == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("identifying", "secrets"), [
        (
            {"storage_type": "s3_compatible", "vault_name": "MyVault", "endpoint": "https://s3.example.com:443"},
            {"access_key": "hidden-1", "secret_key": "hidden-2", "relink_encryption_key": "hidden-3"},
        ),
        (
            {
                "storage_type": "azure_blob", "vault_name": "my-container", "account_name": "azurestorage01",
                "tenant_id": "tenant-1", "client_id": "client-1",
            },
            {"client_secret": "hidden-1", "relink_encryption_key": "hidden-2"},
        ),
    ])
    async def test_audit_log_identifies_the_storage_without_its_secrets(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path,
        identifying: dict[str, str], secrets: dict[str, str],
    ) -> None:
        mock_apm.remote_storages.add.return_value = RemoteStorageAddResult(
            storage=make_remote_storage(storage_id="stor-new"), encryption_key="hidden-key",
        )

        await call_tool(
            admin_server, "add_remote_storage", mock_ctx,
            storage={"encryption_enabled": True, **identifying, **secrets},
        )

        (entry,) = audit_entries(audit_log)
        assert (entry["tool"], entry["outcome"]) == ("add_remote_storage", "ok")
        assert entry["params"] == {"storage": identifying}
        assert "hidden" not in audit_log.read_text()

    @pytest.mark.asyncio
    async def test_azure_storage_builds_azure_add_request(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP
    ) -> None:
        mock_apm.remote_storages.add.return_value = RemoteStorageAddResult(
            storage=make_remote_storage(storage_id="stor-new"), encryption_key=None,
        )

        await call_tool(admin_server, "add_remote_storage", mock_ctx, storage={
            "storage_type": "azure_blob", "vault_name": "my-container", "account_name": "acct-1",
            "client_id": "client-1", **_AZURE,
        })

        mock_apm.remote_storages.add.assert_called_once_with(AzureBlobStorageAddRequest(
            tenant_id="tenant-1", client_id="client-1", secret="secret-1", account_name="acct-1",
            vault_name="my-container",
        ))


class TestUpdateRemoteStorage:
    @staticmethod
    def _current(mock_apm: MagicMock, storage_type: str = "s3_compatible", **fields: Any) -> RemoteStorage:
        storage = make_remote_storage(storage_type=RemoteStorageType(storage_type), **fields)
        mock_apm.remote_storages.get.return_value = storage
        mock_apm.remote_storages.update.return_value = storage
        return storage

    @pytest.mark.asyncio
    async def test_resolves_and_updates(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        storage = self._current(mock_apm)

        result = await call_tool(
            admin_server, "update_remote_storage", mock_ctx,
            storage_id="stor-001", storage={**_KEYS, "endpoint": "new-endpoint:9000", "trust_self_signed": True},
        )

        assert result["name"] == "DSM-Storage"
        mock_apm.remote_storages.get.assert_called_once_with("stor-001")
        mock_apm.remote_storages.update.assert_called_once_with(
            storage, AccessKeyStorageUpdateRequest("key", "secret", "new-endpoint:9000", True),
        )

    @pytest.mark.asyncio
    async def test_audit_log_identifies_the_storage_without_its_secrets(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, audit_log: Path
    ) -> None:
        self._current(mock_apm)

        await call_tool(
            admin_server, "update_remote_storage", mock_ctx, storage_id="stor-001",
            storage={
                "access_key": "hidden-1", "secret_key": "hidden-2", "endpoint": "new-endpoint:9000",
                "trust_self_signed": False,
            },
        )

        (entry,) = audit_entries(audit_log)
        assert (entry["tool"], entry["outcome"]) == ("update_remote_storage", "ok")
        assert entry["params"] == {"storage_id": "stor-001", "storage": {"endpoint": "new-endpoint:9000"}}
        assert "hidden" not in audit_log.read_text()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("given", "client_id"), [({}, "client-1"), ({"client_id": "client-2"}, "client-2")])
    async def test_azure_storage_keeps_the_client_id_that_is_not_given(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, given: dict[str, str], client_id: str
    ) -> None:
        storage = self._current(mock_apm, "azure_blob", client_id="client-1")

        await call_tool(
            admin_server, "update_remote_storage", mock_ctx, storage_id="stor-001", storage={**_AZURE, **given},
        )

        mock_apm.remote_storages.update.assert_called_once_with(
            storage, AzureBlobStorageUpdateRequest(tenant_id="tenant-1", client_id=client_id, secret="secret-1"),
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("changes", [
        {}, {"name": "DSM-Storage", "status": "connected"}, {"vault_name": "MyVault"},
    ], ids=["empty", "read-only", "fixed"])
    async def test_no_field_to_change_is_rejected_before_any_request(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, changes: dict[str, Any]
    ) -> None:
        error = await tool_error(
            admin_server, "update_remote_storage", mock_ctx, storage_id="stor-001", storage=changes,
        )

        assert error == {"error": "invalid_argument", "argument": "storage", "message": "No field to change was given."}
        assert mock_apm.mock_calls == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("storage_type", "changes", "argument", "message"), [
        ("s3_compatible", {"storage_id": "stor-002"}, "storage.storage_id",
         "storage.storage_id is 'stor-002', but this call addresses 'stor-001'."),
        ("s3_compatible", {"storage_type": "amazon_s3"}, "storage.storage_type",
         "storage.storage_type is fixed when the storage is created and cannot be changed."),
        ("s3_compatible", {"vault_name": "OtherVault"}, "storage.vault_name",
         "storage.vault_name is fixed when the storage is created and cannot be changed."),
        ("azure_blob", {"account_name": "azurestorage02"}, "storage.account_name",
         "storage.account_name is fixed when the storage is created and cannot be changed."),
        ("s3_compatible", {"encryption_enabled": True}, "storage.encryption_enabled",
         "storage.encryption_enabled is fixed when the storage is created and cannot be changed."),
        ("s3_compatible", {"relink_encryption_key": "saved-key"}, "storage.relink_encryption_key",
         "storage.relink_encryption_key applies only when a storage is added."),
        ("s3_compatible", {"unmanaged_retirement_plan_id": "ret-001"}, "storage.unmanaged_retirement_plan_id",
         "storage.unmanaged_retirement_plan_id applies only when a storage is added."),
        ("amazon_s3", {"endpoint": "ep:8080", "client_id": "client-1"}, "storage.endpoint",
         "storage.endpoint, storage.client_id: no effect on amazon_s3 storage, which takes storage.access_key, "
         "storage.secret_key."),
        ("unknown", {"endpoint": "ep:8080"}, "storage.endpoint",
         "storage.endpoint: no effect on unknown storage, which takes storage.access_key, storage.secret_key."),
        ("azure_blob", {"trust_self_signed": True}, "storage.access_key",
         "storage.access_key, storage.secret_key, storage.trust_self_signed: no effect on azure_blob storage, "
         "which takes storage.client_id, storage.client_secret, storage.tenant_id."),
        ("s3_compatible", {"access_key": "", "trust_self_signed": False}, "storage.access_key",
         "Updating s3_compatible storage requires: storage.access_key. Credentials cannot be read back, so they "
         "are given on every update."),
        ("azure_blob", {"access_key": "", "secret_key": "", "tenant_id": "tenant-1"}, "storage.client_id",
         "Updating azure_blob storage requires: storage.client_id, storage.client_secret. Credentials cannot be "
         "read back, so they are given on every update."),
        *(
            (kind, {"endpoint": endpoint, "trust_self_signed": False}, "storage.endpoint",
             f"Updating {kind} storage requires: storage.endpoint. Omit endpoint to keep the current one.")
            for kind in ("s3_compatible", "active_protect_vault") for endpoint in ("", " ")
        ),
    ])
    async def test_change_that_cannot_be_made_is_rejected(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        storage_type: str, changes: dict[str, Any], argument: str, message: str,
    ) -> None:
        self._current(mock_apm, storage_type)

        error = await tool_error(
            admin_server, "update_remote_storage", mock_ctx, storage_id="stor-001", storage={**_KEYS, **changes},
        )

        assert error == {"error": "invalid_argument", "argument": argument, "message": message}
        mock_apm.remote_storages.update.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("storage_type", ["s3_compatible", "active_protect_vault"])
    @pytest.mark.parametrize("given", [{}, {"endpoint": ""}], ids=["omitted", "empty"])
    async def test_endpoint_is_required_when_the_storage_has_none(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, storage_type: str, given: dict[str, str]
    ) -> None:
        self._current(mock_apm, storage_type, endpoint="")

        error = await tool_error(
            admin_server, "update_remote_storage", mock_ctx,
            storage_id="stor-001", storage={**_KEYS, "trust_self_signed": False, **given},
        )

        assert error == {
            "error": "invalid_argument", "argument": "storage.endpoint",
            "message": f"Updating {storage_type} storage requires: storage.endpoint. The storage has no current endpoint.",
        }
        mock_apm.remote_storages.update.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("storage_type", "credentials", "current"), [
        ("amazon_s3", _KEYS, {"endpoint": "s3.example.com:443"}),
        ("azure_blob", _AZURE, {"endpoint": "azurestorage01.example.com:443", "client_id": "client-1"}),
        ("s3_compatible", {**_KEYS, "trust_self_signed": False}, {"client_id": "client-1"}),
    ], ids=["amazon_s3-endpoint", "azure_blob-endpoint", "s3_compatible-client_id"])
    async def test_current_value_of_a_field_the_type_does_not_use_is_accepted_and_not_sent(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP,
        storage_type: str, credentials: dict[str, Any], current: dict[str, str],
    ) -> None:
        self._current(mock_apm, storage_type, **current)

        for storage in (credentials, {**credentials, **current}):
            await call_tool(admin_server, "update_remote_storage", mock_ctx, storage_id="stor-001", storage=storage)

        without, with_current = [call.args[1] for call in mock_apm.remote_storages.update.call_args_list]
        assert with_current == without

    @pytest.mark.asyncio
    @pytest.mark.parametrize("storage_type", [kind.value for kind in RemoteStorageType])
    async def test_a_get_result_with_credentials_is_accepted_for_every_type(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, storage_type: str
    ) -> None:
        """trust_self_signed=false is accepted for every type, also for those that do not use it."""
        is_azure = storage_type.startswith("azure")
        credentials = _AZURE if is_azure else _KEYS
        storage = self._current(mock_apm, storage_type, client_id="client-1" if is_azure else "")

        await call_tool(
            admin_server, "update_remote_storage", mock_ctx,
            storage_id="stor-001", storage={**storage.to_dict(), **credentials, "trust_self_signed": False},
        )

        mock_apm.remote_storages.update.assert_called_once()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("storage_type", ["s3_compatible", "active_protect_vault"])
    async def test_trust_self_signed_is_required_for_a_type_with_an_endpoint(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, storage_type: str
    ) -> None:
        self._current(mock_apm, storage_type)

        error = await tool_error(
            admin_server, "update_remote_storage", mock_ctx, storage_id="stor-001", storage=_KEYS,
        )

        assert error == {
            "error": "invalid_argument", "argument": "storage.trust_self_signed",
            "message": f"Updating {storage_type} storage requires: storage.trust_self_signed. "
                       "trust_self_signed cannot be read back, so it is given on every update: true if the "
                       "endpoint's certificate is self-signed, else false.",
        }
        mock_apm.remote_storages.update.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("storage_type", ["s3_compatible", "active_protect_vault"])
    async def test_every_missing_field_is_named_at_once(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, storage_type: str
    ) -> None:
        self._current(mock_apm, storage_type)

        error = await tool_error(
            admin_server, "update_remote_storage", mock_ctx,
            storage_id="stor-001", storage={"access_key": "key", "endpoint": ""},
        )

        assert error == {
            "error": "invalid_argument", "argument": "storage.secret_key",
            "message": f"Updating {storage_type} storage requires: storage.secret_key, storage.endpoint, "
                       "storage.trust_self_signed. Credentials cannot be read back, so they are given on every "
                       "update. Omit endpoint to keep the current one. trust_self_signed cannot be read back, so it "
                       "is given on every update: true if the endpoint's certificate is self-signed, else false.",
        }
        mock_apm.remote_storages.update.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("trust", [True, False])
    async def test_given_trust_self_signed_is_sent(
        self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP, trust: bool
    ) -> None:
        storage = self._current(mock_apm)

        await call_tool(
            admin_server, "update_remote_storage", mock_ctx,
            storage_id="stor-001", storage={**_KEYS, "trust_self_signed": trust},
        )

        mock_apm.remote_storages.update.assert_called_once_with(
            storage, AccessKeyStorageUpdateRequest("key", "secret", storage.endpoint, trust),
        )


class TestDeleteRemoteStorage:
    @pytest.mark.asyncio
    async def test_preview_then_execute(self, mock_apm: MagicMock, mock_ctx: MagicMock, admin_server: FastMCP) -> None:
        storage = make_remote_storage()
        mock_apm.remote_storages.get.return_value = storage
        mock_apm.remote_storages.delete.return_value = None

        await assert_destructive_preview_then_execute(
            admin_server,
            mock_ctx,
            "delete_remote_storage",
            {"storage_id": "stor-001"},
            mock_apm.remote_storages.delete,
            expected_target={"name": storage.name, "storage_id": storage.storage_id, "storage_type": storage.storage_type.value},
        )

        mock_apm.remote_storages.delete.assert_called_once_with(storage)
