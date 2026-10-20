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

_VERSIONS = (
    "release_v1",
    "release_v2",
    "release_v3",
    "release_v4",
    "release_v5",
    "release_v6",
)


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(
        settings,
        plugin="livecodebench",
        extra=("version_tag", "limit"),
    )
    version = parsed.get("version_tag")
    if version not in _VERSIONS:
        raise ValueError(
            "livecodebench version_tag must be a pinned release_v1..release_v6"
        )
    limit = parsed.get("limit")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 100 <= limit <= 200:
        raise ValueError("livecodebench limit must be an integer from 100 to 200")
    return parsed


@register_plugin(
    stage="normalization",
    name="livecodebench",
    description="Normalize pinned LiveCodeBench lite coding problems",
    settings_parser=parse_settings,
)
class LiveCodeBenchNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        if source_order >= self.settings["limit"]:
            return
        title = required_text(record, "question_title")
        content = required_text(record, "question_content")
        starter = record.get("starter_code", "")
        if not isinstance(starter, str):
            raise TypeError("starter_code must be text")
        identifier = required_text(record, "question_id")
        prompt = f"{title}\n\n{content}"
        if starter.strip():
            prompt = f"{prompt}\n\nStarter code:\n{starter}"
        metadata: dict[str, Any] = {
            "dataset": "livecodebench",
            "version_tag": self.settings["version_tag"],
        }
        for name in ("platform", "difficulty"):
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


__all__ = ["LiveCodeBenchNormalization"]
