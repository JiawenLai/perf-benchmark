"""sharegpt-single Dataset Plugin."""

from __future__ import annotations

from perf_benchmark.plugins.dataset.contract import MappedRecipeDatasetPlugin

from .recipe import RECIPE


class SharegptSingleDatasetPlugin(MappedRecipeDatasetPlugin):
    profile = "sharegpt-single"

    @property
    def recipe(self):
        return RECIPE


PLUGIN = SharegptSingleDatasetPlugin()
SPEC = PLUGIN.spec()
PROFILE_DEFINITION = PLUGIN.profile_definition


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "SharegptSingleDatasetPlugin",
    "SPEC",
    "PLUGIN",
    "PROFILE_DEFINITION",
    "register",
]
