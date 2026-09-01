from collections.abc import Mapping
from typing import Any

from tokenizers import Tokenizer

from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.plugins.normalization._support import AdapterNormalization, Draft, optional_text, required_text, tokens


class LongAlpacaNormalization(AdapterNormalization):
    def normalize_record(self, record: Mapping[str, Any], source_order: int,
                         tokenizer: Tokenizer | None, settings: Mapping[str, Any]):
        del settings
        instruction = required_text(record, "instruction")
        context = optional_text(record, "input")
        answer = required_text(record, "output")
        prompt = instruction if context is None else f"{instruction}\n{context}"
        identifier = str(record.get("id") or f"longalpaca-{source_order + 1}")
        yield Draft(identifier, f"{identifier}:turn-1", 0,
                    {"messages": [{"role": "user", "content": prompt}]},
                    tokens(tokenizer, prompt), tokens(tokenizer, answer))


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec("longalpaca", "normalization", LongAlpacaNormalization,
                                 "Normalize LongAlpaca instruction rows"))


__all__ = ["LongAlpacaNormalization", "register"]
