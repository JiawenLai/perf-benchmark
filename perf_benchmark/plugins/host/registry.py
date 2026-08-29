"""Small plugin registration and runtime instance seam.

Plugins register immutable :class:`PluginSpec` values.  The host validates
configuration and creates :class:`PluginInstance` values in one step; running
code never re-opens plugin discovery metadata.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from typing import Any, Mapping

from pydantic import BaseModel, TypeAdapter

from perf_benchmark.core.freeze import copy_value


_LOG = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PluginSpec:
    name: str
    kind: str
    config_model: type[BaseModel] | Any
    factory: object = field(repr=False, compare=False)
    capabilities: Mapping[str, object] = field(default_factory=dict)
    version: str = "1"
    source: str | None = None

    def __post_init__(self) -> None:
        if not self.name or not self.kind or not self.version:
            raise ValueError("plugin name, kind, and version must not be empty")
        if (
            not isinstance(self.config_model, type)
            or not issubclass(self.config_model, BaseModel)
            or self.config_model.model_config.get("extra") != "forbid"
        ):
            raise ValueError(f"plugin {self.name!r} must own a strict Pydantic config model")
        if not callable(self.factory):
            raise TypeError(f"plugin {self.name!r} factory must be callable")
        object.__setattr__(self, "capabilities", copy_value(self.capabilities, frozen=True))

    def manifest(self) -> dict[str, object]:
        factory = self.factory if hasattr(self.factory, "__name__") else type(self.factory)
        return {
            "plugin": self.name,
            "kind": self.kind,
            "version": self.version,
            "capabilities": copy_value(self.capabilities, frozen=False),
            "config_model": self.config_model.__name__,
            "source": self.source,
            "factory": f"{factory.__module__}.{factory.__qualname__}",
        }


@dataclass(frozen=True, slots=True)
class PluginInstance:
    name: str
    plugin: str
    kind: str
    version: str
    config: Mapping[str, object]
    capabilities: Mapping[str, object]
    provider: object = field(repr=False, compare=False)
    criticality: str = "required"
    order: int = 0

    def __post_init__(self) -> None:
        if not self.name or not self.plugin or not self.kind or not self.version:
            raise ValueError("plugin instance identity must not be empty")
        if not self.criticality:
            raise ValueError("plugin criticality must not be empty")
        object.__setattr__(self, "config", copy_value(self.config, frozen=True))
        object.__setattr__(self, "capabilities", copy_value(self.capabilities, frozen=True))

    def with_order(self, order: int) -> "PluginInstance":
        return replace(self, order=order)

    def manifest(self) -> dict[str, object]:
        return {
            "name": self.name,
            "plugin": self.plugin,
            "kind": self.kind,
            "version": self.version,
            "config": copy_value(self.config, frozen=False),
            "capabilities": copy_value(self.capabilities, frozen=False),
            "criticality": self.criticality,
            "order": self.order,
        }

    @classmethod
    def builtin(
        cls,
        *,
        name: str,
        kind: str,
        provider: object,
        config: Mapping[str, object],
        plugin: str | None = None,
        version: str = "1",
        criticality: str = "required",
        capabilities: Mapping[str, object] | None = None,
        order: int = 0,
    ) -> "PluginInstance":
        return cls(
            name=name,
            plugin=plugin or name,
            kind=kind,
            version=version,
            config=config,
            capabilities=capabilities or {},
            provider=provider,
            criticality=criticality,
            order=order,
        )


class PluginRegistry:
    def __init__(self) -> None:
        self._specs: dict[tuple[str, str], PluginSpec] = {}
        self._frozen = False

    @property
    def frozen(self) -> bool:
        return self._frozen

    def register(self, spec: PluginSpec) -> None:
        if self._frozen:
            raise RuntimeError("plugin registry is frozen")
        key = (spec.kind, spec.name)
        if key in self._specs:
            raise ValueError(f"duplicate {spec.kind} plugin: {spec.name!r}")
        self._specs[key] = spec
        _LOG.debug(
            "plugin_registered kind=%s plugin=%s version=%s source=%s",
            spec.kind,
            spec.name,
            spec.version,
            spec.source,
        )

    def resolve(self, kind: str, plugin: str) -> PluginSpec:
        try:
            return self._specs[(kind, plugin)]
        except KeyError as error:
            available = ", ".join(
                name for candidate_kind, name in sorted(self._specs) if candidate_kind == kind
            ) or "<none>"
            raise ValueError(
                f"unknown {kind} plugin {plugin!r}; available: {available}"
            ) from error

    def resolve_plugin(self, plugin: str) -> PluginSpec:
        matches = tuple(spec for spec in self._specs.values() if spec.name == plugin)
        if len(matches) != 1:
            available = ", ".join(sorted({spec.name for spec in self._specs.values()})) or "<none>"
            raise ValueError(f"unknown plugin {plugin!r}; available: {available}")
        return matches[0]

    def create(
        self,
        kind: str,
        plugin: str,
        config: Mapping[str, object],
        *,
        context: object,
        instance_name: str | None = None,
        criticality: str = "required",
    ) -> PluginInstance:
        spec = self.resolve(kind, plugin)
        model = TypeAdapter(spec.config_model).validate_python(dict(config))
        normalized = model.model_dump(mode="json", exclude_none=True)
        provider = spec.factory(model, context)
        instance = PluginInstance(
            name=instance_name or plugin,
            plugin=plugin,
            kind=kind,
            version=spec.version,
            config=normalized,
            capabilities=spec.capabilities,
            provider=provider,
            criticality=criticality,
        )
        _LOG.info(
            "plugin_created kind=%s plugin=%s instance=%s provider=%s",
            kind,
            plugin,
            instance.name,
            type(provider).__name__,
        )
        return instance

    def discover(self, group: str = "perf_benchmark.plugins") -> None:
        if self._frozen:
            raise RuntimeError("plugin registry is frozen")
        from importlib.metadata import entry_points

        points = tuple(entry_points(group=group))
        _LOG.info("plugin_discovery_begin group=%s entry_points=%d", group, len(points))
        for point in sorted(points, key=lambda item: item.name):
            register = point.load()
            if not callable(register):
                raise TypeError(f"plugin entry point {point.name!r} must be callable")
            register(self)
        _LOG.info("plugin_discovery_complete plugins=%d", len(self._specs))

    def all(self, kind: str | None = None) -> tuple[PluginSpec, ...]:
        specs = self._specs.values()
        if kind is not None:
            specs = (spec for spec in specs if spec.kind == kind)
        return tuple(sorted(specs, key=lambda spec: (spec.kind, spec.name)))

    def freeze(self) -> None:
        self._frozen = True
        _LOG.info("plugin_registry_frozen plugins=%d", len(self._specs))


_REGISTRY: PluginRegistry | None = None
_DISCOVERY: object | None = None


def plugin_registry() -> PluginRegistry:
    """Return the process-wide frozen registry used by configuration hosts."""

    global _REGISTRY, _DISCOVERY
    discovery = PluginRegistry.discover
    if _REGISTRY is None or _DISCOVERY is not discovery:
        registry = PluginRegistry()
        registry.discover()
        registry.freeze()
        _REGISTRY = registry
        _DISCOVERY = discovery
    return _REGISTRY


__all__ = ["PluginInstance", "PluginRegistry", "PluginSpec", "plugin_registry"]
