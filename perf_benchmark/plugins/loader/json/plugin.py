"""json Loader Plugin."""

from __future__ import annotations

from perf_benchmark.plugins.loader.contract import LoaderPlugin
from perf_benchmark.plugins.loader.json import decode as decode


class JsonLoaderPlugin(LoaderPlugin):
    name = "json"
    suffixes = frozenset({".json"})


PLUGIN = JsonLoaderPlugin()
DEFINITION = PLUGIN.definition()

__all__ = ["DEFINITION", "JsonLoaderPlugin", "PLUGIN", "decode"]
