"""jsonl Loader Plugin."""

from __future__ import annotations

from perf_benchmark.datasets.preparation.loaders.contract import (
    LoaderContext,
    LoaderDefinition,
    LoaderHandler,
)
from perf_benchmark.plugins.loader import common as loader_common
from perf_benchmark.plugins.loader.jsonl import decode as decode


def _factory(context: LoaderContext) -> LoaderHandler:
    return loader_common.BoundPhysicalLoader(
        context, name="jsonl", format="jsonl", provider=None
    )


DEFINITION = LoaderDefinition(
    name="jsonl",
    version="1",
    suffixes=frozenset({".jsonl"}),
    schemes=frozenset(),
    unprefixed_hub=False,
    factory=_factory,
)

__all__ = ["DEFINITION", "decode"]
