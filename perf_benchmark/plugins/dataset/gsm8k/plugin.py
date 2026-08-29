"""gsm8k Dataset Plugin."""

from __future__ import annotations

from perf_benchmark.plugins.dataset.contract import MappedRecipeDatasetPlugin

from .recipe import RECIPE


class Gsm8kDatasetPlugin(MappedRecipeDatasetPlugin):
    profile = "gsm8k"

    @property
    def recipe(self):
        return RECIPE


PLUGIN = Gsm8kDatasetPlugin()
DESCRIPTOR = PLUGIN.descriptor()
PROFILE_DEFINITION = PLUGIN.profile_definition


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = ["Gsm8kDatasetPlugin", "DESCRIPTOR", "PLUGIN", "PROFILE_DEFINITION", "register"]
