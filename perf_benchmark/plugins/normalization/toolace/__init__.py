import json
import re
from collections.abc import Mapping
from typing import Any

from perf_benchmark.pipeline.contracts.normalization import (
    RecordNormalizationPlugin,
    TurnDraft,
    compact_json_text,
    parse_record_settings,
    required_text,
    token_texts,
)
from perf_benchmark.plugins import register_plugin

# Same JSON Schema gate as bfcl / toucan, plus ToolACE's `int`.
_SCHEMA_TYPES = {
    **{name: name for name in ("integer", "number", "string", "boolean", "array", "object", "null")},
    "float": "number",
    "double": "number",
    "bool": "boolean",
    "int": "integer",
    "list": "array",
    "tuple": "array",
    "dict": "object",
    "any": "string",
    "Any": "string",
    "char": "string",
    "String": "string",
    "byte": "integer",
    "short": "integer",
    "long": "integer",
    "Bigint": "integer",
    "ArrayList": "array",
    "Array": "array",
    "Queue": "array",
    "Stack": "array",
    "HashMap": "object",
    "Hashtable": "object",
}
_ROLES = {"user": "user", "assistant": "assistant", "tool": "tool"}
# Bracket calls stay in assistant content. This does not build OpenAI tool_calls.
_CALL_TEXT = re.compile(r"\[[^\[\]]*\([^\[\]]*\)[^\[\]]*\]")


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    return parse_record_settings(settings, plugin="toolace")


@register_plugin(
    stage="normalization",
    name="toolace",
    description="Normalize ToolACE ShareGPT rows to OpenAI chat tools and text tool calls",
    settings_parser=parse_settings,
)
class ToolACENormalization(RecordNormalizationPlugin):
    tool_calling_eval = True
    tool_calling_eval_name = "toolace"

    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        system = required_text(record, "system")
        tools = _tools(_function_array(system))
        messages = _messages(record.get("conversations"))
        messages, recorded = _split_recorded(messages)
        parts = [message["content"] for message in messages if message.get("content")]
        parts.append(compact_json_text(tools))
        identifier = f"toolace-{source_order}"
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": messages, "tools": tools},
            token_texts(*parts),
            None if recorded is None else token_texts(recorded["content"]),
            recorded_response=recorded,
            metadata={"dataset": "toolace", "license": "apache-2.0"},
        )


def _function_array(system: str) -> list[Mapping[str, Any]]:
    decoder = json.JSONDecoder()
    start = 0
    while True:
        index = system.find("[", start)
        if index < 0:
            raise ValueError("system must contain a JSON function array")
        try:
            value, _end = decoder.raw_decode(system, index)
        except json.JSONDecodeError:
            start = index + 1
            continue
        if (
            isinstance(value, list)
            and value
            and all(isinstance(item, Mapping) for item in value)
        ):
            return value
        start = index + 1


def _messages(value: object) -> list[dict[str, Any]]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError("conversations must be a JSON list") from exc
    if not isinstance(value, list) or not value:
        raise ValueError("conversations must be a non-empty list")
    messages = []
    for item in value:
        if not isinstance(item, Mapping):
            raise TypeError("conversations must be objects")
        source = item.get("from")
        if not isinstance(source, str) or source not in _ROLES:
            raise ValueError(f"unsupported conversation role: {source}")
        messages.append({"role": _ROLES[source], "content": required_text(item, "value")})
    return messages


def _split_recorded(messages: list[dict[str, Any]]):
    recorded = None
    last = messages[-1]
    if last["role"] == "assistant" and not _CALL_TEXT.search(last["content"]):
        recorded = {"role": "assistant", "content": messages.pop()["content"]}
    if not messages or not any(item["role"] == "user" for item in messages):
        raise ValueError("messages must include a user turn")
    return messages, recorded


def _tools(functions: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    tools = []
    for item in functions:
        function = item.get("function") if item.get("type") == "function" else item
        if not isinstance(function, Mapping):
            raise TypeError("tool function must be an object")
        description = function.get("description", "")
        if not isinstance(description, str):
            raise TypeError("function description must be text")
        parameters = _parameters(function.get("parameters"))
        tools.append({
            "type": "function",
            "function": {
                "name": required_text(function, "name"),
                "description": description,
                "parameters": parameters,
            },
        })
    if not tools:
        raise ValueError("tools must be a non-empty list")
    return tools


def _parameters(value: object) -> dict[str, Any]:
    schema = _schema(value)
    if schema.get("type", "object") != "object":
        raise ValueError("function parameters must describe an object")
    schema["type"] = "object"
    return schema


def _schema(value: object) -> dict[str, Any]:
    value = _json_object(value)
    if not isinstance(value, Mapping):
        raise TypeError("function parameters must be an object")
    result: dict[str, Any] = {}
    for key, item in value.items():
        if key == "properties":
            result["properties"] = _properties(item)
            continue
        if key in {"items", "additionalProperties"}:
            parsed = _json_object(item)
            result[key] = _schema(parsed) if isinstance(parsed, Mapping) else _plain(parsed)
            continue
        if key == "type":
            continue
        result[str(key)] = _plain(item)
    if "type" in value:
        kind = value["type"]
        if not isinstance(kind, str) or kind not in _SCHEMA_TYPES:
            raise ValueError("unsupported parameter type")
        result["type"] = _SCHEMA_TYPES[kind]
    return result


def _properties(value: object) -> dict[str, Any]:
    value = _json_object(value)
    if not isinstance(value, Mapping):
        raise TypeError("function properties must contain schemas")
    properties = {}
    for name, schema in value.items():
        schema = _json_object(schema)
        if not isinstance(schema, Mapping):
            raise TypeError("function properties must contain schemas")
        properties[str(name)] = _schema(schema)
    return properties


def _json_object(value: object) -> object:
    if isinstance(value, str):
        text = value.strip()
        if text[:1] in "[{":
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return value
    return value


def _plain(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    raise TypeError("function parameters must be JSON values")


__all__ = ["ToolACENormalization"]
