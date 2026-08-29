"""sharegpt-single Dataset Plugin."""

from __future__ import annotations

from perf_benchmark.plugins.dataset.contract import MappedRecipeDatasetPlugin

from .recipe import RECIPE


class SharegptSingleDatasetPlugin(MappedRecipeDatasetPlugin):
    plugin = "sharegpt-single-dataset"

    @property
    def recipe(self):
        return RECIPE


PLUGIN = SharegptSingleDatasetPlugin()
SPEC = PLUGIN.spec()


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "SharegptSingleDatasetPlugin",
    "SPEC",
    "PLUGIN",
    "register",
]
