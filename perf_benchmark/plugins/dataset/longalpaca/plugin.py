"""longalpaca Dataset Plugin."""

from __future__ import annotations

from perf_benchmark.plugins.dataset.contract import MappedRecipeDatasetPlugin

from .recipe import RECIPE


class LongalpacaDatasetPlugin(MappedRecipeDatasetPlugin):
    plugin = "longalpaca-dataset"

    @property
    def recipe(self):
        return RECIPE


PLUGIN = LongalpacaDatasetPlugin()
SPEC = PLUGIN.spec()


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "LongalpacaDatasetPlugin",
    "SPEC",
    "PLUGIN",
    "register",
]
