"""Independent-input Dataset Plugins: completions / embeddings / rerank / audio."""

from __future__ import annotations

from perf_benchmark.plugins.catalog import IndependentPluginCatalog
from perf_benchmark.plugins.dataset.common import source_dataset_descriptor
from perf_benchmark.plugins.dataset.independent.normalizers import (
    INDEPENDENT_PROFILE_DEFINITIONS,
    OPENAI_AUDIO_PROFILE,
    OPENAI_COMPLETIONS_PROFILE,
    OPENAI_EMBEDDINGS_PROFILE,
    OPENAI_RERANK_PROFILE,
)


PROFILE_DEFINITIONS = INDEPENDENT_PROFILE_DEFINITIONS

DESCRIPTORS = tuple(
    source_dataset_descriptor(
        plugin=f"{definition.name}-dataset",
        profile=definition.name,
        settings_model=definition.settings_model,
        source=__name__,
        version=definition.version if definition.version.isdigit() else "1",
    )
    for definition in PROFILE_DEFINITIONS
)


def register(catalog: IndependentPluginCatalog) -> None:
    for descriptor in DESCRIPTORS:
        catalog.register(descriptor)


__all__ = [
    "DESCRIPTORS",
    "INDEPENDENT_PROFILE_DEFINITIONS",
    "OPENAI_AUDIO_PROFILE",
    "OPENAI_COMPLETIONS_PROFILE",
    "OPENAI_EMBEDDINGS_PROFILE",
    "OPENAI_RERANK_PROFILE",
    "PROFILE_DEFINITIONS",
    "register",
]
