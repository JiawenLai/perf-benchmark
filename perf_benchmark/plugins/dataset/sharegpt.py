"""ShareGPT Dataset Plugin using the canonical conversation Profile."""

from __future__ import annotations

from typing import Literal

from perf_benchmark.config.models import DatasetConfig
from perf_benchmark.plugin_catalog import IndependentPluginCatalog, PluginDescriptor
from perf_benchmark.plugins.contracts import DefinitionCompileContext
from perf_benchmark.plugins.dataset.common import DatasetPluginConfig, dataset_config, validate_profile


class ShareGPTDatasetPluginConfig(DatasetPluginConfig):
    """Strict ShareGPT source configuration.

    The Profile identity is part of this Plugin's contract rather than a runtime
    name-tail convention, so a typo fails during Activation/factory validation.
    """

    profile: Literal["sharegpt-multi"] = "sharegpt-multi"


class ShareGPTDatasetPluginFactory:
    """Compile and validate the bounded ShareGPT Dataset contract."""

    def __call__(
        self,
        config: ShareGPTDatasetPluginConfig,
        context: DefinitionCompileContext,
    ) -> DatasetConfig:
        validate_profile(config, expected="sharegpt-multi")
        return dataset_config(config, context)


DESCRIPTOR = PluginDescriptor(
    plugin="builtin/sharegpt-dataset",
    version="1",
    scope="run",
    config_schema=ShareGPTDatasetPluginConfig,
    provides=("dataset",),
    factory=ShareGPTDatasetPluginFactory(),
    source=__name__,
)


def register(catalog: IndependentPluginCatalog) -> None:
    catalog.register(DESCRIPTOR)


__all__ = [
    "DESCRIPTOR",
    "ShareGPTDatasetPluginConfig",
    "ShareGPTDatasetPluginFactory",
    "register",
]
