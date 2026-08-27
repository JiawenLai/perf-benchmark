"""xlsx Loader Plugin."""

from __future__ import annotations

from perf_benchmark.datasets.preparation.loaders.contract import (
    LoaderContext,
    LoaderDefinition,
    LoaderHandler,
)
from perf_benchmark.plugins.loader import common as loader_common
from perf_benchmark.plugins.loader.xlsx import decode as decode


def _factory(context: LoaderContext) -> LoaderHandler:
    return loader_common.BoundPhysicalLoader(
        context, name="xlsx", format="xlsx", provider=None
    )


DEFINITION = LoaderDefinition(
    name="xlsx",
    version="1",
    suffixes=frozenset({".xlsx"}),
    schemes=frozenset(),
    unprefixed_hub=False,
    factory=_factory,
)

__all__ = ["DEFINITION", "decode"]
