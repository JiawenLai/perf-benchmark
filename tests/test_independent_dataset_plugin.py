"""independent Dataset Plugins own one package per dataset identity."""

from __future__ import annotations

import inspect

from perf_benchmark.datasets.preparation.profiles import (
    built_in_profile_definitions,
    dataset_plugin_id_for_profile,
)
from perf_benchmark.plugins import register
from perf_benchmark.plugins.catalog import IndependentPluginCatalog


_INDEPENDENT_PROFILES = (
    "openai-completions",
    "openai-embeddings",
    "openai-rerank",
    "openai-audio",
)


def _package(name: str) -> str:
    return f"perf_benchmark.plugins.dataset.{name.replace('-', '_')}"


def test_independent_normalizers_live_in_dataset_plugin_package() -> None:
    for name in _INDEPENDENT_PROFILES:
        definition = next(
            item for item in built_in_profile_definitions() if item.name == name
        )
        module = inspect.getmodule(definition.factory)
        assert module is not None
        assert module.__name__.startswith(_package(name)), name


def test_independent_dataset_catalog_sources_are_plugin_package() -> None:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    for name in _INDEPENDENT_PROFILES:
        plugin = dataset_plugin_id_for_profile(name)
        source = next(
            item["source"] for item in catalog.installed() if item["plugin"] == plugin
        )
        assert source.startswith(_package(name)), plugin
