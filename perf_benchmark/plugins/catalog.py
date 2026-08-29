"""Startup discovery and activation of independent Benchmark Plugins."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import logging
from typing import Any, Mapping, Protocol

from pydantic import BaseModel, TypeAdapter

from perf_benchmark.core.freeze import copy_value
from perf_benchmark.plugins.contracts import CANONICAL_CONTRACT_TYPES


logger = logging.getLogger(__name__)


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
    capabilities: Mapping[str, object] = field(default_factory=dict)
    source: str | None = None
    content_digest: str | None = None

    def __post_init__(self) -> None:
        if not self.plugin or not self.version:
            raise ValueError("Plugin identity must not be empty")
        if self.scope not in {"host", "run", "execution"}:
            raise ValueError(f"unsupported Plugin scope: {self.scope!r}")
        if not self.provides or any(not value for value in self.provides):
            raise ValueError(f"Plugin {self.plugin!r} must provide Host Contract(s)")
        if (
            not isinstance(self.config_schema, type)
            or not issubclass(self.config_schema, BaseModel)
            or self.config_schema.model_config.get("extra") != "forbid"
        ):
            raise ValueError(f"Plugin {self.plugin!r} must own a strict Pydantic config schema")
        if not callable(self.factory):
            raise ValueError(f"Plugin {self.plugin!r} must declare an executable factory")
        object.__setattr__(self, "capabilities", copy_value(self.capabilities, frozen=True))

    def manifest(self) -> dict[str, object]:
        return {
            "plugin": self.plugin,
            "version": self.version,
            "scope": self.scope,
            "provides": list(self.provides),
            "capabilities": copy_value(self.capabilities, frozen=False),
            "config_schema": getattr(self.config_schema, "__name__", str(self.config_schema)),
            "source": self.source,
            "content_digest": self.content_digest,
            "factory": _factory_identity(self.factory),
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
    manifest: Mapping[str, object] = field(default_factory=dict)
    order: int = 0

    def __post_init__(self) -> None:
        if not self.name or not self.plugin or not self.version:
            raise ValueError("Plugin Activation identity must not be empty")
        if self.scope not in {"host", "run", "execution"}:
            raise ValueError(f"unsupported Activation scope: {self.scope!r}")
        if not self.criticality:
            raise ValueError("Plugin Activation criticality must not be empty")
        object.__setattr__(self, "config", copy_value(self.config, frozen=True))
        object.__setattr__(self, "provides", tuple(self.provides))
        object.__setattr__(self, "manifest", copy_value(self.manifest, frozen=True))

    @property
    def category(self) -> str:
        return self.provides[0]

    @property
    def capabilities(self) -> Mapping[str, object]:
        return self.manifest.get("capabilities", {})

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "plugin": self.plugin,
            "version": self.version,
            "scope": self.scope,
            "config": copy_value(self.config, frozen=False),
            "criticality": self.criticality,
            "provides": list(self.provides),
            "manifest": copy_value(self.manifest, frozen=False),
        }


@dataclass(frozen=True, slots=True)
class PluginBinding:
    """One typed provider bound to one validated Plugin Activation.

    Activation is compile-time identity and normalized configuration. Binding is
    the runtime hand-off. Keeping the provider here avoids the old phase change
    where ``PluginActivation.factory`` meant a builder before compilation and a
    provider afterwards.
    """

    activation: PluginActivation
    contract: str
    provider: object = field(repr=False, compare=False)
    order: int = 0

    def __post_init__(self) -> None:
        if self.contract not in self.activation.provides:
            raise ValueError(
                f"Activation {self.activation.name!r} does not provide Host Contract "
                f"{self.contract!r}"
            )

    name = property(lambda self: self.activation.name)
    plugin = property(lambda self: self.activation.plugin)
    version = property(lambda self: self.activation.version)
    scope = property(lambda self: self.activation.scope)
    config = property(lambda self: self.activation.config)
    criticality = property(lambda self: self.activation.criticality)
    manifest = property(lambda self: self.activation.manifest)
    provides = property(lambda self: (self.contract,))
    category = property(lambda self: self.contract)
    capabilities = property(lambda self: self.activation.capabilities)

    def with_order(self, order: int) -> "PluginBinding":
        return replace(self, order=order)

    def as_dict(self) -> dict[str, object]:
        value = self.activation.as_dict()
        value["contract"] = self.contract
        value["order"] = self.order
        return value

    @classmethod
    def synthetic(
        cls,
        *,
        name: str,
        plugin: str | None = None,
        contract: str,
        provider: object,
        config: Mapping[str, object],
        version: str = "1",
        scope: str = "execution",
        criticality: str = "required",
        capabilities: Mapping[str, object] | None = None,
        order: int = 0,
    ) -> "PluginBinding":
        activation = PluginActivation(
            name=name,
            plugin=name if plugin is None else plugin,
            version=version,
            scope=scope,
            config=config,
            criticality=criticality,
            provides=(contract,),
            manifest={"capabilities": dict(capabilities or {})},
        )
        return cls(activation, contract, provider, order)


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
        self._contracts: dict[str, TypedContract] = {
            name: TypedContract(name, "1", provider_type)
            for name, provider_type in CANONICAL_CONTRACT_TYPES.items()
        }
        self._frozen = False

    @property
    def frozen(self) -> bool:
        return self._frozen

    def contract(self, name: str, version: str, provider_type: type | None = None) -> None:
        """Validate a Plugin's reference to a Chassis-owned Contract.

        Contract declarations are bootstrapped by the Chassis; discovery code
        cannot add a new name or replace its type.
        """
        if self._frozen:
            raise RuntimeError("Plugin catalog is frozen")
        try:
            existing = self._contracts[name]
        except KeyError as error:
            raise ValueError(f"unknown Host Contract {name!r}") from error
        if existing.version != version or (
            provider_type is not None and provider_type is not existing.provider_type
        ):
            raise ValueError(f"Host Contract {name!r} has conflicting declarations")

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
            name=name,
            plugin=descriptor.plugin,
            version=descriptor.version,
            scope=descriptor.scope,
            config=normalized,
            criticality=raw.get("criticality", "required"),
            provides=descriptor.provides,
            manifest=descriptor.manifest(),
        )

    def bind(
        self,
        activation: PluginActivation,
        contract: str,
        context: object,
    ) -> PluginBinding:
        """Build and type-check one provider, then detach it from the Catalog."""

        if not self._frozen:
            raise RuntimeError("Plugin catalog must be frozen before provider creation")
        if contract not in activation.provides:
            raise ValueError(
                f"Activation {activation.name!r} does not provide Host Contract {contract!r}"
            )
        descriptor = self.resolve(activation.plugin)
        if descriptor.version != activation.version:
            raise ValueError(
                f"Activation {activation.name!r} version no longer matches its Plugin descriptor"
            )
        model = TypeAdapter(descriptor.config_schema).validate_python(
            copy_value(activation.config, frozen=False),
            context={"normalized_duration_ns": True},
        )
        provider = descriptor.factory(model, context)
        contract_type = self._contracts[contract].provider_type
        if contract_type is not None and not _accepts_contract(provider, contract_type):
            raise TypeError(
                f"Plugin {activation.plugin!r} factory returned {type(provider).__name__}, "
                f"not the typed {contract!r} Host Contract"
            )
        logger.info(
            "plugin_bound activation=%s plugin=%s contract=%s provider=%s",
            activation.name,
            activation.plugin,
            contract,
            type(provider).__name__,
        )
        return PluginBinding(activation, contract, provider)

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
        bound_contracts = {item.contract for item in bindings}
        unbound = {
            contract
            for activation in activations
            for contract in activation.provides
            if contract not in bound_contracts
        }
        if unbound:
            raise ValueError(
                f"Plugin Activation provides unbound Host Contract(s): {sorted(unbound)!r}"
            )
        return tuple(bindings)

    def installed(self) -> tuple[dict[str, object], ...]:
        return tuple(
            descriptor.manifest()
            for descriptor in sorted(self._descriptors.values(), key=lambda item: item.plugin)
        )

def _factory_identity(factory: object) -> str:
    value = factory if isinstance(factory, type) or hasattr(factory, "__name__") else type(factory)
    return f"{value.__module__}.{value.__qualname__}"


def _accepts_contract(provider: object, contract_type: type) -> bool:
    """Validate concrete types while allowing structural Host Contract protocols."""

    if contract_type is object:
        return True
    try:
        return isinstance(provider, contract_type)
    except TypeError:
        # A structural contract must opt into runtime checks explicitly. Never
        # turn a failed type check into an arbitrary non-None acceptance.
        return False


_FROZEN_CATALOG: IndependentPluginCatalog | None = None
_FROZEN_CATALOG_DISCOVERY: object | None = None


def frozen_catalog() -> IndependentPluginCatalog:
    """Bootstrap Plugin discovery once for the lifetime of this process."""
    global _FROZEN_CATALOG, _FROZEN_CATALOG_DISCOVERY
    discovery = IndependentPluginCatalog.discover_entry_points
    if _FROZEN_CATALOG is None or _FROZEN_CATALOG_DISCOVERY is not discovery:
        catalog = IndependentPluginCatalog()
        catalog.discover_entry_points()
        catalog.freeze()
        logger.info("plugin_catalog_ready plugins=%d", len(catalog._descriptors))
        _FROZEN_CATALOG = catalog
        _FROZEN_CATALOG_DISCOVERY = discovery
    return _FROZEN_CATALOG
