from collections.abc import Mapping
from typing import Any

from tokenizers import Tokenizer

from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.plugins.normalization._support import AdapterNormalization, Draft, required_text, tokens


class GSM8KNormalization(AdapterNormalization):
    def normalize_record(self, record: Mapping[str, Any], source_order: int,
                         tokenizer: Tokenizer | None, settings: Mapping[str, Any]):
        del settings
        question = required_text(record, "question")
        answer = required_text(record, "answer")
        prompt = f"{question}\nPlease reason step by step, and put your final answer within \\boxed{{}}."
        identifier = str(record.get("id") or f"gsm8k-{source_order + 1}")
        yield Draft(identifier, f"{identifier}:turn-1", 0,
                    {"messages": [{"role": "user", "content": prompt}]},
                    tokens(tokenizer, prompt), tokens(tokenizer, answer))


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec("gsm8k", "normalization", GSM8KNormalization,
                                 "Normalize GSM8K question and answer rows"))


__all__ = ["GSM8KNormalization", "register"]
