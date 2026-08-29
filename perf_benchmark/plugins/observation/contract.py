"""Abstract Observation Plugin: telemetry sink or analyzer compile envelope."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from perf_benchmark.plugins.host.catalog import IndependentPluginCatalog, PluginDescriptor
from perf_benchmark.plugins.host.contracts import (
    AnalyzerDefinition,
    DefinitionCompileContext,
    TelemetryDefinition,
)


class ObservationPlugin(ABC):
    """Abstract Observation Plugin: one observation surface, one package.

    Concrete Plugins declare identity, Activation schema, the Host Contract
    (``telemetry`` or ``analyzer``), and either a sink builder or analyze
    callable. The Chassis wraps that into the matching observation contract.
    """

    version = "1"
    sink: Callable[[BaseModel], Any] | None = None
    analyze: Callable[..., Any] | None = None

    @property
    @abstractmethod
    def plugin(self) -> str:
        """Canonical Observation Plugin identity."""

    @property
    @abstractmethod
    def config_schema(self) -> type[BaseModel]:
        """Strict Activation schema for this observation surface."""

    @property
    @abstractmethod
    def provides(self) -> tuple[str, ...]:
        """``telemetry`` or ``analyzer``."""

    def create(self, config: BaseModel, _context: DefinitionCompileContext) -> object:
        if self.sink is not None:
            return TelemetryDefinition(build_sink=lambda: self.sink(config))
        if self.analyze is not None:
            return AnalyzerDefinition(
                analyze=lambda *args, **kwargs: self.analyze(config, *args, **kwargs)
            )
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


__all__ = ["ObservationPlugin"]
