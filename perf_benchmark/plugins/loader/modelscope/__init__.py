"""ModelScope Hub Loader Plugin."""

from __future__ import annotations

from perf_benchmark.datasets.preparation.loaders.contract import (
    LoaderContext,
    LoaderDefinition,
    LoaderHandler,
)
from perf_benchmark.plugins.loader import common as loader_common
from perf_benchmark.plugins.loader.modelscope import decode as decode


def _factory(context: LoaderContext) -> LoaderHandler:
    return loader_common.BoundPhysicalLoader(
        context, name="modelscope", format=None, provider="modelscope"
    )


DEFINITION = LoaderDefinition(
    name="modelscope",
    version="1",
    suffixes=frozenset(),
    schemes=frozenset({"modelscope"}),
    unprefixed_hub=False,
    factory=_factory,
)

__all__ = ["DEFINITION", "decode"]
