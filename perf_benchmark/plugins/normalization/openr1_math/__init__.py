import hashlib
from collections.abc import Mapping
from typing import Any

from perf_benchmark.pipeline.contracts.normalization import (
    RecordNormalizationPlugin,
    TurnDraft,
    parse_record_settings,
    token_texts,
)
from perf_benchmark.plugins import register_plugin


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(
        settings,
        plugin="openr1_math",
        extra=("split", "config", "max_rows"),
    )
    config = parsed.get("config", "default")
    if config in {"all", "extended"}:
        raise ValueError("openr1_math all and extended configs are out of scope")
    if not isinstance(config, str) or config != "default":
        raise ValueError("openr1_math config must be default")
    split = parsed.get("split", "train")
    if not isinstance(split, str) or split != "train":
        raise ValueError("openr1_math split must be train")
    parsed["config"] = config
    parsed["split"] = split
    parsed["max_rows"] = _required_positive(parsed.get("max_rows"), "openr1_math max_rows")
    return parsed


def _required_positive(value: object, name: str) -> int:
    if value is None:
        raise ValueError(f"{name} is required")
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


@register_plugin(
    stage="normalization",
    name="openr1_math",
    description="Normalize OpenR1-Math problems to one user message and record the first generation",
    settings_parser=parse_settings,
)
class OpenR1MathNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        max_rows = self.settings["max_rows"]
        if source_order >= max_rows:
            return
        # problem, or the first user message, is the only outbound text.
        # generations stay recorded. solution, answer, and the messages
        # assistant trace are not sent and are not executed.
        prompt = _user_text(record)
        recorded, generations_count = _recorded_generation(record.get("generations"))
        identifier = f"openr1_math/{self.settings['split']}/{_row_key(record, prompt)}"
        metadata: dict[str, Any] = {
            "dataset": "openr1_math",
            "split": self.settings["split"],
            "config": self.settings["config"],
            "license": "apache-2.0",
            "generations_count": generations_count,
        }
        _remember_text(metadata, record, "problem_type")
        _remember_text(metadata, record, "question_type")
        _remember_text(metadata, record, "source")
        count = record.get("correctness_count")
        if count is not None:
            if isinstance(count, bool) or not isinstance(count, int):
                raise TypeError("correctness_count must be an integer")
            metadata["correctness_count"] = count
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": [{"role": "user", "content": prompt}]},
            token_texts(prompt),
            token_texts(recorded) if recorded is not None else None,
            recorded_response=(
                {"role": "assistant", "content": recorded} if recorded is not None else None
            ),
            metadata=metadata,
        )


def _user_text(record: Mapping[str, Any]) -> str:
    problem = record.get("problem")
    if problem is not None and problem != "":
        if not isinstance(problem, str):
            raise TypeError("problem must be text")
        return problem
    messages = record.get("messages")
    if messages is None:
        raise ValueError("problem or the first user message must be non-empty text")
    if not isinstance(messages, list):
        raise TypeError("messages must be a list")
    for item in messages:
        if not isinstance(item, Mapping):
            raise TypeError("messages entries must be objects")
        if item.get("role") != "user":
            continue
        content = item.get("content")
        if isinstance(content, str) and content:
            return content
        if content is not None and not isinstance(content, str):
            raise TypeError("messages content must be text")
    raise ValueError("problem or the first user message must be non-empty text")


def _recorded_generation(value: object) -> tuple[str | None, int]:
    if value is None:
        return None, 0
    if not isinstance(value, list):
        raise TypeError("generations must be a list")
    recorded = None
    for item in value:
        if item is None or item == "":
            continue
        if not isinstance(item, str):
            raise TypeError("generations must be a list of text")
        if recorded is None:
            recorded = item
    return recorded, len(value)


def _row_key(record: Mapping[str, Any], prompt: str) -> str:
    value = record.get("uuid")
    if value is None or value == "":
        return hashlib.sha256(prompt.encode()).hexdigest()
    if not isinstance(value, str):
        raise TypeError("uuid must be text")
    return value


def _remember_text(metadata: dict[str, Any], record: Mapping[str, Any], name: str) -> None:
    value = record.get(name)
    if value is None or value == "":
        return
    if not isinstance(value, str):
        raise TypeError(f"{name} must be text")
    metadata[name] = value


__all__ = ["OpenR1MathNormalization"]
