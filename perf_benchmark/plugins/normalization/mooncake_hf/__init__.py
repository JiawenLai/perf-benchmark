"""Split one HF trajectory into recorded-prefix chat snapshots.

This is the opt-in ``mooncake_hf`` path for AIPerf #1561
(``trajectory_to_mooncake``, merge ``15585512a97840d8bb38966121aaa96326b48711``).
It is not FAST'25 ``normalization/mooncake`` hash-512 completion replay.
"""

from collections.abc import Mapping
from typing import Any

import orjson

from perf_benchmark.pipeline.contracts.normalization import (
    RecordNormalizationPlugin,
    TurnDraft,
    compact_json_text,
    parse_record_settings,
    token_texts,
)
from perf_benchmark.plugins import register_plugin

MAPPING_TARGETS = ("session_id", "messages", "tools", "output_length", "extra")
_EXTRA_PREFIX = "extra."
_OWNED_BY_REQUEST = frozenset({"messages", "input", "model", "tools"})
_EXECUTOR_OWNED = ("max_tokens", "max_completion_tokens", "stream", "stream_options")


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(
        settings, plugin="mooncake_hf", extra=("field_mapping", "filters"),
    )
    parsed["field_mapping"] = _parse_mapping(parsed.get("field_mapping"))
    parsed["filters"] = _parse_filters(parsed.get("filters"))
    return parsed


def _parse_mapping(value: object) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise TypeError("mooncake_hf field_mapping must be an object")
    mapping: dict[str, str] = {}
    for target, source in value.items():
        if not isinstance(target, str):
            raise TypeError("mooncake_hf field_mapping targets must be strings")
        if target not in MAPPING_TARGETS and not (
            target.startswith(_EXTRA_PREFIX) and len(target) > len(_EXTRA_PREFIX)
        ):
            raise ValueError(f"unknown mooncake_hf field_mapping target: {target}")
        mapping[target] = _dotted_path(source, f"mooncake_hf field_mapping {target}")
    return mapping


def _parse_filters(value: object) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise TypeError("mooncake_hf filters must be an object")
    filters: dict[str, str] = {}
    for path, expected in value.items():
        filters[_dotted_path(path, "mooncake_hf filter path")] = _filter_spelling(expected)
    return filters


def _dotted_path(value: object, name: str) -> str:
    if not isinstance(value, str) or not value or any(not part for part in value.split(".")):
        raise ValueError(f"{name} must be a dotted source path")
    return value


def _filter_spelling(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError(
            "mooncake_hf filter values must be strings "
            "(quote numbers and booleans; matching is case-sensitive)"
        )
    return value


@register_plugin(
    stage="normalization",
    name="mooncake_hf",
    description="Split one HF trajectory into recorded-prefix chat snapshots at each assistant",
    settings_parser=parse_settings,
)
class MooncakeHFNormalization(RecordNormalizationPlugin):
    def __init__(self, settings: object) -> None:
        super().__init__(settings)
        self._seen_session_ids: set[str] = set()

    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        if not _row_matches(record, self.settings.get("filters") or {}):
            return
        mapped = _map_row(record, self.settings.get("field_mapping") or {})
        session_id = _session_id(mapped.get("session_id"), source_order)
        if session_id in self._seen_session_ids:
            raise ValueError(f"session {session_id!r}: duplicate session_id")
        try:
            drafts = _turns(mapped, session_id)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"session {session_id!r}: {exc}") from exc
        self._seen_session_ids.add(session_id)
        yield from drafts


def _row_matches(row: Mapping[str, Any], filters: Mapping[str, str]) -> bool:
    for path, expected in filters.items():
        if not _matches_filter(_source_value(row, path), expected):
            return False
    return True


def _matches_filter(value: Any, expected: str) -> bool:
    if str(value) == expected:
        return True
    try:
        return orjson.dumps(value).decode() == expected
    except (TypeError, orjson.JSONEncodeError):
        return False


def _map_row(row: Mapping[str, Any], mapping: Mapping[str, str]) -> dict[str, Any]:
    mapped = {
        target: _source_value(row, mapping[target]) if target in mapping else row.get(target)
        for target in MAPPING_TARGETS
    }
    extra = _decode_json(mapped.get("extra"), "extra")
    if extra is not None and not isinstance(extra, dict):
        raise ValueError("extra must decode to an object")
    extra = dict(extra or {})
    for target, source in mapping.items():
        if not target.startswith(_EXTRA_PREFIX):
            continue
        value = _source_value(row, source)
        if value is not None:
            extra[target[len(_EXTRA_PREFIX):]] = value
    mapped["extra"] = extra
    return mapped


def _session_id(value: object, source_order: int) -> str:
    if value is None:
        return f"hf-row-{source_order}"
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if not isinstance(value, str) or not value:
        raise ValueError("session_id must be a nonempty string or integer")
    return value


