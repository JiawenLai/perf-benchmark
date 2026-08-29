"""Abstract Selection Plugin: eligibility, quota, and deterministic ordering."""

from __future__ import annotations

from abc import ABC, abstractmethod

from pydantic import BaseModel

from perf_benchmark.plugins.host.registry import PluginRegistry, PluginSpec
from perf_benchmark.plugins.host.contracts import DefinitionCompileContext, SelectionCompilation


class SelectionPlugin(ABC):
    """Abstract Selection Plugin: one selection policy, one package.

    Concrete Plugins declare identity, configuration model, and compile that
    schema into Chassis ``SelectionCompilation`` without touching a Dataset source.
    """

    version = "1"

    @property
    @abstractmethod
    def plugin(self) -> str:
        """Canonical Selection Plugin identity."""

    @property
    @abstractmethod
    def config_model(self) -> type[BaseModel]:
        """Strict configuration model for this selection policy."""

    @abstractmethod
    def create(
        self, config: BaseModel, context: DefinitionCompileContext
    ) -> SelectionCompilation:
        """Compile one complete Selection policy."""

    def __call__(
        self, config: BaseModel, context: DefinitionCompileContext
    ) -> SelectionCompilation:
        return self.create(config, context)

    def spec(self) -> PluginSpec:
        return PluginSpec(
            name=self.plugin,
            kind="selection",
            version=self.version,
            config_model=self.config_model,
            factory=self,
            source=type(self).__module__,
        )

    def register(self, registry: PluginRegistry) -> None:
        registry.register(self.spec())


__all__ = ["SelectionPlugin"]
