"""openai-messages Dataset Plugin: owns Normalizer and Activation descriptor."""

from __future__ import annotations

from perf_benchmark.datasets.preparation import CanonicalInputKind
from perf_benchmark.datasets.preparation.profiles import (
    EmptyProfileSettings,
    ProfileCapabilities,
    ProfileDefinition,
)
from perf_benchmark.plugins.catalog import IndependentPluginCatalog
from perf_benchmark.plugins.dataset.common import source_dataset_descriptor
from perf_benchmark.plugins.dataset.openai_messages.normalizer import (
    OpenAIMessagesRecordNormalizer,
)


PROFILE_DEFINITION = ProfileDefinition(
    name="openai-messages",
    version="2",
    capabilities=ProfileCapabilities(
        input_kinds=(CanonicalInputKind.CHAT,),
        unit_kinds=("independent", "session"),
        media_kinds=("image", "audio", "video"),
    ),
    factory=OpenAIMessagesRecordNormalizer,
    settings_model=EmptyProfileSettings,
)

DESCRIPTOR = source_dataset_descriptor(
    plugin="openai-messages-dataset",
    profile="openai-messages",
    settings_model=EmptyProfileSettings,
    source=__name__,
    version="2",
)


def register(catalog: IndependentPluginCatalog) -> None:
    catalog.register(DESCRIPTOR)


__all__ = [
    "DESCRIPTOR",
    "OpenAIMessagesRecordNormalizer",
    "PROFILE_DEFINITION",
    "register",
]
