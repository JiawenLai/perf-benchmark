"""longbench_v1 Dataset Plugin."""

from __future__ import annotations

from perf_benchmark.plugins.dataset.contract import MappedRecipeDatasetPlugin

from .recipe import RECIPE


class LongbenchV1DatasetPlugin(MappedRecipeDatasetPlugin):
    plugin = "longbench_v1-dataset"

    @property
    def recipe(self):
        return RECIPE


PLUGIN = LongbenchV1DatasetPlugin()
SPEC = PLUGIN.spec()


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "LongbenchV1DatasetPlugin",
    "SPEC",
    "PLUGIN",
    "register",
]
