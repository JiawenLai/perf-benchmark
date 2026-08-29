"""Abstract Workload Plugin: load-shape identity and trial compilation."""

from __future__ import annotations

from abc import ABC, abstractmethod

from pydantic import BaseModel

from perf_benchmark.plugins.host.registry import PluginRegistry, PluginSpec
from perf_benchmark.plugins.host.contracts import DefinitionCompileContext, WorkloadCompilation


class WorkloadPlugin(ABC):
    """Abstract Workload Plugin: one load shape, one package.

    Concrete Plugins declare identity, configuration model, and compile that
    schema into Chassis ``WorkloadCompilation`` (planner + private components).
    """

    version = "1"

    @property
    @abstractmethod
    def plugin(self) -> str:
        """Canonical Workload Plugin identity (for example ``fixed-concurrency``)."""

    @property
    @abstractmethod
    def config_model(self) -> type[BaseModel]:
        """Strict configuration model for this load shape."""

    @abstractmethod
    def create(
        self, config: BaseModel, context: DefinitionCompileContext
    ) -> WorkloadCompilation:
        """Compile one complete workload capability for the Chassis."""

    def __call__(
        self, config: BaseModel, context: DefinitionCompileContext
    ) -> WorkloadCompilation:
        return self.create(config, context)

    def spec(self) -> PluginSpec:
        return PluginSpec(
            name=self.plugin,
            kind="workload",
            version=self.version,
            config_model=self.config_model,
            factory=self,
            source=type(self).__module__,
        )

    def register(self, registry: PluginRegistry) -> None:
        registry.register(self.spec())


__all__ = ["WorkloadPlugin"]
