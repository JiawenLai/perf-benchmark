"""Abstract Workload Plugin: load-shape identity and trial compilation."""

from __future__ import annotations

from abc import ABC, abstractmethod

from pydantic import BaseModel

from perf_benchmark.plugins.host.catalog import IndependentPluginCatalog, PluginDescriptor
from perf_benchmark.plugins.host.contracts import DefinitionCompileContext, WorkloadCompilation


class WorkloadPlugin(ABC):
    """Abstract Workload Plugin: one load shape, one package.

    Concrete Plugins declare identity, Activation schema, and compile that
    schema into Chassis ``WorkloadCompilation`` (planner + private components).
    """

    version = "1"

    @property
    @abstractmethod
    def plugin(self) -> str:
        """Canonical Workload Plugin identity (for example ``fixed-concurrency``)."""

    @property
    @abstractmethod
    def config_schema(self) -> type[BaseModel]:
        """Strict Activation schema for this load shape."""

    @abstractmethod
    def create(
        self, config: BaseModel, context: DefinitionCompileContext
    ) -> WorkloadCompilation:
        """Compile one complete workload capability for the Chassis."""

    def __call__(
        self, config: BaseModel, context: DefinitionCompileContext
    ) -> WorkloadCompilation:
        return self.create(config, context)

    def descriptor(self) -> PluginDescriptor:
        return PluginDescriptor(
            plugin=self.plugin,
            version=self.version,
            scope="run",
            config_schema=self.config_schema,
            provides=("workload",),
            factory=self,
            source=type(self).__module__,
        )

    def register(self, catalog: IndependentPluginCatalog) -> None:
        catalog.register(self.descriptor())


__all__ = ["WorkloadPlugin"]
