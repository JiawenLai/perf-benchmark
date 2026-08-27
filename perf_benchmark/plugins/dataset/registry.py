"""Register one Dataset Plugin per built-in Profile (single catalog source).

Profiles that own their plugin package (for example field-map) self-register and are
skipped here so Catalog ``source`` points at the owning package.
"""

from __future__ import annotations

from perf_benchmark.datasets.preparation.profiles import (
    built_in_profile_definitions,
    dataset_plugin_id_for_profile,
)
from perf_benchmark.plugins.catalog import IndependentPluginCatalog
from perf_benchmark.plugins.dataset.common import source_dataset_descriptor

# Dataset Plugins that register their own descriptor + Normalizer package.
SELF_OWNED_PROFILE_NAMES = frozenset(
    {
        "field-map",
        "openai-messages",
        "production-trace",
        "openai-completions",
        "openai-embeddings",
        "openai-rerank",
        "openai-audio",
        "swe",
        "sharegpt-multi",
        "mt-bench",
        "loogle",
        "openai-conversation",
        "alpaca",
        "gsm8k",
        "humaneval",
        "longalpaca",
        "longbench_v1",
        "mbpp",
        "math500",
        "openqa",
        "sharegpt-single",
    }
)


def profile_dataset_descriptors() -> tuple:
    """Descriptors derived from the same ProfileDefinition catalog Chassis loads."""

    return tuple(
        source_dataset_descriptor(
            plugin=dataset_plugin_id_for_profile(definition.name),
            profile=definition.name,
            settings_model=definition.settings_model,
            source=f"{__name__}:{definition.name}",
            version=definition.version if definition.version.isdigit() else "1",
        )
        for definition in built_in_profile_definitions()
        if definition.name not in SELF_OWNED_PROFILE_NAMES
    )


def register(catalog: IndependentPluginCatalog) -> None:
    for descriptor in profile_dataset_descriptors():
        catalog.register(descriptor)


__all__ = ["SELF_OWNED_PROFILE_NAMES", "profile_dataset_descriptors", "register"]
