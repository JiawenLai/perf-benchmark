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

_ROLES = {"system", "user", "assistant"}


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(settings, plugin="wildbench", extra=("config",))
    if parsed.get("config") != "v2":
        raise ValueError("wildbench config must be v2")
    return parsed


@register_plugin(
    stage="normalization",
    name="wildbench",
    description="Normalize WildBench v2 conversations and drop toxic or redacted rows",
    settings_parser=parse_settings,
)
class WildBenchNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        del source_order
        entries = _entries(record.get("conversation_input"))
        if any(_marked(entry, "toxic") or _marked(entry, "redacted") for entry in entries):
            return
        messages = [_message(entry) for entry in entries]
        identifier = required_text(record, "id")
        reference = _gpt4_reference(record.get("references"))
        metadata: dict[str, Any] = {"dataset": "wildbench", "config": "v2"}
        tag = record.get("primary_tag")
        if tag is not None:
            if not isinstance(tag, str) or not tag:
                raise ValueError("primary_tag must be non-empty text")
            metadata["primary_tag"] = tag
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": messages},
            token_texts(*(message["content"] for message in messages)),
            None if reference is None else token_texts(reference),
            metadata=metadata,
        )


def _entries(conversation: object) -> list[Mapping[str, Any]]:
    if not isinstance(conversation, list) or not conversation:
        raise ValueError("conversation_input must be a non-empty list")
    entries = []
    for item in conversation:
        if not isinstance(item, Mapping):
            raise TypeError("conversation_input entries must be objects")
        entries.append(item)
    return entries


def _marked(entry: Mapping[str, Any], name: str) -> bool:
    value = entry.get(name)
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    raise TypeError(f"conversation_input {name} must be boolean")


def _message(entry: Mapping[str, Any]) -> dict[str, str]:
    role = required_text(entry, "role")
    if role not in _ROLES:
        raise ValueError("conversation_input role must be system, user, or assistant")
    return {"role": role, "content": required_text(entry, "content")}


def _gpt4_reference(references: object) -> str | None:
    if references is None:
        return None
    if not isinstance(references, Mapping):
        raise TypeError("references must be an object")
    value = references.get("gpt-4")
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise ValueError("references.gpt-4 must be non-empty text")
    return value


__all__ = ["WildBenchNormalization"]
