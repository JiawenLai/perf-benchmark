"""humaneval Dataset Plugin."""

from __future__ import annotations

from perf_benchmark.plugins.dataset.contract import MappedRecipeDatasetPlugin

from .recipe import RECIPE


class HumanevalDatasetPlugin(MappedRecipeDatasetPlugin):
    plugin = "humaneval-dataset"

    @property
    def recipe(self):
        return RECIPE


PLUGIN = HumanevalDatasetPlugin()
SPEC = PLUGIN.spec()


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "HumanevalDatasetPlugin",
    "SPEC",
    "PLUGIN",
    "register",
]
