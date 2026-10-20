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
    parsed = parse_record_settings(settings, plugin="mbpp", extra=("config",))
    if parsed.get("config") != "sanitized":
        raise ValueError("mbpp config must be sanitized")
    return parsed


@register_plugin(
    stage="normalization",
    name="mbpp",
    description="Normalize sanitized MBPP prompts to single-turn user messages",
    settings_parser=parse_settings,
)
class MBPPNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        del source_order
        prompt = required_text(record, "prompt")
        code = required_text(record, "code")
        task_id = record.get("task_id")
        if isinstance(task_id, bool) or not isinstance(task_id, int):
            raise ValueError("task_id must be an integer")
        identifier = f"mbpp-{task_id}"
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": [{"role": "user", "content": prompt}]},
            token_texts(prompt),
            token_texts(code),
            metadata={"dataset": "mbpp", "config": "sanitized"},
        )


__all__ = ["MBPPNormalization"]
