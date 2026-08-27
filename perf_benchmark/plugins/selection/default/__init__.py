"""Deterministic Selection Plugin."""

from __future__ import annotations

from pydantic import ConfigDict

from perf_benchmark.datasets.selection_config import SelectionConfigModel
from perf_benchmark.plugins.catalog import IndependentPluginCatalog, PluginDescriptor
from perf_benchmark.plugins.contracts import SelectionCompilation
from perf_benchmark.plugins.contracts import DefinitionCompileContext
from perf_benchmark.plugins.selection.default import strategy


class SelectionPluginConfig(SelectionConfigModel):
    """Strict eligibility, quota, and deterministic ordering configuration."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class SelectionPluginFactory:
    """Compile one complete Selection policy without touching a Dataset source."""

    def __call__(
        self,
        config: SelectionPluginConfig,
        _context: DefinitionCompileContext,
    ) -> SelectionCompilation:
        return SelectionCompilation(config=SelectionConfigModel.model_validate(config))


DESCRIPTOR = PluginDescriptor(
    plugin="selection",
    version="1",
    scope="run",
    config_schema=SelectionPluginConfig,
    provides=("selection",),
    factory=SelectionPluginFactory(),
    source=__name__,
)


def register(catalog: IndependentPluginCatalog) -> None:
    catalog.register(DESCRIPTOR)


__all__ = [
    "DESCRIPTOR",
    "SelectionPluginConfig",
    "SelectionPluginFactory",
    "register",
    "strategy",
]
