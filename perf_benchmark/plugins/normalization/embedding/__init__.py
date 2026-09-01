from collections.abc import Mapping
from typing import Any

from tokenizers import Tokenizer

from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.plugins.normalization._support import AdapterNormalization, Draft, tokens


class EmbeddingNormalization(AdapterNormalization):
    def normalize_record(self, record: Mapping[str, Any], source_order: int,
                         tokenizer: Tokenizer | None, settings: Mapping[str, Any]):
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
                    tokens(tokenizer, *texts), 0, input_kind="embedding")


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec("embedding", "normalization", EmbeddingNormalization,
                                 "Normalize embedding input rows"))


__all__ = ["EmbeddingNormalization", "register"]
