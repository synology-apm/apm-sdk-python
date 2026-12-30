"""Two-way tables between raw API values and SDK enum members (private module).

A codec is built from one raw → member table and holds everything the SDK does with it:
reading a response value, writing a request value, and listing the values that filter by a
member. Each codec lives in the module that owns the parser or request builder using it.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Generic, TypeVar

RawT = TypeVar("RawT", bound=str | int)
EnumT = TypeVar("EnumT", bound=Enum)


@dataclass(frozen=True, eq=False)
class EnumCodec(Generic[RawT, EnumT]):
    """An immutable raw ↔ member table; an unknown raw value decodes to None.

    Attributes:
        table: Member each raw value decodes to.
        filters: Raw values to filter a member by, where the filter does not take exactly the
            values that decode to it.
        aliases: Members the API has no raw value for, sent as a raw value that decodes to
            another member.

    Raises:
        ValueError: ``filters`` or ``aliases`` contradicts ``table``.
    """

    table: Mapping[RawT, EnumT]
    filters: Mapping[EnumT, tuple[RawT, ...]] = field(default_factory=dict, kw_only=True)
    aliases: Mapping[EnumT, RawT] = field(default_factory=dict, kw_only=True)
    _raw_values: Mapping[EnumT, tuple[RawT, ...]] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        raw_values: dict[EnumT, tuple[RawT, ...]] = {}
        for raw, member in self.table.items():
            raw_values[member] = (*raw_values.get(member, ()), raw)
        declared = [(member, raw) for member, raws in self.filters.items() for raw in raws]
        for member, raw in declared:
            if self.table.get(raw) is not member:
                raise ValueError(f"{raw!r} is declared for {member} but does not decode to it.")
        for member, raw in self.aliases.items():
            if member in raw_values or raw not in self.table:
                raise ValueError(f"{raw!r} cannot be an alias for {member}.")
            raw_values[member] = (raw,)

        for name in ("table", "filters", "aliases"):
            object.__setattr__(self, name, MappingProxyType(dict(getattr(self, name))))
        object.__setattr__(self, "_raw_values", MappingProxyType(raw_values))

    def __contains__(self, member: object) -> bool:
        """Whether the API has a raw value (its own or an alias) for this member."""
        return member in self._raw_values

    def decode(self, raw: RawT | None) -> EnumT | None:
        """The member of a raw value; None when the value is missing or unknown."""
        # An empty value of any JSON type counts as missing; 0 is a value.
        return self.table.get(raw) if raw or raw == 0 else None

    def encode(self, member: EnumT) -> RawT:
        """The one raw value to send for a member.

        Raises:
            ValueError: The member has no raw value, or several (it can only be decoded and filtered on).
        """
        raws = self._raw_values.get(member, ())
        if len(raws) != 1:
            reason = f"several raw values {raws}" if raws else "no raw value"
            raise ValueError(f"{member} cannot be encoded: it has {reason}.")
        return raws[0]

    def filter_values(self, member: EnumT) -> tuple[RawT, ...]:
        """The raw values that filter a list by a member.

        Raises:
            ValueError: The member has no raw value.
        """
        if member not in self:
            raise ValueError(f"{member} cannot be filtered on: it has no raw value.")
        return self.filters.get(member, self._raw_values[member])


@dataclass(frozen=True, eq=False)
class FallbackEnumCodec(EnumCodec[RawT, EnumT]):
    """An EnumCodec that decodes a missing or unknown raw value to a fallback member.

    Attributes:
        fallback: Member of every raw value that is not in ``table``.
    """

    fallback: EnumT = field(kw_only=True)

    def decode(self, raw: RawT | None) -> EnumT:
        """The member of a raw value; the fallback when the value is missing or unknown."""
        member = super().decode(raw)
        return self.fallback if member is None else member
