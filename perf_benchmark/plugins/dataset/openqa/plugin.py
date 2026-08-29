"""openqa Dataset Plugin."""

from __future__ import annotations

from perf_benchmark.plugins.dataset.contract import MappedRecipeDatasetPlugin

from .recipe import RECIPE


class OpenqaDatasetPlugin(MappedRecipeDatasetPlugin):
    plugin = "openqa-dataset"

    @property
    def recipe(self):
        return RECIPE


PLUGIN = OpenqaDatasetPlugin()
SPEC = PLUGIN.spec()


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = ["OpenqaDatasetPlugin", "SPEC", "PLUGIN", "register"]
