from __future__ import annotations

from collections.abc import Mapping as MappingABC, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Generic, Mapping, TypeVar


FactoryT = TypeVar("FactoryT")


def copy_value(value: Any, *, frozen: bool) -> Any:
    """Deep-copy ``value``, freezing mappings, sequences, and sets when requested."""
    if isinstance(value, MappingABC):
        copied = {key: copy_value(item, frozen=frozen) for key, item in value.items()}
        return MappingProxyType(copied) if frozen else copied
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        copied = (copy_value(item, frozen=frozen) for item in value)
        return tuple(copied) if frozen else list(copied)
    if isinstance(value, (set, frozenset)):
        copied = (copy_value(item, frozen=frozen) for item in sorted(value, key=repr))
        return frozenset(copied) if frozen else list(copied)
    return deepcopy(value)


@dataclass(frozen=True, slots=True)
class PluginSpec(Generic[FactoryT]):
    category: str
    name: str
    version: str
    factory: FactoryT
    capabilities: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.category or not self.name or not self.version:
            raise ValueError("plugin category, name and version must not be empty")
        object.__setattr__(self, "capabilities", copy_value(self.capabilities, frozen=True))
