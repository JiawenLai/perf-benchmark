"""Abstract Delivery Plugin: exporter, reporter, or result-sink compile envelope."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from perf_benchmark.plugins.host.catalog import IndependentPluginCatalog, PluginDescriptor
from perf_benchmark.plugins.host.contracts import (
    DefinitionCompileContext,
    ExporterDefinition,
    ReporterDefinition,
    SinkDefinition,
)


class DeliveryPlugin(ABC):
    """Abstract Delivery Plugin: one delivery surface, one package.

    Concrete Plugins declare identity, Activation schema, the Host Contract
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
    def config_schema(self) -> type[BaseModel]:
        """Strict Activation schema for this delivery surface."""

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

    def descriptor(self) -> PluginDescriptor:
        return PluginDescriptor(
            plugin=self.plugin,
            version=self.version,
            scope="execution",
            config_schema=self.config_schema,
            provides=self.provides,
            factory=self,
            source=type(self).__module__,
        )

    def register(self, catalog: IndependentPluginCatalog) -> None:
        catalog.register(self.descriptor())


__all__ = ["DeliveryPlugin"]
