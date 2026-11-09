from collections.abc import Mapping
from typing import Any

from perf_benchmark.pipeline.contracts.normalization import (
    RecordNormalizationPlugin,
    TurnDraft,
    optional_text,
    parse_record_settings,
    token_texts,
)
from perf_benchmark.plugins import register_plugin


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(
        settings,
        plugin="openthoughts",
        extra=("split", "config", "max_rows"),
    )
    config = parsed.get("config", "default")
    if config == "metadata":
        raise ValueError("openthoughts metadata config is out of scope")
    if not isinstance(config, str) or config != "default":
        raise ValueError("openthoughts config must be default")
    split = parsed.get("split", "train")
    if not isinstance(split, str) or split != "train":
        raise ValueError("openthoughts split must be train")
    parsed["config"] = config
    parsed["split"] = split
    parsed["max_rows"] = _required_positive(parsed.get("max_rows"), "openthoughts max_rows")
    return parsed


def _required_positive(value: object, name: str) -> int:
    if value is None:
        raise ValueError(f"{name} is required")
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


@register_plugin(
    stage="normalization",
    name="openthoughts",
    description="Normalize OpenThoughts conversations to chat messages and record the assistant trace",
    settings_parser=parse_settings,
)
class OpenThoughtsNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        max_rows = self.settings["max_rows"]
        if source_order >= max_rows:
            return
        # default config is system + conversations. metadata carries test_cases
        # and starter_code and is refused above. This path does not run them.
        messages, recorded, earlier = _conversation(record)
        identifier = f"openthoughts/{self.settings['split']}/{source_order}"
        metadata: dict[str, Any] = {
            "dataset": "openthoughts",
            "split": self.settings["split"],
            "config": self.settings["config"],
            "license": "apache-2.0",
        }
        if earlier:
            metadata["earlier_assistant_messages"] = earlier
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": messages},
            token_texts(*(message["content"] for message in messages)),
            token_texts(recorded["content"]) if recorded is not None else None,
            recorded_response=recorded,
            metadata=metadata,
        )


def _conversation(
    record: Mapping[str, Any],
) -> tuple[list[dict[str, str]], dict[str, str] | None, int]:
    system = optional_text(record, "system")
    raw = record.get("conversations")
    if not isinstance(raw, list) or not raw:
        raise ValueError("conversations must be a non-empty list")
    users: list[str] = []
    assistants: list[str] = []
    for item in raw:
        if not isinstance(item, Mapping):
            raise TypeError("conversations entries must be objects")
        role = item.get("from")
        if role not in {"user", "assistant"}:
            raise ValueError("conversations from must be user or assistant")
        content = item.get("value")
        if not isinstance(content, str) or not content:
            raise ValueError("conversations value must be non-empty text")
        if role == "user":
            users.append(content)
        else:
            assistants.append(content)
    if not users:
        raise ValueError("conversations must include a user message")
    messages: list[dict[str, str]] = []
    if system is not None:
        messages.append({"role": "system", "content": system})
    messages.extend({"role": "user", "content": content} for content in users)
    recorded = {"role": "assistant", "content": assistants[-1]} if assistants else None
    return messages, recorded, max(len(assistants) - 1, 0)


__all__ = ["OpenThoughtsNormalization"]
