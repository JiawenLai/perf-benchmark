"""Compatibility shim: independent Normalizers live in Dataset Plugins."""

from perf_benchmark.plugins.dataset.independent.normalizers import (
    INDEPENDENT_PROFILE_DEFINITIONS,
    OPENAI_AUDIO_PROFILE,
    OPENAI_COMPLETIONS_PROFILE,
    OPENAI_EMBEDDINGS_PROFILE,
    OPENAI_RERANK_PROFILE,
)

__all__ = [
    "INDEPENDENT_PROFILE_DEFINITIONS",
    "OPENAI_AUDIO_PROFILE",
    "OPENAI_COMPLETIONS_PROFILE",
    "OPENAI_EMBEDDINGS_PROFILE",
    "OPENAI_RERANK_PROFILE",
]
