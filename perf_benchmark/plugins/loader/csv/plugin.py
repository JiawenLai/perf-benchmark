"""csv Loader Plugin."""

from __future__ import annotations

from perf_benchmark.plugins.loader.contract import LoaderPlugin
from perf_benchmark.plugins.loader.csv import decode as decode


class CsvLoaderPlugin(LoaderPlugin):
    name = "csv"
    suffixes = frozenset({".csv"})


PLUGIN = CsvLoaderPlugin()
DEFINITION = PLUGIN.definition()

__all__ = ["DEFINITION", "CsvLoaderPlugin", "PLUGIN", "decode"]
