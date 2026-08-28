"""Compatibility shim: independent Normalizers live in Dataset Plugins."""

from perf_benchmark.plugins.dataset.openai_audio import (
    PROFILE_DEFINITION as OPENAI_AUDIO_PROFILE,
)
from perf_benchmark.plugins.dataset.openai_completions import (
    PROFILE_DEFINITION as OPENAI_COMPLETIONS_PROFILE,
)
from perf_benchmark.plugins.dataset.openai_embeddings import (
    PROFILE_DEFINITION as OPENAI_EMBEDDINGS_PROFILE,
)
from perf_benchmark.plugins.dataset.openai_rerank import (
    PROFILE_DEFINITION as OPENAI_RERANK_PROFILE,
)

INDEPENDENT_PROFILE_DEFINITIONS = (
    OPENAI_COMPLETIONS_PROFILE,
    OPENAI_EMBEDDINGS_PROFILE,
    OPENAI_RERANK_PROFILE,
    OPENAI_AUDIO_PROFILE,
)


__all__ = [
    "INDEPENDENT_PROFILE_DEFINITIONS",
    "OPENAI_AUDIO_PROFILE",
    "OPENAI_COMPLETIONS_PROFILE",
    "OPENAI_EMBEDDINGS_PROFILE",
    "OPENAI_RERANK_PROFILE",
]