def _turns(row: Mapping[str, Any], session_id: str) -> list[TurnDraft]:
    """One chat snapshot of the messages strictly before each assistant."""
    messages = _messages(_decode_json(row.get("messages"), "messages"))
    tools, output_length, extra, length_source = _parameters(row)
    boundaries = [index for index, message in enumerate(messages) if message.get("role") == "assistant"]
    if not boundaries:
        raise ValueError("messages contains no assistant generation boundaries")
    if boundaries[0] == 0:
        raise ValueError("message 0: assistant has an empty input prefix")
    drafts = []
    for ordinal, index in enumerate(boundaries):
        prefix = messages[:index]
        request: dict[str, Any] = {"messages": prefix}
        if tools is not None:
            request["tools"] = tools
        if extra:
            request.update(extra)
        drafts.append(TurnDraft(
            session_id,
            f"{session_id}:turn-{ordinal + 1}",
            ordinal,
            request,
            _input_tokens(prefix, tools),
            None,
            input_kind="chat",
            context_mode="snapshot",
            requested_output_tokens=output_length,
            metadata={
                "dataset": "mooncake_hf",
                "assistant_responses": "recorded",
                "output_length_scope": "trajectory",
                "output_length_source": length_source,
                "trajectory_step": ordinal,
                "trajectory_steps": len(boundaries),
            },
        ))
    return drafts


def _parameters(row: Mapping[str, Any]) -> tuple[Any, int | None, dict[str, Any], str]:
    params = _decode_json(row.get("extra"), "extra")
    if params is not None and not isinstance(params, dict):
        raise ValueError("extra must decode to an object")
    params = _drop_null_fields(dict(params or {}))
    if not isinstance(params, dict):
        raise ValueError("extra must decode to an object")
    if keys := _OWNED_BY_REQUEST.intersection(params):
        raise ValueError(f"extra must not override {sorted(keys)}")
    output_length = row.get("output_length")
    source = "output_length"
    if output_length is None:
        output_length = params.get("max_tokens")
        source = "max_tokens"
    if output_length is None:
        output_length = params.get("max_completion_tokens")
        source = "max_completion_tokens"
    if output_length is None:
        source = "executor"
    elif isinstance(output_length, bool) or not isinstance(output_length, int) or output_length <= 0:
        raise ValueError("output_length must be a positive integer")
    for key in _EXECUTOR_OWNED:
        params.pop(key, None)
    tools = _drop_null_fields(_decode_json(row.get("tools"), "tools"))
    if tools is not None and (
        not isinstance(tools, list) or not all(isinstance(item, dict) for item in tools)
    ):
        raise ValueError("tools must be a list of objects")
    return tools, output_length, params, source


def _messages(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not value:
        raise ValueError("messages must be a nonempty list of messages")
    messages = []
    for index, raw in enumerate(value):
        if not isinstance(raw, dict):
            raise ValueError(f"message {index}: expected an object")
        message = _drop_null_fields(raw)
        calls = message.get("tool_calls")
        if calls:
            if not isinstance(calls, list) or not all(isinstance(call, dict) for call in calls):
                raise ValueError(f"message {index}: tool_calls must be an array of objects")
            message["tool_calls"] = [
                {key: item for key, item in call.items() if key != "index"} for call in calls
            ]
        messages.append(message)
    return messages


def _input_tokens(messages: list[dict[str, Any]], tools: object) -> Any:
    parts: list[str] = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            if content:
                parts.append(content)
        elif content is not None:
            parts.append(compact_json_text(content))
        for call in message.get("tool_calls") or []:
            function = call.get("function") if isinstance(call, dict) else None
            arguments = function.get("arguments") if isinstance(function, dict) else None
            if isinstance(arguments, str) and arguments:
                parts.append(arguments)
            elif arguments is not None:
                parts.append(compact_json_text(arguments))
    if tools is not None:
        parts.append(compact_json_text(tools))
    if not parts:
        return 0
    return token_texts(*parts)


def _drop_null_fields(value: Any) -> Any:
    """Omit null object fields. Null list items and JSON strings stay."""
    if isinstance(value, dict):
        return {key: _drop_null_fields(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [_drop_null_fields(item) for item in value]
    return value


def _decode_json(value: Any, label: str) -> Any:
    if not isinstance(value, str):
        return value
    try:
        return orjson.loads(value)
    except orjson.JSONDecodeError as exc:
        raise ValueError(f"{label} must be JSON") from exc


def _source_value(row: Mapping[str, Any], path: str) -> Any:
    """Resolve a dotted path, decoding JSON objects while descending."""
    value: Any = row
    for part in path.split("."):
        value = _decode_json(value, path)
        if not isinstance(value, dict) or part not in value:
            raise ValueError(f"source path {path!r} does not exist")
        value = value[part]
    return value


__all__ = ["MAPPING_TARGETS", "MooncakeHFNormalization", "parse_settings"]
