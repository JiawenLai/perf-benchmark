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

_CHOICES = ("choice_A", "choice_B", "choice_C", "choice_D")
_LETTERS = ("A", "B", "C", "D")


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(
        settings,
        plugin="longbench_v2",
        extra=("max_context_chars", "truncate_chars"),
    )
    max_context = _positive(parsed.get("max_context_chars"), "max_context_chars")
    truncate = _positive(parsed.get("truncate_chars"), "truncate_chars")
    if truncate > max_context:
        raise ValueError("longbench_v2 truncate_chars cannot exceed max_context_chars")
    return parsed


def _positive(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"longbench_v2 {name} must be positive")
    return value


@register_plugin(
    stage="normalization",
    name="longbench_v2",
    description="Normalize LongBench v2 context, question, and choices",
    settings_parser=parse_settings,
)
class LongbenchV2Normalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        del source_order
        context = required_text(record, "context")
        question = required_text(record, "question")
        choices = [required_text(record, name) for name in _CHOICES]
        answer = required_text(record, "answer")
        if answer not in _LETTERS:
            raise ValueError("answer must be A, B, C, or D")
        original_chars = len(context)
        if original_chars > self.settings["max_context_chars"]:
            return
        truncate = self.settings["truncate_chars"]
        truncated = original_chars > truncate
        kept = context[:truncate]
        lines = "\n".join(
            f"{letter}. {choice}" for letter, choice in zip(_LETTERS, choices, strict=True)
        )
        prompt = f"{kept}\n\nQuestion: {question}\n{lines}\nAnswer with the letter only."
        identifier = required_text(record, "_id")
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": [{"role": "user", "content": prompt}]},
            token_texts(prompt),
            token_texts(answer),
            metadata={
                "dataset": "longbench_v2",
                "truncated": truncated,
                "original_context_chars": original_chars,
            },
        )


__all__ = ["LongbenchV2Normalization"]
