"""Load tokenize-prompt rows as completion snapshots of raw token ids."""

from collections.abc import Mapping
from typing import Any

from perf_benchmark.pipeline.contracts.normalization import (
    RecordNormalizationPlugin,
    TurnDraft,
    fixed_tokens,
    parse_record_settings,
    required_text,
)
from perf_benchmark.plugins import register_plugin


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    if settings.get("multi_turn") is True:
        raise ValueError("tokenize-prompt shared-prefix is single-turn only")
    if "multi_turn" in settings:
        settings = {key: value for key, value in settings.items() if key != "multi_turn"}
    return parse_record_settings(settings, plugin="tokenize-prompt")


def _token_ids(value: object) -> list[int]:
    if not isinstance(value, list) or not value:
        raise ValueError("prompt must be a non-empty array of nonnegative token ids")
    ids = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int) or item < 0:
            raise ValueError("prompt must be a non-empty array of nonnegative token ids")
        ids.append(item)
    return ids


@register_plugin(
    stage="normalization",
    name="tokenize-prompt",
    description="Normalize raw token-id completion prompts",
    settings_parser=parse_settings,
)
class TokenizePromptNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        del source_order
        if record.get("multi_turn") is True or isinstance(record.get("turns"), list):
            raise ValueError("tokenize-prompt shared-prefix is single-turn only")
        identifier = required_text(record, "id")
        ids = _token_ids(record.get("prompt"))
        declared = record.get("input_tokens")
        if declared is not None and declared != len(ids):
            raise ValueError("input_tokens must equal the tokenize-prompt id length")
        requested = record.get("requested_output_tokens")
        if isinstance(requested, bool) or not isinstance(requested, int) or requested <= 0:
            raise ValueError("requested_output_tokens must be a positive integer")
        yield TurnDraft(
            identifier, f"{identifier}:turn-1", 0, {"prompt": ids},
            fixed_tokens(len(ids)), None, input_kind="completion",
            requested_output_tokens=requested,
        )


__all__ = ["TokenizePromptNormalization", "parse_settings"]
