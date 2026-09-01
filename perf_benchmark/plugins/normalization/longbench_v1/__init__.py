from collections.abc import Mapping
from typing import Any

from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.plugins.normalization._support import AdapterNormalization, Draft, fixed_tokens, required_text, token_texts


class LongbenchV1Normalization(AdapterNormalization):
    def normalize_record(self, record: Mapping[str, Any], source_order: int,
                         settings: Mapping[str, Any]):
        question = required_text(record, "question")
        output_tokens = settings.get("output_tokens")
        if isinstance(output_tokens, bool) or not isinstance(output_tokens, int) or output_tokens <= 0:
            raise ValueError("longbench_v1 output_tokens must be positive")
        identifier = str(record.get("id") or f"longbench_v1-{source_order + 1}")
        yield Draft(identifier, f"{identifier}:turn-1", 0,
                    {"messages": [{"role": "user", "content": question}]},
                    token_texts(question), fixed_tokens(output_tokens))


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec("longbench_v1", "normalization", LongbenchV1Normalization,
                                 "Normalize LongBench v1 question rows"))


__all__ = ["LongbenchV1Normalization", "register"]
