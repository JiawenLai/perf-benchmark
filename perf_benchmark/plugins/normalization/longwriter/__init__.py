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
    parsed = parse_record_settings(
        settings,
        plugin="longwriter",
        extra=("split", "max_rows", "max_osl"),
    )
    split = parsed.get("split", "train")
    if not isinstance(split, str) or split != "train":
        raise ValueError("longwriter split must be train")
    parsed["split"] = split
    parsed["max_rows"] = _optional_positive(parsed.get("max_rows"), "longwriter max_rows")
    parsed["max_osl"] = _optional_positive(parsed.get("max_osl"), "longwriter max_osl")
    if parsed["max_rows"] is None and parsed["max_osl"] is None:
        raise ValueError("longwriter requires max_rows or max_osl")
    return parsed


def _optional_positive(value: object, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


@register_plugin(
    stage="normalization",
    name="longwriter",
    description="Normalize LongWriter user turns and record the long assistant reply",
    settings_parser=parse_settings,
)
class LongWriterNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        max_rows = self.settings["max_rows"]
        if max_rows is not None and source_order >= max_rows:
            return
        messages, assistant = _conversation(record.get("messages"))
        limit = self.settings["max_osl"]
        if limit is not None and len(assistant) > limit:
            return
        identifier = f"longwriter/{self.settings['split']}/{source_order}"
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": messages},
            token_texts(*(message["content"] for message in messages)),
            token_texts(assistant),
            recorded_response={"role": "assistant", "content": assistant},
            metadata={
                "dataset": "longwriter",
                "split": self.settings["split"],
                "license": "apache-2.0",
            },
        )


def _conversation(value: object) -> tuple[list[dict[str, str]], str]:
    if not isinstance(value, list) or not value:
        raise ValueError("messages must be a non-empty list")
    outbound: list[dict[str, str]] = []
    assistant: str | None = None
    saw_user = False
    for index, item in enumerate(value):
        if not isinstance(item, Mapping):
            raise TypeError("messages must be objects")
        role = required_text(item, "role")
        content = item.get("content")
        if not isinstance(content, str) or not content:
            raise ValueError(f"{role} content must be non-empty text")
        if role == "assistant":
            if assistant is not None or index != len(value) - 1:
                raise ValueError("messages must end with one assistant response")
            assistant = content
            continue
        if assistant is not None:
            raise ValueError("messages must end with one assistant response")
        if role == "user":
            saw_user = True
        outbound.append({"role": role, "content": content})
    if assistant is None:
        raise ValueError("messages must end with one assistant response")
    if not saw_user:
        raise ValueError("messages must include a user turn")
    return outbound, assistant


__all__ = ["LongWriterNormalization"]
