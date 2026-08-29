"""math500 Dataset Plugin."""

from __future__ import annotations

from perf_benchmark.plugins.dataset.contract import MappedRecipeDatasetPlugin

from .recipe import RECIPE


class Math500DatasetPlugin(MappedRecipeDatasetPlugin):
    profile = "math500"

    @property
    def recipe(self):
        return RECIPE


PLUGIN = Math500DatasetPlugin()
SPEC = PLUGIN.spec()
PROFILE_DEFINITION = PLUGIN.profile_definition


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = ["Math500DatasetPlugin", "SPEC", "PLUGIN", "PROFILE_DEFINITION", "register"]
