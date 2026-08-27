"""conversation Dataset Plugins own Normalizers (TDD seam)."""

from __future__ import annotations

import inspect

from perf_benchmark.datasets.preparation.profiles import built_in_profile_definitions
from perf_benchmark.plugins import register
from perf_benchmark.plugins.catalog import IndependentPluginCatalog


_CONVERSATION_PROFILES = (
    "sharegpt-multi",
    "mt-bench",
    "loogle",
    "openai-conversation",
)


def test_conversation_normalizers_live_in_dataset_plugin_package() -> None:
    for name in _CONVERSATION_PROFILES:
        definition = next(
            item for item in built_in_profile_definitions() if item.name == name
        )
        module = inspect.getmodule(definition.factory)
        assert module is not None
        assert module.__name__.startswith(
            "perf_benchmark.plugins.dataset.conversation"
        ), name


def test_conversation_dataset_catalog_sources_are_plugin_package() -> None:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    for name in _CONVERSATION_PROFILES:
        from perf_benchmark.datasets.preparation.profiles import (
            dataset_plugin_id_for_profile,
        )

        plugin = dataset_plugin_id_for_profile(name)
        source = next(
            item["source"] for item in catalog.installed() if item["plugin"] == plugin
        )
        assert source.startswith(
            "perf_benchmark.plugins.dataset.conversation"
        ), plugin
