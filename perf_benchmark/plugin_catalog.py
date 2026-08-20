"""Startup discovery and activation of independent Benchmark Plugins."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol

from pydantic import BaseModel, TypeAdapter

from perf_benchmark.core.plugins import copy_value


class HostContract(Protocol):
    """Marker protocol for Chassis-owned typed contracts."""


@dataclass(frozen=True, slots=True)
class TypedContract:
    name: str
    version: str
    provider_type: type | None = None

    def __post_init__(self) -> None:
        if not self.name or not self.version:
            raise ValueError("Host Contract identity must not be empty")


@dataclass(frozen=True, slots=True)
class PluginDescriptor:
    plugin: str
    version: str
    scope: str
    config_schema: type[BaseModel] | Any
    provides: tuple[str, ...]
    factory: object
    source: str | None = None
    content_digest: str | None = None

    def __post_init__(self) -> None:
        if not self.plugin or not self.version:
            raise ValueError("Plugin identity must not be empty")
        if self.scope not in {"host", "run", "execution"}:
            raise ValueError(f"unsupported Plugin scope: {self.scope!r}")
        if not self.provides or any(not value for value in self.provides):
            raise ValueError(f"Plugin {self.plugin!r} must provide Host Contract(s)")

    def manifest(self) -> dict[str, object]:
        return {
            "plugin": self.plugin,
            "version": self.version,
            "scope": self.scope,
            "provides": list(self.provides),
            "config_schema": getattr(self.config_schema, "__name__", str(self.config_schema)),
            "source": self.source,
            "content_digest": self.content_digest,
        }


@dataclass(frozen=True, slots=True)
class PluginActivation:
    name: str
    plugin: str
    version: str
    scope: str
    config: Mapping[str, object]
    criticality: str = "required"
    provides: tuple[str, ...] = ()
    factory: object | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not self.name or not self.plugin or not self.version:
            raise ValueError("Plugin Activation identity must not be empty")
        if self.scope not in {"host", "run", "execution"}:
            raise ValueError(f"unsupported Activation scope: {self.scope!r}")
        if self.criticality not in {"required", "optional"}:
            raise ValueError("Plugin Activation criticality must be required or optional")
        object.__setattr__(self, "config", copy_value(self.config, frozen=True))
        object.__setattr__(self, "provides", tuple(self.provides))

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "plugin": self.plugin,
            "version": self.version,
            "scope": self.scope,
            "config": copy_value(self.config, frozen=False),
            "criticality": self.criticality,
            "provides": list(self.provides),
        }


@dataclass(frozen=True, slots=True)
class ContractBinding:
    contract: str
    version: str
    activation_name: str
    order: int = 0

    def as_dict(self) -> dict[str, object]:
        return {
            "contract": self.contract,
            "version": self.version,
            "activation": self.activation_name,
            "order": self.order,
        }


class IndependentPluginCatalog:
    """Startup-discovered catalog for complete, independent Plugins."""

    def __init__(self) -> None:
        self._descriptors: dict[str, PluginDescriptor] = {}
        self._contracts: dict[str, TypedContract] = {}
        self._frozen = False

    @property
    def frozen(self) -> bool:
        return self._frozen

    def contract(self, name: str, version: str, provider_type: type | None = None) -> None:
        if self._frozen:
            raise RuntimeError("Plugin catalog is frozen")
        existing = self._contracts.get(name)
        if existing is not None and existing.version != version:
            raise ValueError(f"Host Contract {name!r} has conflicting versions")
        self._contracts[name] = TypedContract(name, version, provider_type)

    def register(self, descriptor: PluginDescriptor) -> None:
        if self._frozen:
            raise RuntimeError("Plugin catalog is frozen")
        if descriptor.plugin in self._descriptors:
            raise ValueError(f"duplicate Plugin: {descriptor.plugin!r}")
        missing = set(descriptor.provides).difference(self._contracts)
        if missing:
            raise ValueError(
                f"Plugin {descriptor.plugin!r} provides unknown Host Contract(s): {sorted(missing)!r}"
            )
        self._descriptors[descriptor.plugin] = descriptor

    def resolve(self, plugin: str) -> PluginDescriptor:
        try:
            return self._descriptors[plugin]
        except KeyError as error:
            available = ", ".join(sorted(self._descriptors)) or "<none>"
            raise ValueError(f"unknown Plugin {plugin!r}; available: {available}") from error

    def freeze(self) -> None:
        self._frozen = True

    def discover_entry_points(self, group: str = "perf_benchmark.plugins") -> None:
        if self._frozen:
            raise RuntimeError("Plugin catalog is frozen")
        from importlib.metadata import entry_points

        for entry_point in entry_points(group=group):
            register = entry_point.load()
            if not callable(register):
                raise TypeError(f"Plugin entry point {entry_point.name!r} must be callable")
            register(self)

    def activate(
        self, raw: Mapping[str, object], *, expected_scope: str | None = None
    ) -> PluginActivation:
        if not self._frozen:
            raise RuntimeError("Plugin catalog must be frozen before Activation")
        name, plugin = raw.get("name"), raw.get("plugin")
        if not isinstance(name, str) or not name:
            raise ValueError("Plugin Activation requires a non-empty name")
        if not isinstance(plugin, str) or not plugin:
            raise ValueError(f"Activation {name!r} requires a canonical plugin")
        descriptor = self.resolve(plugin)
        if expected_scope is not None and descriptor.scope != expected_scope:
            raise ValueError(
                f"Activation {name!r} uses {plugin!r} with scope {descriptor.scope!r}; "
                f"expected {expected_scope!r}"
            )
        configured = raw.get("config", {})
        if not isinstance(configured, Mapping):
            raise ValueError(f"Activation {name!r} config must be a mapping")
        model = TypeAdapter(descriptor.config_schema).validate_python(dict(configured))
        normalized = (
            model.model_dump(mode="json", exclude_none=True)
            if isinstance(model, BaseModel)
            else dict(configured)
        )
        return PluginActivation(
            name, descriptor.plugin, descriptor.version, descriptor.scope, normalized,
            raw.get("criticality", "required"), descriptor.provides, descriptor.factory,
        )

    def bindings(
        self,
        activations: tuple[PluginActivation, ...],
        cardinality: Mapping[str, tuple[int, int | None]],
    ) -> tuple[ContractBinding, ...]:
        by_contract: dict[str, list[PluginActivation]] = {name: [] for name in cardinality}
        for activation in activations:
            for contract in activation.provides:
                if contract in by_contract:
                    by_contract[contract].append(activation)
        bindings: list[ContractBinding] = []
        for contract, (minimum, maximum) in cardinality.items():
            providers = by_contract[contract]
            if len(providers) < minimum or (maximum is not None and len(providers) > maximum):
                raise ValueError(
                    f"Contract Slot {contract!r} requires {minimum}..{maximum or 'N'} provider(s), "
                    f"got {len(providers)}"
                )
            bindings.extend(
                ContractBinding(contract, self._contracts[contract].version, provider.name, index)
                for index, provider in enumerate(providers)
            )
        return tuple(bindings)

    def installed(self) -> tuple[dict[str, object], ...]:
        return tuple(
            descriptor.manifest()
            for descriptor in sorted(self._descriptors.values(), key=lambda item: item.plugin)
        )
