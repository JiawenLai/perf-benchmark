"""Abstract Selection Plugin: eligibility, quota, and deterministic ordering."""

from __future__ import annotations

from abc import ABC, abstractmethod

from pydantic import BaseModel

from perf_benchmark.plugins.host.catalog import IndependentPluginCatalog, PluginDescriptor
from perf_benchmark.plugins.host.contracts import DefinitionCompileContext, SelectionCompilation


class SelectionPlugin(ABC):
    """Abstract Selection Plugin: one selection policy, one package.

    Concrete Plugins declare identity, Activation schema, and compile that
    schema into Chassis ``SelectionCompilation`` without touching a Dataset source.
    """

    version = "1"

    @property
    @abstractmethod
    def plugin(self) -> str:
        """Canonical Selection Plugin identity."""

    @property
    @abstractmethod
    def config_schema(self) -> type[BaseModel]:
        """Strict Activation schema for this selection policy."""

    @abstractmethod
    def create(
        self, config: BaseModel, context: DefinitionCompileContext
    ) -> SelectionCompilation:
        """Compile one complete Selection policy."""

    def __call__(
        self, config: BaseModel, context: DefinitionCompileContext
    ) -> SelectionCompilation:
        return self.create(config, context)

    def descriptor(self) -> PluginDescriptor:
        return PluginDescriptor(
            plugin=self.plugin,
            version=self.version,
            scope="run",
            config_schema=self.config_schema,
            provides=("selection",),
            factory=self,
            source=type(self).__module__,
        )

    def register(self, catalog: IndependentPluginCatalog) -> None:
        catalog.register(self.descriptor())


__all__ = ["SelectionPlugin"]
