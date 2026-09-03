from collections.abc import Mapping
from typing import Any

from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.normalization._support import AdapterNormalization, Draft, required_text, token_texts


@register_plugin(
    stage="normalization",
    name="gsm8k",
    description="Normalize GSM8K question and answer rows",
)
class GSM8KNormalization(AdapterNormalization):
    def normalize_record(self, record: Mapping[str, Any], source_order: int,
                         settings: Mapping[str, Any]):
        del settings
        question = required_text(record, "question")
        answer = required_text(record, "answer")
        prompt = f"{question}\nPlease reason step by step, and put your final answer within \\boxed{{}}."
        identifier = str(record.get("id") or f"gsm8k-{source_order + 1}")
        yield Draft(identifier, f"{identifier}:turn-1", 0,
                    {"messages": [{"role": "user", "content": prompt}]},
                    token_texts(prompt), token_texts(answer))


__all__ = ["GSM8KNormalization"]
