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

_ROLES = frozenset({"system", "user", "assistant"})
_SPLITS = frozenset({"validation", "train"})
_TIES = frozenset({"skip", "response1", "response2"})


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(
        settings,
        plugin="helpsteer3",
        extra=("config", "split", "on_tie", "max_rows"),
    )
    if parsed.get("config", "preference") != "preference":
        raise ValueError("helpsteer3 config must be preference")
    parsed["config"] = "preference"
    split = parsed.get("split", "validation")
    if not isinstance(split, str) or split not in _SPLITS:
        raise ValueError("helpsteer3 split must be validation or train")
    parsed["split"] = split
    on_tie = parsed.get("on_tie", "skip")
    if not isinstance(on_tie, str) or on_tie not in _TIES:
        raise ValueError("helpsteer3 on_tie must be skip, response1, or response2")
    parsed["on_tie"] = on_tie
    parsed["max_rows"] = _max_rows(parsed.get("max_rows"), required=split == "train")
    return parsed


def _max_rows(value: object, *, required: bool) -> int | None:
    if value is None:
        if required:
            raise ValueError("helpsteer3 train requires max_rows")
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError("helpsteer3 max_rows must be a positive integer")
    return value


@register_plugin(
    stage="normalization",
    name="helpsteer3",
    description="Normalize HelpSteer3 preference context and record the preferred response",
    settings_parser=parse_settings,
)
class HelpSteer3Normalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        max_rows = self.settings["max_rows"]
        if max_rows is not None and source_order >= max_rows:
            return
        messages = _messages(record.get("context"))
        response1 = required_text(record, "response1")
        response2 = required_text(record, "response2")
        score = _score(record.get("overall_preference"))
        domain = required_text(record, "domain")
        language = required_text(record, "language")
        individual = _individual(record.get("individual_preference"))
        if score < 0:
            chosen_name = "response1"
        elif score > 0:
            chosen_name = "response2"
        else:
            chosen_name = self.settings["on_tie"]
            if chosen_name == "skip":
                return
        chosen = response1 if chosen_name == "response1" else response2
        identifier = f"helpsteer3/preference/{self.settings['split']}/{source_order}"
        metadata: dict[str, Any] = {
            "dataset": "helpsteer3",
            "config": "preference",
            "split": self.settings["split"],
            "license": "cc-by-4.0",
            "domain": domain,
            "language": language,
            "overall_preference": score,
            "chosen": chosen_name,
        }
        if individual is not None:
            metadata["individual_preference"] = individual
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": messages},
            token_texts(*(message["content"] for message in messages)),
            token_texts(chosen),
            recorded_response={"role": "assistant", "content": chosen},
            metadata=metadata,
        )


def _messages(value: object) -> list[dict[str, str]]:
    if not isinstance(value, list):
        raise TypeError("context must be a non-empty list")
    if not value:
        raise ValueError("context must be a non-empty list")
    messages = []
    saw_user = False
    for item in value:
        if not isinstance(item, Mapping):
            raise TypeError("context messages must be objects")
        role = required_text(item, "role")
        if role not in _ROLES:
            raise ValueError("context role must be system, user, or assistant")
        content = required_text(item, "content")
        if role == "user":
            saw_user = True
        messages.append({"role": role, "content": content})
    if not saw_user:
        raise ValueError("context must include a user message")
    return messages


def _individual(value: object) -> object | None:
    if value is None:
        return None
    return _json_value(value)


def _json_value(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    if isinstance(value, bool) or value is None or isinstance(value, (str, int, float)):
        return value
    raise TypeError("individual_preference must be JSON values")


def _score(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("overall_preference must be an integer")
    if value < -3 or value > 3:
        raise ValueError("overall_preference must be from -3 to 3")
    return value


__all__ = ["HelpSteer3Normalization"]
