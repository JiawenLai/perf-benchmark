"""Chassis re-export of generated Dataset Plugin generation entrypoints."""

from __future__ import annotations

from perf_benchmark.plugins.dataset.generated.generation import (
    derive_generation_seed,
    extract_canonical_text,
    generate_empirical_records,
    generate_text_token_records,
    generate_tokenizer_random_records,
    ordered_parallel_batches,
)

__all__ = [
    "derive_generation_seed",
    "extract_canonical_text",
    "generate_empirical_records",
    "generate_text_token_records",
    "generate_tokenizer_random_records",
    "ordered_parallel_batches",
]
