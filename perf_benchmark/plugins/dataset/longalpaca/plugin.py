"""longalpaca Dataset Plugin."""

from __future__ import annotations

from perf_benchmark.plugins.dataset.contract import MappedRecipeDatasetPlugin

from .recipe import RECIPE


class LongalpacaDatasetPlugin(MappedRecipeDatasetPlugin):
    profile = "longalpaca"

    @property
    def recipe(self):
        return RECIPE


PLUGIN = LongalpacaDatasetPlugin()
SPEC = PLUGIN.spec()
PROFILE_DEFINITION = PLUGIN.profile_definition


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "LongalpacaDatasetPlugin",
    "SPEC",
    "PLUGIN",
    "PROFILE_DEFINITION",
    "register",
]
