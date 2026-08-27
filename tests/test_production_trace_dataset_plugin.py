"""production-trace Dataset Plugin owns Normalizer (TDD seam)."""

from __future__ import annotations

import inspect

from perf_benchmark.datasets.preparation.profiles import built_in_profile_definitions
from perf_benchmark.plugins import register
from perf_benchmark.plugins.catalog import IndependentPluginCatalog


def test_production_trace_normalizer_lives_in_dataset_plugin_package() -> None:
    definition = next(
        item for item in built_in_profile_definitions() if item.name == "production-trace"
    )
    module = inspect.getmodule(definition.factory)
    assert module is not None
    assert module.__name__.startswith(
        "perf_benchmark.plugins.dataset.production_trace"
    )


def test_production_trace_dataset_catalog_source_is_plugin_package() -> None:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    source = next(
        item["source"]
        for item in catalog.installed()
        if item["plugin"] == "production-trace-dataset"
    )
    assert source.startswith("perf_benchmark.plugins.dataset.production_trace")
