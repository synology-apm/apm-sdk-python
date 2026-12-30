"""The APMClient double keeps the shape of the real SDK classes."""
from __future__ import annotations

import inspect
from typing import Any, get_type_hints
from unittest.mock import AsyncMock, MagicMock

import pytest

from synology_apm.sdk import APMClient
from synology_apm.sdk.collections.machine import MachineWorkloadCollection
from tests.unit.client_double import make_mock_client

# ── The real tree, read from an offline client ────────────────────────────────


def _public_names(obj: object) -> set[str]:
    return {name for name in dir(obj) if not name.startswith("_")}


def _real_collections() -> dict[str, object]:
    """Every collection object of a real, unconnected client by its dotted path; "" is the client."""
    found: dict[str, object] = {}

    def visit(path: str, node: object) -> None:
        found[path] = node
        for name in sorted(_public_names(type(node))):
            if isinstance(inspect.getattr_static(type(node), name), property) and name != "my_server":
                value = getattr(node, name)
                if type(value).__module__.startswith("synology_apm.sdk.collections"):
                    visit(f"{path}.{name}".lstrip("."), value)

    visit("", APMClient("apm.corp.com", "admin", "secret"))
    return found


_REAL = _real_collections()


def _at(root: Any, path: str) -> Any:
    for name in filter(None, path.split(".")):
        root = getattr(root, name)
    return root


def _public_methods(node: object) -> list[str]:
    return [name for name in sorted(_public_names(type(node)))
            if inspect.isfunction(inspect.getattr_static(type(node), name))]


_METHODS = [(path, name) for path, node in _REAL.items() for name in _public_methods(node)]


def test_real_tree_is_walked_below_the_first_level() -> None:
    assert {"machine.workloads", "m365.exchange_export", "activities.backup"} <= _REAL.keys()


@pytest.mark.parametrize("path", _REAL, ids=lambda path: path or "client")
def test_every_collection_has_exactly_the_real_public_attributes(path: str) -> None:
    client = make_mock_client()
    client.my_server = client.device_id = None  # value properties exist once a test sets them

    double = _at(client, path)

    mock_api = _public_names(MagicMock(spec_set=[]))
    assert _public_names(double) - mock_api == _public_names(_REAL[path]) - mock_api


@pytest.mark.parametrize(("path", "name"), _METHODS, ids=lambda value: value or "client")
def test_every_method_keeps_its_kind_and_signature(path: str, name: str) -> None:
    real = getattr(_REAL[path], name)
    method = getattr(_at(make_mock_client(), path), name)

    assert isinstance(method, AsyncMock) == inspect.iscoroutinefunction(real)
    with pytest.raises(TypeError):
        method(no_such_argument=1)


# ── Misuse ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("path", _REAL, ids=lambda path: path or "client")
@pytest.mark.parametrize("name", ["no_such_method", "_session"])
def test_unknown_or_private_attribute_raises(path: str, name: str) -> None:
    double = _at(make_mock_client(), path)

    with pytest.raises(AttributeError):
        getattr(double, name)
    with pytest.raises(AttributeError):
        setattr(double, name, AsyncMock())


@pytest.mark.parametrize(
    ("args", "kwargs"),
    [((), {}), (("wl-001",), {}), (("wl-001", "ns-001", "extra"), {}), (("wl-001",), {"name_space": "ns-001"})],
    ids=["no-arguments", "missing-argument", "surplus-positional", "renamed-keyword"],
)
def test_arguments_the_signature_rejects_raise(args: tuple[str, ...], kwargs: dict[str, str]) -> None:
    client = make_mock_client()

    with pytest.raises(TypeError):
        client.machine.workloads.get(*args, **kwargs)


@pytest.mark.parametrize("path", ["get_site_info", "machine", "machine.workloads.get"])
def test_methods_and_collections_cannot_be_replaced(path: str) -> None:
    client = make_mock_client()
    owner, _, name = path.rpartition(".")

    with pytest.raises(AttributeError, match="return_value or side_effect"):
        setattr(_at(client, owner), name, AsyncMock())


# ── Use ───────────────────────────────────────────────────────────────────────


async def test_awaiting_a_method_returns_the_configured_value_and_records_the_call() -> None:
    client = make_mock_client()
    client.machine.workloads.get.return_value = "workload"

    assert await client.machine.workloads.get("wl-001", namespace="ns-001") == "workload"

    client.machine.workloads.get.assert_awaited_once_with("wl-001", namespace="ns-001")
    assert [call[0] for call in client.method_calls] == ["machine.workloads.get"]


async def test_side_effect_is_raised() -> None:
    client = make_mock_client()
    client.connect.side_effect = OSError("refused")

    with pytest.raises(OSError, match="refused"):
        await client.connect()


async def test_async_with_yields_the_double_and_lets_exceptions_through() -> None:
    client = make_mock_client()

    with pytest.raises(OSError, match="inside"):
        async with client as entered:
            raise OSError("inside")
    assert entered is client


def test_value_properties_are_unset_until_the_test_sets_them() -> None:
    client = make_mock_client()
    for name in ("my_server", "device_id"):
        with pytest.raises(AttributeError):
            getattr(client, name)

    client.device_id = "did-abc"

    assert client.device_id == "did-abc"


async def test_doubles_share_no_state() -> None:
    first, second = make_mock_client(), make_mock_client()
    first.machine.workloads.list.return_value = ([], 0)
    await first.machine.workloads.list()

    second.machine.workloads.list.assert_not_called()
    assert second.machine.workloads.list.return_value != ([], 0)


def test_property_annotations_name_the_collections_the_client_returns() -> None:
    """The double follows annotations, so they must agree with the objects the client holds."""
    for path, node in _REAL.items():
        if path:
            owner, _, name = path.rpartition(".")
            prop = inspect.getattr_static(type(_REAL[owner]), name)
            assert get_type_hints(prop.fget)["return"] is type(node)
    assert type(_REAL["machine.workloads"]) is MachineWorkloadCollection
