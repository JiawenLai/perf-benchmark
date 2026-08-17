from __future__ import annotations

from collections.abc import Mapping as MappingABC, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Generic, Mapping, TypeVar


FactoryT = TypeVar("FactoryT")


def copy_value(value: object, *, frozen: bool) -> object:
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
class PluginManifest:
    """Validated package metadata; activation remains a Host/Profile decision."""

    plugin_id: str
    version: str
    runtime: str = "in-process"
    provides: tuple[str, ...] = ()
    requires: tuple[str, ...] = ()
    config_schema: str | None = None
    permissions: tuple[str, ...] = ()
    source: str | None = None
    content_digest: str | None = None

    def __post_init__(self) -> None:
        if not self.plugin_id or not self.version or not self.runtime:
            raise ValueError("plugin manifest identity and runtime must not be empty")
        for label, values in (("provides", self.provides), ("requires", self.requires)):
            normalized = tuple(values)
            if any(not isinstance(value, str) or not value for value in normalized):
                raise ValueError(f"plugin manifest {label} must contain non-empty strings")
            object.__setattr__(self, label, normalized)
        object.__setattr__(self, "permissions", tuple(self.permissions))

    def as_dict(self) -> dict[str, object]:
        return {
            "plugin_id": self.plugin_id,
            "version": self.version,
            "runtime": self.runtime,
            "provides": list(self.provides),
            "requires": list(self.requires),
            "config_schema": self.config_schema,
            "permissions": list(self.permissions),
            "source": self.source,
            "content_digest": self.content_digest,
        }


@dataclass(frozen=True, slots=True)
class PluginSpec(Generic[FactoryT]):
    category: str
    name: str
    version: str
    factory: FactoryT
    capabilities: Mapping[str, object] = field(default_factory=dict)
    manifest: PluginManifest | None = None

    def __post_init__(self) -> None:
        if not self.category or not self.name or not self.version:
            raise ValueError("plugin category, name and version must not be empty")
        object.__setattr__(self, "capabilities", copy_value(self.capabilities, frozen=True))
        if self.manifest is not None and (
            self.manifest.plugin_id != self.name or self.manifest.version != self.version
        ):
            raise ValueError("plugin manifest identity must match the registered PluginSpec")

    def binding(self, **values) -> PluginBinding:
        return PluginBinding(
            self.category,
            self.name,
            self.version,
            capabilities=self.capabilities,
            factory=self.factory,
            **values,
        )


@dataclass(frozen=True, slots=True)
class PluginBinding:
    category: str
    name: str
    version: str
    config: Mapping[str, object] = field(default_factory=dict)
    capabilities: Mapping[str, object] = field(default_factory=dict)
    order: int = 0
    criticality: str = "required"
    factory: object | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "config", copy_value(self.config, frozen=True))
        object.__setattr__(self, "capabilities", copy_value(self.capabilities, frozen=True))

    def as_dict(self) -> dict[str, object]:
        return {
            "category": self.category,
            "name": self.name,
            "version": self.version,
            "config": copy_value(self.config, frozen=False),
            "capabilities": copy_value(self.capabilities, frozen=False),
            "order": self.order,
            "criticality": self.criticality,
        }


class PluginRegistry(Generic[FactoryT]):
    # A category-specific registry that is immutable after composition.

    def __init__(self, category: str) -> None:
        if not category:
            raise ValueError("plugin registry category must not be empty")
        self._category = category
        self._specs: dict[str, PluginSpec[FactoryT]] = {}
        self._frozen = False

    @property
    def category(self) -> str:
        return self._category

    @property
    def frozen(self) -> bool:
        return self._frozen

    def register(
        self,
        name: str,
        factory: FactoryT | None = None,
        *,
        version: str = "1",
        capabilities: Mapping[str, object] | None = None,
        manifest: PluginManifest | None = None,
    ):
        def decorator(value: FactoryT) -> FactoryT:
            if self._frozen:
                raise RuntimeError(f"{self.category} registry is frozen")
            if name in self._specs:
                raise ValueError(f"duplicate {self.category} plugin: {name!r}")
            self._specs[name] = PluginSpec(
                category=self.category,
                name=name,
                version=version,
                factory=value,
                capabilities=capabilities or {},
                manifest=manifest,
            )
            return value

        return decorator if factory is None else decorator(factory)

    def resolve(self, name: str) -> PluginSpec[FactoryT]:
        try:
            return self._specs[name]
        except KeyError as error:
            available = ", ".join(sorted(self._specs)) or "<none>"
            raise ValueError(
                f"unknown {self.category} plugin {name!r}; available: {available}"
            ) from error

    def names(self) -> tuple[str, ...]:
        return tuple(self._specs)

    def specs(self) -> tuple[PluginSpec[FactoryT], ...]:
        """Return the composed specs for Host catalog discovery."""
        return tuple(self._specs.values())

    def freeze(self) -> None:
        self._frozen = True

    def binding(
        self,
        name: str,
        *,
        config: Mapping[str, object] | None = None,
        order: int = 0,
        criticality: str = "required",
    ) -> PluginBinding:
        return self.resolve(name).binding(
            config=config or {},
            order=order,
            criticality=criticality,
        )
