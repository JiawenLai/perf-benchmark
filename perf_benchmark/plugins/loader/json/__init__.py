"""json Loader Plugin."""

from __future__ import annotations

from perf_benchmark.datasets.preparation.loaders.contract import (
    LoaderContext,
    LoaderDefinition,
    LoaderHandler,
)
from perf_benchmark.plugins.loader import common as loader_common
from perf_benchmark.plugins.loader.json import decode as decode


def _factory(context: LoaderContext) -> LoaderHandler:
    return loader_common.BoundPhysicalLoader(
        context, name="json", format="json", provider=None
    )


DEFINITION = LoaderDefinition(
    name="json",
    version="1",
    suffixes=frozenset({".json"}),
    schemes=frozenset(),
    unprefixed_hub=False,
    factory=_factory,
)

__all__ = ["DEFINITION", "decode"]
