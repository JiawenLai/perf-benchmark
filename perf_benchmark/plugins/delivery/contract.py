"""Abstract Delivery Plugin: exporter, reporter, or result-sink compile envelope."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from perf_benchmark.plugins.host.registry import PluginRegistry, PluginSpec
from perf_benchmark.plugins.host.contracts import (
    DefinitionCompileContext,
    ExporterDefinition,
    ReporterDefinition,
    SinkDefinition,
)


class DeliveryPlugin(ABC):
    """Abstract Delivery Plugin: one delivery surface, one package.

    Concrete Plugins declare identity, configuration model, the Host Contract
    (``exporter`` / ``reporter`` / ``result-sink``), and the renderer or sink
    builder. The Chassis wraps those callables into the matching contract.
    """

    version = "1"
    trial_renderer: Callable[..., Any] | None = None
    comparison_renderer: Callable[..., Any] | None = None
    renderer: Callable[..., Any] | None = None
    builder: Callable[..., Any] | None = None

    @property
    @abstractmethod
    def plugin(self) -> str:
        """Canonical Delivery Plugin identity (for example ``csv-exporter``)."""

    @property
    @abstractmethod
    def config_model(self) -> type[BaseModel]:
        """Strict configuration model for this delivery surface."""

    @property
    @abstractmethod
    def provides(self) -> tuple[str, ...]:
        """One of ``exporter``, ``reporter``, or ``result-sink``."""

    def create(self, config: BaseModel, _context: DefinitionCompileContext) -> object:
        if self.builder is not None:
            return SinkDefinition(self.builder)
        if self.renderer is not None:
            return ReporterDefinition(self.renderer)
        if self.trial_renderer is not None:
            return ExporterDefinition(self.trial_renderer, self.comparison_renderer)
        return config

    def __call__(self, config: BaseModel, context: DefinitionCompileContext) -> object:
        return self.create(config, context)

    def spec(self) -> PluginSpec:
        return PluginSpec(
            name=self.plugin,
            kind=self.provides[0],
            version=self.version,
            config_model=self.config_model,
            factory=self,
            source=type(self).__module__,
        )

    def register(self, registry: PluginRegistry) -> None:
        registry.register(self.spec())


__all__ = ["DeliveryPlugin"]
