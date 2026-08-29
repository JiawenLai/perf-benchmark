"""openai-messages Dataset Plugin: owns Normalizer and Activation descriptor."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from perf_benchmark.datasets.preparation import CanonicalInputKind
from perf_benchmark.datasets.preparation.profiles import (
    EmptyProfileSettings,
    ProfileCapabilities,
)
from perf_benchmark.plugins.dataset.contract import SourceDatasetPlugin
from perf_benchmark.plugins.dataset.openai_messages.normalizer import (
    OpenAIMessagesRecordNormalizer,
)


class OpenAIMessagesDatasetPlugin(SourceDatasetPlugin):
    profile = "openai-messages"
    version = "2"
    settings_model = EmptyProfileSettings
    capabilities = ProfileCapabilities(
        input_kinds=(CanonicalInputKind.CHAT,),
        unit_kinds=("independent", "session"),
        media_kinds=("image", "audio", "video"),
    )

    def create_normalizer(self, settings: Mapping[str, Any]) -> OpenAIMessagesRecordNormalizer:
        return OpenAIMessagesRecordNormalizer(settings)


PLUGIN = OpenAIMessagesDatasetPlugin()
DESCRIPTOR = PLUGIN.descriptor()
PROFILE_DEFINITION = PLUGIN.profile_definition


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "DESCRIPTOR",
    "OpenAIMessagesDatasetPlugin",
    "OpenAIMessagesRecordNormalizer",
    "PLUGIN",
    "PROFILE_DEFINITION",
    "register",
]
