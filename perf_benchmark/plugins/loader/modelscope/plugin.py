"""ModelScope Hub Loader Plugin."""

from __future__ import annotations

from perf_benchmark.plugins.loader.contract import LoaderPlugin
from perf_benchmark.plugins.loader.modelscope import decode as decode


class ModelScopeLoaderPlugin(LoaderPlugin):
    name = "modelscope"
    schemes = frozenset({"modelscope"})


PLUGIN = ModelScopeLoaderPlugin()
DEFINITION = PLUGIN.definition()

__all__ = ["DEFINITION", "ModelScopeLoaderPlugin", "PLUGIN", "decode"]
