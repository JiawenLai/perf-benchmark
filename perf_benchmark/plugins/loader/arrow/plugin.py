"""arrow Loader Plugin."""

from __future__ import annotations

from perf_benchmark.plugins.loader.contract import LoaderPlugin
from perf_benchmark.plugins.loader.arrow import decode as decode


class ArrowLoaderPlugin(LoaderPlugin):
    name = "arrow"
    suffixes = frozenset({".arrow"})


PLUGIN = ArrowLoaderPlugin()
DEFINITION = PLUGIN.definition()

__all__ = ["ArrowLoaderPlugin", "DEFINITION", "PLUGIN", "decode"]
