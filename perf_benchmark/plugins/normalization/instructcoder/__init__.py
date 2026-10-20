from collections.abc import Mapping
from typing import Any

from perf_benchmark.pipeline.contracts.normalization import (
    RecordNormalizationPlugin,
    TurnDraft,
    optional_text,
    parse_record_settings,
    required_text,
    token_texts,
)
from perf_benchmark.plugins import register_plugin


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(settings, plugin="instructcoder", extra=("limit",))
    limit = parsed.get("limit")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 200 <= limit <= 500:
        raise ValueError("instructcoder limit must be an integer from 200 to 500")
    return parsed


@register_plugin(
    stage="normalization",
    name="instructcoder",
    description="Normalize InstructCoder instruction, input, and output rows",
    settings_parser=parse_settings,
)
class InstructCoderNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        if source_order >= self.settings["limit"]:
            return
        instruction = required_text(record, "instruction")
        context = optional_text(record, "input")
        answer = required_text(record, "output")
        prompt = instruction if context is None else f"{instruction}\n\n{context}"
        identifier = str(record.get("id") or f"instructcoder-{source_order + 1}")
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": [{"role": "user", "content": prompt}]},
            token_texts(prompt),
            token_texts(answer),
            metadata={"dataset": "instructcoder"},
        )


__all__ = ["InstructCoderNormalization"]
