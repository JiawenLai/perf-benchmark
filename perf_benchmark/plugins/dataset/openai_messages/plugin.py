"""openai-messages Dataset Plugin: owns Normalizer and PluginSpec."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from perf_benchmark.corpus import InputKind
from perf_benchmark.plugins.dataset.support import EmptyDatasetSettings
from perf_benchmark.plugins.host.contracts import DatasetCapabilities
from perf_benchmark.plugins.dataset.contract import SourceDatasetPlugin
from perf_benchmark.plugins.dataset.openai_messages.normalizer import (
    OpenAIMessagesRecordNormalizer,
)


class OpenAIMessagesDatasetPlugin(SourceDatasetPlugin):
    plugin = "openai-messages-dataset"
    version = "2"
    settings_model = EmptyDatasetSettings
    capabilities = DatasetCapabilities(
        input_kinds=(InputKind.CHAT,),
        unit_kinds=("independent", "session"),
        media_kinds=("image", "audio", "video"),
    )

    def create_normalizer(self, settings: Mapping[str, Any]) -> OpenAIMessagesRecordNormalizer:
        return OpenAIMessagesRecordNormalizer(settings)


PLUGIN = OpenAIMessagesDatasetPlugin()
SPEC = PLUGIN.spec()


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "SPEC",
    "OpenAIMessagesDatasetPlugin",
    "OpenAIMessagesRecordNormalizer",
    "PLUGIN",
    "register",
]
