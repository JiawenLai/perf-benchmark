from collections.abc import Mapping
from typing import Any

from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.plugins.normalization._support import (
    AdapterNormalization,
    Draft,
    required_text,
    token_texts,
)


class OpenQANormalization(AdapterNormalization):
    def normalize_record(
        self,
        record: Mapping[str, Any],
        source_order: int,
        settings: Mapping[str, Any],
    ):
        del settings
        question = required_text(record, "question")
        answers = record.get("chatgpt_answers")
        if not isinstance(answers, list) or not answers or not isinstance(answers[0], str):
            raise TypeError("chatgpt_answers[0] must be text")
        identifier = str(record.get("id") or f"openqa-{source_order + 1}")
        yield Draft(
            identifier,
            str(record.get("turn_id") or f"{identifier}:turn-1"),
            int(record.get("turn_ordinal", 0)),
            {"messages": [{"role": "user", "content": question}]},
            token_texts(question),
            token_texts(answers[0]),
        )


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "openqa", "normalization", OpenQANormalization,
        "Normalize OpenQA rows to canonical chat snapshots",
    ))


__all__ = ["OpenQANormalization", "register"]
