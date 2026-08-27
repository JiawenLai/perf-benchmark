"""Source-free generation Dataset Plugin (no Profile)."""

from __future__ import annotations

from perf_benchmark.config.models import DatasetConfig
from perf_benchmark.plugins.catalog import IndependentPluginCatalog, PluginDescriptor
from perf_benchmark.plugins.contracts import DefinitionCompileContext
from perf_benchmark.plugins.dataset.common import (
    GeneratedDatasetPluginConfig,
    generated_dataset_config,
)
from perf_benchmark.plugins.dataset.generated.generation import (
    derive_generation_seed,
    extract_canonical_text,
    generate_empirical_records,
    generate_text_token_records,
    generate_tokenizer_random_records,
    ordered_parallel_batches,
)


class GeneratedDatasetPluginFactory:
    def __call__(
        self,
        config: GeneratedDatasetPluginConfig,
        context: DefinitionCompileContext,
    ) -> DatasetConfig:
        return generated_dataset_config(config, context)


DESCRIPTOR = PluginDescriptor(
    plugin="generated-dataset",
    version="1",
    scope="run",
    config_schema=GeneratedDatasetPluginConfig,
    provides=("dataset",),
    factory=GeneratedDatasetPluginFactory(),
    source=__name__,
)


def register(catalog: IndependentPluginCatalog) -> None:
    catalog.register(DESCRIPTOR)


__all__ = [
    "DESCRIPTOR",
    "GeneratedDatasetPluginConfig",
    "GeneratedDatasetPluginFactory",
    "derive_generation_seed",
    "extract_canonical_text",
    "generate_empirical_records",
    "generate_text_token_records",
    "generate_tokenizer_random_records",
    "ordered_parallel_batches",
    "register",
]
