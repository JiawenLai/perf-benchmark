"""parquet Loader Plugin."""

from __future__ import annotations

from perf_benchmark.datasets.preparation.loaders.contract import (
    LoaderContext,
    LoaderDefinition,
    LoaderHandler,
)
from perf_benchmark.plugins.loader import common as loader_common
from perf_benchmark.plugins.loader.parquet import decode as decode


def _factory(context: LoaderContext) -> LoaderHandler:
    return loader_common.BoundPhysicalLoader(
        context, name="parquet", format="parquet", provider=None
    )


DEFINITION = LoaderDefinition(
    name="parquet",
    version="1",
    suffixes=frozenset({".parquet"}),
    schemes=frozenset(),
    unprefixed_hub=False,
    factory=_factory,
)

__all__ = ["DEFINITION", "decode"]
