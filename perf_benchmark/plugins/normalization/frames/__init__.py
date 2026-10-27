import hashlib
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

# Hub columns on google/frames-benchmark test.tsv. Links stay in metadata.
_LINK_FIELDS = tuple(f"wikipedia_link_{index}" for index in range(1, 11)) + (
    "wikipedia_link_11+",
)


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(settings, plugin="frames", extra=("split", "max_rows"))
    split = parsed.get("split", "test")
    if not isinstance(split, str) or split != "test":
        raise ValueError("frames split must be test")
    parsed["split"] = split
    parsed["max_rows"] = _optional_positive(parsed.get("max_rows"), "frames max_rows")
    return parsed


def _optional_positive(value: object, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


@register_plugin(
    stage="normalization",
    name="frames",
    description="Normalize FRAMES prompts to one user message and record the answer",
    settings_parser=parse_settings,
)
class FramesNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        max_rows = self.settings["max_rows"]
        if max_rows is not None and source_order >= max_rows:
            return
        prompt = required_text(record, "Prompt")
        answer = required_text(record, "Answer")
        identifier = f"frames/{self.settings['split']}/{_row_key(record, prompt)}"
        metadata: dict[str, Any] = {
            "dataset": "frames",
            "split": self.settings["split"],
            "license": "apache-2.0",
        }
        links = _wikipedia_links(record)
        if links:
            metadata["wikipedia_links"] = links
        wiki_links = _wiki_links(record.get("wiki_links"))
        if wiki_links is not None:
            metadata["wiki_links"] = wiki_links
        reasoning = _reasoning(record.get("reasoning_types"))
        if reasoning is not None:
            metadata["reasoning_types"] = reasoning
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


def _row_key(record: Mapping[str, Any], prompt: str) -> str:
    """Prefer the TSV index. A missing index falls back to a hash of Prompt."""
    value = record.get("Unnamed: 0")
    if value is None or value == "":
        return hashlib.sha256(prompt.encode()).hexdigest()
    if isinstance(value, str) and value.isdigit():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise TypeError("Unnamed: 0 must be a non-negative integer")
    return str(value)


def _wikipedia_links(record: Mapping[str, Any]) -> list[str]:
    links = []
    for name in _LINK_FIELDS:
        value = record.get(name)
        if value is None or value == "":
            continue
        if not isinstance(value, str):
            raise TypeError(f"{name} must be text")
        links.append(value)
    return links


def _wiki_links(value: object) -> list[str] | str | None:
    if value is None or value == "" or value == []:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        links = []
        for item in value:
            if not isinstance(item, str) or not item:
                raise ValueError("wiki_links entries must be non-empty text")
            links.append(item)
        return links
    raise TypeError("wiki_links must be text or a list of text")


def _reasoning(value: object) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise TypeError("reasoning_types must be text")
    return value


__all__ = ["FramesNormalization"]
