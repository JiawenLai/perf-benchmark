"""OpenAI Messages Dataset Plugin using the strict messages Profile."""

from __future__ import annotations

from typing import Literal

from perf_benchmark.config.models import DatasetConfig
from perf_benchmark.plugin_catalog import IndependentPluginCatalog, PluginDescriptor
from perf_benchmark.plugins.contracts import DefinitionCompileContext
from perf_benchmark.plugins.dataset.common import DatasetPluginConfig, dataset_config, validate_profile


class OpenAIMessagesDatasetPluginConfig(DatasetPluginConfig):
    """Strict OpenAI Messages source configuration."""

    profile: Literal["openai-messages"] = "openai-messages"


class OpenAIMessagesDatasetPluginFactory:
    """Compile and validate the bounded OpenAI Messages Dataset contract."""

    def __call__(
        self,
        config: OpenAIMessagesDatasetPluginConfig,
        context: DefinitionCompileContext,
    ) -> DatasetConfig:
        validate_profile(config, expected="openai-messages")
        return dataset_config(config, context)


DESCRIPTOR = PluginDescriptor(
    plugin="builtin/openai-messages-dataset",
    version="1",
    scope="run",
    config_schema=OpenAIMessagesDatasetPluginConfig,
    provides=("dataset",),
    factory=OpenAIMessagesDatasetPluginFactory(),
    source=__name__,
)


def register(catalog: IndependentPluginCatalog) -> None:
    catalog.register(DESCRIPTOR)


__all__ = [
    "DESCRIPTOR",
    "OpenAIMessagesDatasetPluginConfig",
    "OpenAIMessagesDatasetPluginFactory",
    "register",
]
