"""jsonl Loader Plugin."""

from __future__ import annotations

from perf_benchmark.plugins.loader.contract import LoaderPlugin
from perf_benchmark.plugins.loader.jsonl import decode as decode


class JsonlLoaderPlugin(LoaderPlugin):
    name = "jsonl"
    suffixes = frozenset({".jsonl"})


PLUGIN = JsonlLoaderPlugin()
DEFINITION = PLUGIN.definition()

__all__ = ["DEFINITION", "JsonlLoaderPlugin", "PLUGIN", "decode"]
