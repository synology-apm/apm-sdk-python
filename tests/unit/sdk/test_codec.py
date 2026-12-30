"""EnumCodec behaviour, and the consistency of every codec the SDK defines."""
from __future__ import annotations

import dataclasses
from enum import Enum
from typing import Any

import pytest

from synology_apm.sdk._codec import EnumCodec, FallbackEnumCodec
from tests.compat import describe


class _Color(Enum):
    RED = "red"
    BLUE = "blue"
    GREEN = "green"
    TEAL = "teal"
    UNKNOWN = "unknown"


_TABLE = {"R": _Color.RED, "CRIMSON": _Color.RED, "B": _Color.BLUE, "G": _Color.GREEN}

# ── Decoding ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("raw", "expected"), [("R", _Color.RED), ("CRIMSON", _Color.RED), ("B", _Color.BLUE)])
def test_decode_known_value(raw: str, expected: _Color) -> None:
    assert EnumCodec(_TABLE).decode(raw) is expected
    assert FallbackEnumCodec(_TABLE, fallback=_Color.UNKNOWN).decode(raw) is expected


@pytest.mark.parametrize("raw", ["PURPLE", "r", "red", "RED", "", None, 0, [], {}])
def test_decode_unknown_or_missing_value(raw: Any) -> None:
    assert EnumCodec(_TABLE).decode(raw) is None
    assert FallbackEnumCodec(_TABLE, fallback=_Color.UNKNOWN).decode(raw) is _Color.UNKNOWN


def test_decode_zero_is_a_value() -> None:
    codec = EnumCodec({0: _Color.RED, 1: _Color.BLUE})
    assert codec.decode(0) is _Color.RED
    assert codec.decode(None) is None


# ── Encoding ──────────────────────────────────────────────────────────────────


def test_encode_single_raw_value() -> None:
    assert EnumCodec(_TABLE).encode(_Color.BLUE) == "B"


def test_encode_uses_the_alias() -> None:
    codec = EnumCodec(_TABLE, aliases={_Color.TEAL: "B"})
    assert codec.encode(_Color.TEAL) == "B"
    assert codec.decode("B") is _Color.BLUE


def test_encode_ambiguous_member_raises() -> None:
    with pytest.raises(ValueError, match=r"_Color\.RED cannot be encoded: it has several raw values"):
        EnumCodec(_TABLE).encode(_Color.RED)


def test_encode_member_without_raw_value_raises() -> None:
    codec = FallbackEnumCodec(_TABLE, fallback=_Color.UNKNOWN)
    with pytest.raises(ValueError, match=r"_Color\.UNKNOWN cannot be encoded: it has no raw value"):
        codec.encode(_Color.UNKNOWN)


# ── Filtering ─────────────────────────────────────────────────────────────────


def test_filter_values_default_to_every_value_that_decodes_to_the_member() -> None:
    assert EnumCodec(_TABLE).filter_values(_Color.RED) == ("R", "CRIMSON")


def test_filter_values_use_the_declared_values() -> None:
    codec = EnumCodec(_TABLE, filters={_Color.RED: ("CRIMSON",)})
    assert codec.filter_values(_Color.RED) == ("CRIMSON",)
    assert codec.filter_values(_Color.BLUE) == ("B",)


def test_filter_values_of_an_alias() -> None:
    assert EnumCodec(_TABLE, aliases={_Color.TEAL: "B"}).filter_values(_Color.TEAL) == ("B",)


def test_filter_values_of_a_member_without_raw_value_raises() -> None:
    with pytest.raises(ValueError, match=r"_Color\.TEAL cannot be filtered on: it has no raw value"):
        EnumCodec(_TABLE).filter_values(_Color.TEAL)


def test_contains_members_that_have_a_raw_value() -> None:
    codec = FallbackEnumCodec(_TABLE, aliases={_Color.TEAL: "B"}, fallback=_Color.UNKNOWN)
    assert [m for m in _Color if m in codec] == [_Color.RED, _Color.BLUE, _Color.GREEN, _Color.TEAL]


# ── Construction and immutability ─────────────────────────────────────────────


@pytest.mark.parametrize("declared", [
    {"filters": {_Color.RED: ("R", "B")}},
    {"aliases": {_Color.TEAL: "X"}},
    {"aliases": {_Color.RED: "B"}},
])
def test_declaration_that_contradicts_the_table_raises(declared: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match=r"does not decode to it|cannot be an alias"):
        EnumCodec(_TABLE, **declared)


def test_codec_is_immutable() -> None:
    source = dict(_TABLE)
    codec: Any = EnumCodec(source)
    source["B"] = _Color.RED
    assert codec.decode("B") is _Color.BLUE
    with pytest.raises(TypeError):
        codec.table["B"] = _Color.RED
    with pytest.raises(dataclasses.FrozenInstanceError):
        codec.table = {}


# ── Every codec of the SDK ────────────────────────────────────────────────────

_CODECS = describe.sdk_codecs()


def test_codecs_are_found_by_introspection() -> None:
    assert {"logs._LOG_LEVEL_CODEC", "machine_sandbox._VDISK_MODE_CODEC", "_versions._VERSION_STATUS_CODEC"} <= set(_CODECS)
    # The log level codec is imported by _activity_parsers and listed once, under its owner.
    assert "_activity_parsers._LOG_LEVEL_CODEC" not in _CODECS


@pytest.mark.parametrize("codec", _CODECS.values(), ids=_CODECS)
def test_sdk_codec_is_consistent(codec: EnumCodec[Any, Any]) -> None:
    ambiguous = {m for m in codec.table.values() if list(codec.table.values()).count(m) > 1}
    for member in describe.codec_enum(codec):
        if member not in codec or member in codec.aliases:
            continue
        if member not in ambiguous:
            assert codec.decode(codec.encode(member)) is member
        assert codec.filter_values(member)
        assert [codec.decode(raw) for raw in codec.filter_values(member)] == [member] * len(codec.filter_values(member))


def test_sdk_aliases_are_the_known_ones() -> None:
    """An alias does not survive a round trip, so each one is listed here deliberately."""
    aliases = {(name, member.name) for name, codec in _CODECS.items() for member in codec.aliases}
    assert aliases == {
        ("_activity_parsers._RESTORE_STATUS_CODEC", "SANDBOX_READY"),
        ("_locations._DESTINATION_TYPE_CODEC", "AMAZON_S3_CHINA"),
        ("_locations._DESTINATION_TYPE_CODEC", "AZURE_BLOB_CHINA"),
    }
