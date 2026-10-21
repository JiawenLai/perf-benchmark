import json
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

_SCHEMA_TYPES = {
    **{
        name: name for name in ("integer", "number", "string", "boolean", "array", "object", "null")
    },
    "float": "number",
    "double": "number",
    "bool": "boolean",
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
_ROLES = {"system", "user", "assistant", "tool"}


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(settings, plugin="nemotron_agentic", extra=("split",))
    if parsed.get("split", "interactive_agent") != "interactive_agent":
        raise ValueError("nemotron_agentic split must be interactive_agent")
    parsed["split"] = "interactive_agent"
    return parsed


@register_plugin(
    stage="normalization",
    name="nemotron_agentic",
    description="Normalize Nemotron-Agentic interactive_agent trajectories to OpenAI chat",
    settings_parser=parse_settings,
)
class NemotronAgenticNormalization(RecordNormalizationPlugin):
    tool_calling_eval = True
    tool_calling_eval_name = "nemotron_agentic"

    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        del source_order
        identifier = required_text(record, "uuid")
        messages = _messages(_json_field(record.get("messages"), "messages"))
        tools = _tools(_json_field(record.get("tools"), "tools"))
        messages, recorded = _split_recorded(messages)
        if recorded is None:
            raise ValueError("interactive_agent trajectory must end with an assistant answer")
        metadata: dict[str, Any] = {
            "dataset": "nemotron_agentic",
            "split": "interactive_agent",
            "license": _license(record.get("license")),
            "used_in": _used_in(record.get("used_in")),
        }
        reasoning = record.get("reasoning")
        if reasoning is not None:
            if not isinstance(reasoning, str) or not reasoning:
                raise ValueError("reasoning must be non-empty text")
            metadata["reasoning"] = reasoning
        parts = _length_parts(messages, tools)
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": messages, "tools": tools},
            token_texts(*parts),
            token_texts(recorded["content"]),
            recorded_response=recorded,
            metadata=metadata,
        )


def _license(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("license must be non-empty text")
    return value


def _used_in(value: object) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise TypeError("used_in must be a list of text")
    return list(value)


def _json_field(value: object, name: str) -> object:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{name} must be JSON") from exc
    return value


def _messages(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not value:
        raise ValueError("messages must be a non-empty list")
    messages = []
    pending: list[str] = []
    for item in value:
        if not isinstance(item, Mapping):
            raise TypeError("messages must be objects")
        role = required_text(item, "role")
        if role not in _ROLES:
            raise ValueError(f"unsupported message role: {role}")
        if pending and role != "tool":
            raise ValueError("tool_call is missing tool result")
        message = _openai_message(item, role)
        if role == "assistant":
            pending.extend(call["id"] for call in message.get("tool_calls") or [])
        elif role == "tool":
            identifier = message["tool_call_id"]
            if identifier not in pending:
                raise ValueError("unmatched tool result")
            pending.remove(identifier)
        messages.append(message)
    if pending:
        raise ValueError("tool_call is missing tool result")
    return messages


def _openai_message(item: Mapping[str, Any], role: str) -> dict[str, Any]:
    content = item.get("content")
    if content is None:
        content = ""
    if not isinstance(content, str):
        raise TypeError("message content must be text")
    message: dict[str, Any] = {"role": role, "content": content}
    if role == "tool":
        message["tool_call_id"] = required_text(item, "tool_call_id")
    calls = item.get("tool_calls")
    if calls is not None:
        if role != "assistant" or not isinstance(calls, list) or not calls:
            raise TypeError("tool_calls must be a non-empty list on an assistant message")
        message["tool_calls"] = [_openai_call(call) for call in calls]
    return message


def _openai_call(call: object) -> dict[str, Any]:
    if not isinstance(call, Mapping):
        raise TypeError("tool_calls must be objects")
    function = call.get("function")
    if not isinstance(function, Mapping):
        raise TypeError("tool call function must be an object")
    if call.get("type") not in (None, "function"):
        raise ValueError("tool call type must be function")
    return {
        "id": required_text(call, "id"),
        "type": "function",
        "function": {
            "name": required_text(function, "name"),
            "arguments": _arguments_text(function.get("arguments")),
        },
    }


def _arguments_text(value: object) -> str:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError("tool arguments must be a JSON object") from exc
    if not isinstance(value, dict):
        raise TypeError("tool arguments must be a JSON object")
    return compact_json_text(value)


def _split_recorded(messages: list[dict[str, Any]]):
    recorded = None
    if messages and messages[-1]["role"] == "assistant" and not messages[-1].get("tool_calls"):
        last = messages.pop()
        content = last.get("content") or ""
        if not content:
            raise ValueError("final assistant message must have text")
        recorded = {"role": "assistant", "content": content}
    if not messages or not any(item["role"] == "user" for item in messages):
        raise ValueError("messages must include a user turn")
    return messages, recorded


def _tools(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not value:
        raise ValueError("tools must be a non-empty list")
    tools = []
    for item in value:
        if not isinstance(item, Mapping):
            raise TypeError("tools must be objects")
        function = item.get("function") if item.get("type") == "function" else item
        if not isinstance(function, Mapping):
            raise TypeError("tool function must be an object")
        description = function.get("description", "")
        if not isinstance(description, str):
            raise TypeError("function description must be text")
        parameters = _parameters(function.get("parameters"))
        tool = {
            "type": "function",
            "function": {
                "name": required_text(function, "name"),
                "description": description,
                "parameters": parameters,
            },
        }
        strict = function.get("strict")
        if strict is None and function is not item:
            strict = item.get("strict")
        if strict is not None:
            if not isinstance(strict, bool):
                raise TypeError("tool strict must be boolean")
            tool["function"]["strict"] = strict
        tools.append(tool)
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


def _length_parts(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> list[str]:
    parts = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, str) and content:
            parts.append(content)
        for call in message.get("tool_calls") or []:
            arguments = call["function"]["arguments"]
            if arguments:
                parts.append(arguments)
    parts.append(compact_json_text(tools))
    return parts


__all__ = ["NemotronAgenticNormalization"]
