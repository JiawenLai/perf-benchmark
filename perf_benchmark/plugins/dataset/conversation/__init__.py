"""Conversation-family Dataset Plugins: sharegpt-multi / mt-bench / loogle / openai-conversation."""

from __future__ import annotations

from perf_benchmark.datasets.preparation.profiles import dataset_plugin_id_for_profile
from perf_benchmark.plugins.catalog import IndependentPluginCatalog
from perf_benchmark.plugins.dataset.common import source_dataset_descriptor
from perf_benchmark.plugins.dataset.conversation.normalizers import (
    CONVERSATION_PROFILE_DEFINITIONS,
    CONVERSATION_PROFILE_NAMES,
    ConversationProfileNormalizer,
)


PROFILE_DEFINITIONS = CONVERSATION_PROFILE_DEFINITIONS

DESCRIPTORS = tuple(
    source_dataset_descriptor(
        plugin=dataset_plugin_id_for_profile(definition.name),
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
    "CONVERSATION_PROFILE_DEFINITIONS",
    "CONVERSATION_PROFILE_NAMES",
    "ConversationProfileNormalizer",
    "DESCRIPTORS",
    "PROFILE_DEFINITIONS",
    "register",
]
