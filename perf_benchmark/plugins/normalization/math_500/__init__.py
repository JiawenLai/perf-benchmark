from collections.abc import Mapping
from typing import Any

from perf_benchmark.pipeline.contracts.normalization import (
    RecordNormalizationPlugin,
    TurnDraft,
    parse_record_settings,
    required_text,
    token_texts,
)
from perf_benchmark.plugins import register_plugin


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    return parse_record_settings(settings, plugin="math_500")


@register_plugin(
    stage="normalization",
    name="math_500",
    description="Normalize MATH-500 problems to GSM8K-style user messages",
    settings_parser=parse_settings,
)
class MATH500Normalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        del source_order
        problem = required_text(record, "problem")
        answer = required_text(record, "answer")
        identifier = required_text(record, "unique_id")
        prompt = (
            f"{problem}\nPlease reason step by step, and put your final answer "
            "within \\boxed{}."
        )
        metadata: dict[str, Any] = {"dataset": "math_500"}
        subject = record.get("subject")
        if subject is not None:
            if not isinstance(subject, str) or not subject:
                raise ValueError("subject must be non-empty text")
            metadata["subject"] = subject
        level = record.get("level")
        if level is not None:
            if isinstance(level, bool) or not isinstance(level, int):
                raise ValueError("level must be an integer")
            metadata["level"] = level
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": [{"role": "user", "content": prompt}]},
            token_texts(prompt),
            token_texts(answer),
            metadata=metadata,
        )


__all__ = ["MATH500Normalization"]
