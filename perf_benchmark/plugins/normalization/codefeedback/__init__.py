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
    parsed = parse_record_settings(
        settings,
        plugin="codefeedback",
        extra=("split", "config", "max_rows", "lang"),
    )
    config = parsed.get("config", "default")
    if not isinstance(config, str) or config != "default":
        raise ValueError("codefeedback config must be default")
    split = parsed.get("split", "train")
    if not isinstance(split, str) or split != "train":
        raise ValueError("codefeedback split must be train")
    lang = parsed.get("lang")
    if lang is not None and (not isinstance(lang, str) or not lang):
        raise ValueError("codefeedback lang must be non-empty text")
    parsed["config"] = config
    parsed["split"] = split
    parsed["lang"] = lang
    parsed["max_rows"] = _required_positive(parsed.get("max_rows"), "codefeedback max_rows")
    return parsed


def _required_positive(value: object, name: str) -> int:
    if value is None:
        raise ValueError(f"{name} is required")
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


@register_plugin(
    stage="normalization",
    name="codefeedback",
    description="Normalize CodeFeedback instructions to one user message without executing code",
    settings_parser=parse_settings,
)
class CodeFeedbackNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        max_rows = self.settings["max_rows"]
        if source_order >= max_rows:
            return
        # query is the only outbound text. answer is recorded and is not executed.
        prompt = required_text(record, "query")
        answer = required_text(record, "answer")
        lang = optional_text(record, "lang")
        wanted = self.settings["lang"]
        if wanted is not None and lang != wanted:
            return
        identifier = f"codefeedback/{self.settings['split']}/{source_order}"
        metadata: dict[str, Any] = {
            "dataset": "codefeedback",
            "split": self.settings["split"],
            "config": self.settings["config"],
            "license": "apache-2.0",
        }
        if lang is not None:
            metadata["lang"] = lang
        resource = optional_text(record, "resource")
        if resource is not None:
            metadata["resource"] = resource
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": [{"role": "user", "content": prompt}]},
            token_texts(prompt),
            token_texts(answer),
            recorded_response={"role": "assistant", "content": answer},
            metadata=metadata,
        )


__all__ = ["CodeFeedbackNormalization"]
