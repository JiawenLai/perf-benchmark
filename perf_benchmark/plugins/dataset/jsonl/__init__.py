"""JSONL Dataset Plugin for the independent Plugin vertical slice."""

from __future__ import annotations

from perf_benchmark.config.models import DatasetConfig
from perf_benchmark.plugins.catalog import IndependentPluginCatalog, PluginDescriptor
from perf_benchmark.plugins.contracts import DefinitionCompileContext
from perf_benchmark.plugins.dataset.common import DatasetPluginConfig, dataset_config


class JsonlDatasetPluginConfig(DatasetPluginConfig):
    """JSONL source with an explicit Dataset Compatibility Profile."""


class JsonlDatasetPluginFactory:
    """Compile the strict JSONL Activation into the Chassis Dataset contract."""

    def __call__(
        self,
        config: JsonlDatasetPluginConfig,
        context: DefinitionCompileContext,
    ) -> DatasetConfig:
        return dataset_config(config, context)


DESCRIPTOR = PluginDescriptor(
    plugin="builtin/jsonl-dataset",
    version="1",
    scope="run",
    config_schema=JsonlDatasetPluginConfig,
    provides=("dataset",),
    factory=JsonlDatasetPluginFactory(),
    source=__name__,
)


def register(catalog: IndependentPluginCatalog) -> None:
    catalog.register(DESCRIPTOR)


__all__ = ["DESCRIPTOR", "JsonlDatasetPluginConfig", "JsonlDatasetPluginFactory", "register"]
