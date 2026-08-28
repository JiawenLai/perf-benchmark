"""longbench_v1 Dataset Plugin."""

from __future__ import annotations

from perf_benchmark.datasets.recipes.catalog import DATASET_RECIPES
from perf_benchmark.plugins.dataset.base import MappedRecipeDatasetPlugin


class LongbenchV1DatasetPlugin(MappedRecipeDatasetPlugin):
    profile = "longbench_v1"

    @property
    def recipe(self):
        return DATASET_RECIPES["longbench_v1"]


PLUGIN = LongbenchV1DatasetPlugin()
DESCRIPTOR = PLUGIN.descriptor()
PROFILE_DEFINITION = PLUGIN.profile_definition


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "LongbenchV1DatasetPlugin",
    "DESCRIPTOR",
    "PLUGIN",
    "PROFILE_DEFINITION",
    "register",
]
