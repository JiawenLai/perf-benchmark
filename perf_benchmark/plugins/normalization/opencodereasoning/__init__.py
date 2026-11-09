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

# Hub configs are split_0 and split_1. There is no config named default.
_CONFIGS = frozenset({"split_0", "split_1"})


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(
        settings,
        plugin="opencodereasoning",
        extra=("split", "config", "max_rows", "difficulty"),
    )
    config = parsed.get("config", "split_0")
    if not isinstance(config, str) or config not in _CONFIGS:
        raise ValueError(
            "opencodereasoning config must be split_0 or split_1; Hub has no default config"
        )
    split = parsed.get("split", config)
    if not isinstance(split, str) or split != config:
        raise ValueError("opencodereasoning split must match config")
    difficulty = parsed.get("difficulty")
    if not isinstance(difficulty, str) or not difficulty:
        raise ValueError("opencodereasoning difficulty is required")
    parsed["config"] = config
    parsed["split"] = split
    parsed["difficulty"] = difficulty
    parsed["max_rows"] = _required_positive(parsed.get("max_rows"), "opencodereasoning max_rows")
    return parsed


def _required_positive(value: object, name: str) -> int:
    if value is None:
        raise ValueError(f"{name} is required")
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


@register_plugin(
    stage="normalization",
    name="opencodereasoning",
    description="Normalize OpenCodeReasoning inputs to one user message without executing code",
    settings_parser=parse_settings,
)
class OpenCodeReasoningNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        max_rows = self.settings["max_rows"]
        if source_order >= max_rows:
            return
        # input is the only outbound text. output is recorded. solution is code
        # and is not executed, copied into the request, or copied into metadata.
        prompt = required_text(record, "input")
        output = required_text(record, "output")
        difficulty = required_text(record, "difficulty")
        if difficulty != self.settings["difficulty"]:
            return
        identifier = required_text(record, "id")
        session_id = f"opencodereasoning/{self.settings['split']}/{identifier}"
        metadata: dict[str, Any] = {
            "dataset": "opencodereasoning",
            "split": self.settings["split"],
            "config": self.settings["config"],
            "difficulty": difficulty,
            "license": "cc-by-4.0",
        }
        _remember_text(metadata, record, "source")
        _remember_text(metadata, record, "dataset", "source_dataset")
        _remember_text(metadata, record, "split", "source_split")
        _remember_text(metadata, record, "license", "source_license")
        _remember_text(metadata, record, "index")
        if _text_present(record.get("solution"), "solution"):
            metadata["solution_present"] = True
        yield TurnDraft(
            session_id,
            f"{session_id}:turn-1",
            0,
            {"messages": [{"role": "user", "content": prompt}]},
            token_texts(prompt),
            token_texts(output),
            recorded_response={"role": "assistant", "content": output},
            metadata=metadata,
        )


def _text_present(value: object, name: str) -> bool:
    if value is None or value == "":
        return False
    if not isinstance(value, str):
        raise TypeError(f"{name} must be text")
    return True


def _remember_text(
    metadata: dict[str, Any],
    record: Mapping[str, Any],
    name: str,
    key: str | None = None,
) -> None:
    value = record.get(name)
    if value is None or value == "":
        return
    if not isinstance(value, str):
        raise TypeError(f"{name} must be text")
    metadata[key or name] = value


__all__ = ["OpenCodeReasoningNormalization"]
