"""alpaca Dataset Plugin."""

from __future__ import annotations

from perf_benchmark.plugins.dataset.contract import MappedRecipeDatasetPlugin

from .recipe import RECIPE


class AlpacaDatasetPlugin(MappedRecipeDatasetPlugin):
    profile = "alpaca"

    @property
    def recipe(self):
        return RECIPE


PLUGIN = AlpacaDatasetPlugin()
SPEC = PLUGIN.spec()
PROFILE_DEFINITION = PLUGIN.profile_definition


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = ["AlpacaDatasetPlugin", "SPEC", "PLUGIN", "PROFILE_DEFINITION", "register"]
