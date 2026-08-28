"""xlsx Loader Plugin."""

from __future__ import annotations

from perf_benchmark.plugins.loader.contract import LoaderPlugin
from perf_benchmark.plugins.loader.xlsx import decode as decode


class XlsxLoaderPlugin(LoaderPlugin):
    name = "xlsx"
    suffixes = frozenset({".xlsx"})


PLUGIN = XlsxLoaderPlugin()
DEFINITION = PLUGIN.definition()

__all__ = ["DEFINITION", "PLUGIN", "XlsxLoaderPlugin", "decode"]
