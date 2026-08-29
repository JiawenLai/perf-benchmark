"""humaneval Dataset Plugin."""

from __future__ import annotations

from perf_benchmark.plugins.dataset.contract import MappedRecipeDatasetPlugin

from .recipe import RECIPE


class HumanevalDatasetPlugin(MappedRecipeDatasetPlugin):
    profile = "humaneval"

    @property
    def recipe(self):
        return RECIPE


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
