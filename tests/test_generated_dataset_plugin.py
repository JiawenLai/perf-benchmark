"""generated Dataset Plugin owns generation entrypoints (TDD seam)."""

from __future__ import annotations

import inspect

from perf_benchmark.plugins import register
from perf_benchmark.plugins.catalog import IndependentPluginCatalog


def test_generation_entrypoints_live_in_dataset_plugin_package() -> None:
    from perf_benchmark.datasets.preparation import generation as chassis_generation

    for name in (
        "generate_tokenizer_random_records",
        "generate_text_token_records",
        "generate_empirical_records",
    ):
        fn = getattr(chassis_generation, name)
        module = inspect.getmodule(fn)
        assert module is not None, name
        assert module.__name__.startswith(
            "perf_benchmark.plugins.dataset.generated"
        ), (name, module.__name__)


def test_generated_dataset_catalog_source_is_plugin_package() -> None:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    source = next(
        item["source"]
        for item in catalog.installed()
        if item["plugin"] == "generated-dataset"
    )
    assert source.startswith("perf_benchmark.plugins.dataset.generated")
