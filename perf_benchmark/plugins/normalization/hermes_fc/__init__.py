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

# Same JSON Schema gate as bfcl / toucan / toolace (#45).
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
_ROLES = {"system": "system", "human": "user", "gpt": "assistant"}
_TOOLS_XML = re.compile(r"<tools>.*?</tools>", re.DOTALL)
_TEXT_META = ("category", "subcategory", "task")


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(settings, plugin="hermes_fc", extra=("config",))
    if parsed.get("config", "func_calling_singleturn") != "func_calling_singleturn":
        raise ValueError("hermes_fc config must be func_calling_singleturn")
    parsed["config"] = "func_calling_singleturn"
    return parsed


@register_plugin(
    stage="normalization",
    name="hermes_fc",
    description="Normalize Hermes single-turn function calls to OpenAI tools and text tool calls",
    settings_parser=parse_settings,
)
class HermesFCNormalization(RecordNormalizationPlugin):
    tool_calling_eval = True
    tool_calling_eval_name = "hermes_fc"

    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        del source_order
        identifier = required_text(record, "id")
        tools = _tools(_load_tools(record.get("tools")))
        messages = _strip_tools_xml(_messages(record.get("conversations")))
        messages, recorded = _split_recorded(messages)
        parts = [message["content"] for message in messages if message.get("content")]
        parts.append(compact_json_text(tools))
        metadata: dict[str, Any] = {
            "dataset": "hermes_fc",
            "config": "func_calling_singleturn",
            "license": "apache-2.0",
        }
        for name in _TEXT_META:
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
            {"messages": messages, "tools": tools},
            token_texts(*parts),
            None if recorded is None else token_texts(recorded["content"]),
            recorded_response=recorded,
            metadata=metadata,
        )


def _load_tools(value: object) -> object:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError("tools must be a JSON list") from exc
    if isinstance(value, list):
        return value
    raise TypeError("tools must be a JSON string")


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


def _strip_tools_xml(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop the system <tools> block once those tools are emitted on the request."""
    kept = []
    for message in messages:
        if message["role"] != "system":
            kept.append(message)
            continue
        content = message["content"]
        if "<tools>" in content or "</tools>" in content:
            if content.count("<tools>") != content.count("</tools>"):
                raise ValueError("system tools block is not closed")
            content = _TOOLS_XML.sub("", content).strip()
        if content:
            kept.append({"role": "system", "content": content})
    return kept


def _split_recorded(messages: list[dict[str, Any]]):
    # <tool_call> text stays in assistant content. Do not build OpenAI tool_calls.
    if not messages:
        raise ValueError("messages must include a user turn")
    recorded = None
    last = messages[-1]
    if last["role"] == "assistant" and "<tool_call>" not in last["content"]:
        recorded = {"role": "assistant", "content": messages.pop()["content"]}
    if not messages or not any(item["role"] == "user" for item in messages):
        raise ValueError("messages must include a user turn")
    return messages, recorded


def _tools(functions: object) -> list[dict[str, Any]]:
    if not isinstance(functions, list) or not functions:
        raise ValueError("tools must be a non-empty list")
    tools = []
    for item in functions:
        if not isinstance(item, Mapping):
            raise TypeError("tools must be objects")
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


__all__ = ["HermesFCNormalization"]
