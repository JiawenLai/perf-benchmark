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
    return parse_record_settings(settings, plugin="ifeval")


@register_plugin(
    stage="normalization",
    name="ifeval",
    description="Normalize IFEval prompts to single-turn user messages",
    settings_parser=parse_settings,
)
class IFEvalNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        del source_order
        prompt = required_text(record, "prompt")
        key = record.get("key")
        if isinstance(key, bool) or not isinstance(key, int):
            raise ValueError("key must be an integer")
        identifier = f"ifeval-{key}"
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": [{"role": "user", "content": prompt}]},
            token_texts(prompt),
            None,
            metadata={"dataset": "ifeval"},
        )


__all__ = ["IFEvalNormalization"]
