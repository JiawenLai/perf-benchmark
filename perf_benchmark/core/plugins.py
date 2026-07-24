from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Generic, Mapping, TypeVar


FactoryT = TypeVar("FactoryT")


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
        object.__setattr__(self, "capabilities", MappingProxyType(dict(self.capabilities)))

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
        object.__setattr__(self, "config", MappingProxyType(dict(self.config)))
        object.__setattr__(self, "capabilities", MappingProxyType(dict(self.capabilities)))

    def as_dict(self) -> dict[str, object]:
        return {
            "category": self.category,
            "name": self.name,
            "version": self.version,
            "config": dict(self.config),
            "capabilities": dict(self.capabilities),
            "order": self.order,
            "criticality": self.criticality,
        }


class PluginRegistry(Generic[FactoryT]):
    """A category-specific registry that is immutable after composition."""

    def __init__(self, category: str) -> None:
        if not category:
            raise ValueError("plugin registry category must not be empty")
        self.category = category
        self._specs: dict[str, PluginSpec[FactoryT]] = {}
        self._frozen = False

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
