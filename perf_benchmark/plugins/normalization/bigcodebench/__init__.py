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
    parsed = parse_record_settings(settings, plugin="bigcodebench", extra=("split",))
    if parsed.get("split") != "v0.1.4":
        raise ValueError("bigcodebench split must be v0.1.4")
    return parsed


@register_plugin(
    stage="normalization",
    name="bigcodebench",
    description="Normalize BigCodeBench v0.1.4 instruct prompts",
    settings_parser=parse_settings,
)
class BigCodeBenchNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        del source_order
        prompt = required_text(record, "instruct_prompt")
        identifier = required_text(record, "task_id")
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": [{"role": "user", "content": prompt}]},
            token_texts(prompt),
            None,
            metadata={"dataset": "bigcodebench", "split": "v0.1.4"},
        )


__all__ = ["BigCodeBenchNormalization"]
