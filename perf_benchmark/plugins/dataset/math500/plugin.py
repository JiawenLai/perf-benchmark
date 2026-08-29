"""math500 Dataset Plugin."""

from __future__ import annotations

from perf_benchmark.plugins.dataset.contract import MappedRecipeDatasetPlugin

from .recipe import RECIPE


class Math500DatasetPlugin(MappedRecipeDatasetPlugin):
    plugin = "math500-dataset"

    @property
    def recipe(self):
        return RECIPE


PLUGIN = Math500DatasetPlugin()
SPEC = PLUGIN.spec()


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = ["Math500DatasetPlugin", "SPEC", "PLUGIN", "register"]
