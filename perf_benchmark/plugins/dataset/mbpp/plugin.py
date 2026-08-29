"""mbpp Dataset Plugin."""

from __future__ import annotations

from perf_benchmark.plugins.dataset.contract import MappedRecipeDatasetPlugin

from .recipe import RECIPE


class MbppDatasetPlugin(MappedRecipeDatasetPlugin):
    plugin = "mbpp-dataset"

    @property
    def recipe(self):
        return RECIPE


PLUGIN = MbppDatasetPlugin()
SPEC = PLUGIN.spec()


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = ["MbppDatasetPlugin", "SPEC", "PLUGIN", "register"]
