"""humaneval Dataset Plugin."""

from __future__ import annotations

from perf_benchmark.datasets.recipes.catalog import DATASET_RECIPES
from perf_benchmark.plugins.dataset.base import MappedRecipeDatasetPlugin


class HumanevalDatasetPlugin(MappedRecipeDatasetPlugin):
    profile = "humaneval"

    @property
    def recipe(self):
        return DATASET_RECIPES["humaneval"]


PLUGIN = HumanevalDatasetPlugin()
DESCRIPTOR = PLUGIN.descriptor()
PROFILE_DEFINITION = PLUGIN.profile_definition


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "HumanevalDatasetPlugin",
    "DESCRIPTOR",
    "PLUGIN",
    "PROFILE_DEFINITION",
    "register",
]
