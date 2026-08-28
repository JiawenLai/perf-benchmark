"""Deterministic Selection Plugin."""

from __future__ import annotations

from pydantic import ConfigDict

from perf_benchmark.datasets.selection_config import SelectionConfigModel
from perf_benchmark.plugins.contracts import SelectionCompilation
from perf_benchmark.plugins.contracts import DefinitionCompileContext
from perf_benchmark.plugins.selection.base import SelectionPlugin
from perf_benchmark.plugins.selection.default import strategy


class SelectionPluginConfig(SelectionConfigModel):
    """Strict eligibility, quota, and deterministic ordering configuration."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class DefaultSelectionPlugin(SelectionPlugin):
    plugin = "selection"
    config_schema = SelectionPluginConfig

    def create(
        self,
        config: SelectionPluginConfig,
        _context: DefinitionCompileContext,
    ) -> SelectionCompilation:
        return SelectionCompilation(config=SelectionConfigModel.model_validate(config))


PLUGIN = DefaultSelectionPlugin()
DESCRIPTOR = PLUGIN.descriptor()
SelectionPluginFactory = DefaultSelectionPlugin


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "DESCRIPTOR",
    "DefaultSelectionPlugin",
    "PLUGIN",
    "SelectionPluginConfig",
    "SelectionPluginFactory",
    "register",
    "strategy",
]
