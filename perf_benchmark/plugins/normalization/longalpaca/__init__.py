from collections.abc import Mapping
from typing import Any

from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.normalization._support import AdapterNormalization, Draft, optional_text, required_text, token_texts


@register_plugin(
    stage="normalization",
    name="longalpaca",
    description="Normalize LongAlpaca instruction rows",
)
class LongAlpacaNormalization(AdapterNormalization):
    def normalize_record(self, record: Mapping[str, Any], source_order: int,
                         settings: Mapping[str, Any]):
        del settings
        instruction = required_text(record, "instruction")
        context = optional_text(record, "input")
        answer = required_text(record, "output")
        prompt = instruction if context is None else f"{instruction}\n{context}"
        identifier = str(record.get("id") or f"longalpaca-{source_order + 1}")
        yield Draft(identifier, f"{identifier}:turn-1", 0,
                    {"messages": [{"role": "user", "content": prompt}]},
                    token_texts(prompt), token_texts(answer))


__all__ = ["LongAlpacaNormalization"]
