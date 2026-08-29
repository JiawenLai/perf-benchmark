"""Source-free generation Dataset Plugin (no normalizer)."""

from __future__ import annotations

from perf_benchmark.plugins.dataset.contract import GeneratedDatasetPluginBase
from perf_benchmark.plugins.dataset.common import GeneratedDatasetPluginConfig
from perf_benchmark.datasets.preparation.generation import (
    derive_generation_seed,
    extract_canonical_text,
    generate_empirical_records,
    generate_text_token_records,
    generate_tokenizer_random_records,
    ordered_parallel_batches,
)


class GeneratedDatasetPlugin(GeneratedDatasetPluginBase):
    pass


PLUGIN = GeneratedDatasetPlugin()
SPEC = PLUGIN.spec()


def register(catalog) -> None:
    PLUGIN.register(catalog)


GeneratedDatasetPluginFactory = GeneratedDatasetPlugin


__all__ = [
    "SPEC",
    "GeneratedDatasetPlugin",
    "GeneratedDatasetPluginConfig",
    "GeneratedDatasetPluginFactory",
    "PLUGIN",
    "derive_generation_seed",
    "extract_canonical_text",
    "generate_empirical_records",
    "generate_text_token_records",
    "generate_tokenizer_random_records",
    "ordered_parallel_batches",
    "register",
]
