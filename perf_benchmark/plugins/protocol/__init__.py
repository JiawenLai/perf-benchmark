"""Official Protocol Plugin roster."""

from perf_benchmark.plugin_catalog import IndependentPluginCatalog
from perf_benchmark.plugins.protocol.kts import register as register_kts
from perf_benchmark.plugins.protocol.mindie import register as register_mindie
from perf_benchmark.plugins.protocol.mistral_chat import register as register_mistral_chat
from perf_benchmark.plugins.protocol.openai_audio import register as register_openai_audio
from perf_benchmark.plugins.protocol.openai_chat import register as register_openai_chat
from perf_benchmark.plugins.protocol.openai_completions import (
    register as register_openai_completions,
)
from perf_benchmark.plugins.protocol.openai_embeddings import register as register_openai_embeddings
from perf_benchmark.plugins.protocol.openai_multimodal import register as register_openai_multimodal
from perf_benchmark.plugins.protocol.openai_rerank import register as register_openai_rerank
from perf_benchmark.plugins.protocol.openai_responses import register as register_openai_responses


def register(catalog: IndependentPluginCatalog) -> None:
    register_openai_chat(catalog)
    register_openai_responses(catalog)
    register_kts(catalog)
    register_mistral_chat(catalog)
    register_openai_multimodal(catalog)
    register_mindie(catalog)
    register_openai_completions(catalog)
    register_openai_embeddings(catalog)
    register_openai_rerank(catalog)
    register_openai_audio(catalog)


__all__ = ["register"]
