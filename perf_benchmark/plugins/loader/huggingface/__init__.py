"""Hugging Face Hub Loader Plugin."""

from __future__ import annotations

from perf_benchmark.datasets.preparation.loaders.contract import (
    LoaderContext,
    LoaderDefinition,
    LoaderHandler,
)
from perf_benchmark.plugins.loader import common as loader_common
from perf_benchmark.plugins.loader.huggingface import decode as decode


def _factory(context: LoaderContext) -> LoaderHandler:
    return loader_common.BoundPhysicalLoader(
        context, name="huggingface", format=None, provider="huggingface"
    )


DEFINITION = LoaderDefinition(
    name="huggingface",
    version="1",
    suffixes=frozenset(),
    schemes=frozenset({"hf", "huggingface"}),
    unprefixed_hub=True,
    factory=_factory,
)

__all__ = ["DEFINITION", "decode"]
