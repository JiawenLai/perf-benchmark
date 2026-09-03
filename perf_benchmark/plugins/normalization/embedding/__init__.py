from collections.abc import Mapping
from typing import Any

from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.normalization._support import AdapterNormalization, Draft, fixed_tokens, token_texts


@register_plugin(
    stage="normalization",
    name="embedding",
    description="Normalize embedding input rows",
)
class EmbeddingNormalization(AdapterNormalization):
    def normalize_record(self, record: Mapping[str, Any], source_order: int,
                         settings: Mapping[str, Any]):
        del settings
        value = record.get("input")
        if isinstance(value, str) and value:
            texts = (value,)
        elif isinstance(value, list) and value and all(isinstance(item, str) and item for item in value):
            texts = tuple(value)
        else:
            raise ValueError("input must be non-empty text or a non-empty text array")
        identifier = str(record.get("id") or f"embedding-{source_order + 1}")
        yield Draft(identifier, f"{identifier}:turn-1", 0, {"input": value},
                    token_texts(*texts), fixed_tokens(0), input_kind="embedding")


__all__ = ["EmbeddingNormalization"]
