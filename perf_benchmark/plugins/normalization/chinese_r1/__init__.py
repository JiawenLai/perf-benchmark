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

_COUNTS = (
    "prompt_tokens_len",
    "content_tokens_len",
    "reasoning_content_tokens_len",
    "score",
)


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(
        settings,
        plugin="chinese_r1",
        extra=("split", "config", "max_rows"),
    )
    config = parsed.get("config", "default")
    if not isinstance(config, str) or config != "default":
        raise ValueError("chinese_r1 config must be default")
    split = parsed.get("split", "train")
    if not isinstance(split, str) or split != "train":
        raise ValueError("chinese_r1 split must be train")
    parsed["config"] = config
    parsed["split"] = split
    parsed["max_rows"] = _required_positive(parsed.get("max_rows"), "chinese_r1 max_rows")
    return parsed


def _required_positive(value: object, name: str) -> int:
    if value is None:
        raise ValueError(f"{name} is required")
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


@register_plugin(
    stage="normalization",
    name="chinese_r1",
    description="Normalize Chinese R1 distill prompts and record the answer and reasoning",
    settings_parser=parse_settings,
)
class ChineseR1Normalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        max_rows = self.settings["max_rows"]
        if source_order >= max_rows:
            return
        # input is the only outbound text. content and reasoning_content stay recorded.
        prompt = required_text(record, "input")
        content = required_text(record, "content")
        reasoning = optional_text(record, "reasoning_content")
        recorded = f"{reasoning}\n\n{content}" if reasoning is not None else content
        identifier = f"chinese_r1/{self.settings['split']}/{source_order}"
        metadata: dict[str, Any] = {
            "dataset": "chinese_r1",
            "split": self.settings["split"],
            "config": self.settings["config"],
            "license": "apache-2.0",
        }
        repo = optional_text(record, "repo_name")
        if repo is not None:
            metadata["repo_name"] = repo
        if reasoning is not None:
            metadata["reasoning_present"] = True
        for name in _COUNTS:
            value = record.get(name)
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"{name} must be an integer")
            metadata[name] = value
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": [{"role": "user", "content": prompt}]},
            token_texts(prompt),
            token_texts(recorded),
            recorded_response={"role": "assistant", "content": recorded},
            metadata=metadata,
        )


__all__ = ["ChineseR1Normalization"]
