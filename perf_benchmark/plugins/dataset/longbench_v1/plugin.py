"""longbench_v1 Dataset Plugin."""

from __future__ import annotations

from perf_benchmark.plugins.dataset.contract import MappedRecipeDatasetPlugin

from .recipe import RECIPE


class LongbenchV1DatasetPlugin(MappedRecipeDatasetPlugin):
    profile = "longbench_v1"

    @property
    def recipe(self):
        return RECIPE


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
