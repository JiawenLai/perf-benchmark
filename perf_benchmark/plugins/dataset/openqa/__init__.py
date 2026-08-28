"""openqa Dataset Plugin."""

from __future__ import annotations

from perf_benchmark.datasets.recipes.catalog import DATASET_RECIPES
from perf_benchmark.plugins.dataset.base import MappedRecipeDatasetPlugin


class OpenqaDatasetPlugin(MappedRecipeDatasetPlugin):
    profile = "openqa"

    @property
    def recipe(self):
        return DATASET_RECIPES["openqa"]


PLUGIN = OpenqaDatasetPlugin()
DESCRIPTOR = PLUGIN.descriptor()
PROFILE_DEFINITION = PLUGIN.profile_definition


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = ["OpenqaDatasetPlugin", "DESCRIPTOR", "PLUGIN", "PROFILE_DEFINITION", "register"]
