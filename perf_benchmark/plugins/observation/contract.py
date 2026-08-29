"""Abstract Observation Plugin: telemetry sink or analyzer compile envelope."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from perf_benchmark.plugins.host.registry import PluginRegistry, PluginSpec
from perf_benchmark.plugins.host.contracts import (
    AnalyzerDefinition,
    DefinitionCompileContext,
    TelemetryDefinition,
)


class ObservationPlugin(ABC):
    """Abstract Observation Plugin: one observation surface, one package.

    Concrete Plugins declare identity, configuration model, the Host Contract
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
    def config_model(self) -> type[BaseModel]:
        """Strict configuration model for this observation surface."""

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


__all__ = ["ObservationPlugin"]
