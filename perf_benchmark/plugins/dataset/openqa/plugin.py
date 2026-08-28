"""openqa Dataset Plugin."""

from __future__ import annotations

from perf_benchmark.plugins.dataset.contract import MappedRecipeDatasetPlugin

from .recipe import RECIPE


class OpenqaDatasetPlugin(MappedRecipeDatasetPlugin):
    profile = "openqa"

    @property
    def recipe(self):
        return RECIPE


PLUGIN = OpenqaDatasetPlugin()
DESCRIPTOR = PLUGIN.descriptor()
PROFILE_DEFINITION = PLUGIN.profile_definition


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = ["OpenqaDatasetPlugin", "DESCRIPTOR", "PLUGIN", "PROFILE_DEFINITION", "register"]
