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
    return parse_record_settings(settings, plugin="arena_hard")


@register_plugin(
    stage="normalization",
    name="arena_hard",
    description="Normalize Arena-Hard first-turn prompts",
    settings_parser=parse_settings,
)
class ArenaHardNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        del source_order
        identifier = required_text(record, "question_id")
        turns = record.get("turns")
        if not isinstance(turns, list) or not turns or not isinstance(turns[0], Mapping):
            raise ValueError("turns must start with one object")
        prompt = required_text(turns[0], "content")
        metadata: dict[str, Any] = {"dataset": "arena_hard"}
        for name in ("category", "cluster"):
            value = record.get(name)
            if value is None:
                continue
            if not isinstance(value, str) or not value:
                raise ValueError(f"{name} must be non-empty text")
            metadata[name] = value
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": [{"role": "user", "content": prompt}]},
            token_texts(prompt),
            None,
            metadata=metadata,
        )


__all__ = ["ArenaHardNormalization"]
