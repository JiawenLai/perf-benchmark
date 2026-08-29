"""parquet Loader Plugin."""

from __future__ import annotations

from perf_benchmark.plugins.loader.contract import LoaderPlugin
from perf_benchmark.plugins.loader.parquet import decode as decode


class ParquetLoaderPlugin(LoaderPlugin):
    name = "parquet"
    suffixes = frozenset({".parquet"})


PLUGIN = ParquetLoaderPlugin()
DEFINITION = PLUGIN.definition()

__all__ = ["DEFINITION", "PLUGIN", "ParquetLoaderPlugin", "decode"]
