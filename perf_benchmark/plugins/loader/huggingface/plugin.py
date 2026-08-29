"""Hugging Face Hub Loader Plugin."""

from __future__ import annotations

from perf_benchmark.plugins.loader.contract import LoaderPlugin
from perf_benchmark.plugins.loader.huggingface import decode as decode


class HuggingFaceLoaderPlugin(LoaderPlugin):
    name = "huggingface"
    schemes = frozenset({"hf", "huggingface"})
    unprefixed_hub = True


PLUGIN = HuggingFaceLoaderPlugin()
DEFINITION = PLUGIN.definition()

__all__ = ["DEFINITION", "HuggingFaceLoaderPlugin", "PLUGIN", "decode"]
