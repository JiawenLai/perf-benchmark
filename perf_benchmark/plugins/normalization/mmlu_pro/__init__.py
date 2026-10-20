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

_LETTERS = tuple("ABCDEFGHIJKLMNOPQRSTUVWXYZ")


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(settings, plugin="mmlu_pro", extra=("split",))
    if parsed.get("split") != "test":
        raise ValueError("mmlu_pro split must be test")
    return parsed


@register_plugin(
    stage="normalization",
    name="mmlu_pro",
    description="Normalize MMLU-Pro test questions and options to one user message",
    settings_parser=parse_settings,
)
class MMLUProNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        del source_order
        question = required_text(record, "question")
        options = _options(record.get("options"))
        letters = _LETTERS[: len(options)]
        answer = required_text(record, "answer")
        if answer not in letters:
            raise ValueError("answer must be the letter of one option")
        question_id = record.get("question_id")
        if isinstance(question_id, bool) or not isinstance(question_id, int):
            raise ValueError("question_id must be an integer")
        lines = "\n".join(
            f"{letter}. {option}" for letter, option in zip(letters, options, strict=True)
        )
        prompt = f"{question}\n{lines}\nAnswer with the letter only."
        identifier = f"mmlu_pro-{question_id}"
        metadata: dict[str, Any] = {"dataset": "mmlu_pro", "split": "test"}
        category = record.get("category")
        if category is not None:
            if not isinstance(category, str) or not category:
                raise ValueError("category must be non-empty text")
            metadata["category"] = category
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": [{"role": "user", "content": prompt}]},
            token_texts(prompt),
            token_texts(answer),
            metadata=metadata,
        )


def _options(options: object) -> list[str]:
    if (
        not isinstance(options, list)
        or not options
        or len(options) > len(_LETTERS)
        or not all(isinstance(item, str) and item for item in options)
    ):
        raise ValueError("options must be non-empty text, at most 26")
    return options


__all__ = ["MMLUProNormalization"]
