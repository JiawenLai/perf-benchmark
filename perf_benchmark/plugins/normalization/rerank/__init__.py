from collections.abc import Mapping
from typing import Any

from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.normalization._support import AdapterNormalization, Draft, fixed_tokens, required_text, token_texts


@register_plugin(
    stage="normalization",
    name="rerank",
    description="Normalize rerank query and document rows",
)
class RerankNormalization(AdapterNormalization):
    def normalize_record(self, record: Mapping[str, Any], source_order: int,
                         settings: Mapping[str, Any]):
        del settings
        query = required_text(record, "query")
        documents = record.get("documents")
        if not isinstance(documents, list) or not documents or not all(
            isinstance(item, str) and item for item in documents
        ):
            raise ValueError("documents must be a non-empty text array")
        identifier = str(record.get("id") or f"rerank-{source_order + 1}")
        yield Draft(identifier, f"{identifier}:turn-1", 0,
                    {"query": query, "documents": documents},
                    token_texts(query, *documents), fixed_tokens(0), input_kind="rerank")


__all__ = ["RerankNormalization"]
