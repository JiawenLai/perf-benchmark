"""alpaca Dataset Plugin."""

from __future__ import annotations

from perf_benchmark.plugins.dataset.contract import MappedRecipeDatasetPlugin

from .recipe import RECIPE


class AlpacaDatasetPlugin(MappedRecipeDatasetPlugin):
    plugin = "alpaca-dataset"

    @property
    def recipe(self):
        return RECIPE


PLUGIN = AlpacaDatasetPlugin()
SPEC = PLUGIN.spec()


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = ["AlpacaDatasetPlugin", "SPEC", "PLUGIN", "register"]
