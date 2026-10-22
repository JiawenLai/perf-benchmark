import ast
import json
import logging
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

logger = logging.getLogger(__name__)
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


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(
        settings,
        plugin="toucan",
        extra=("config", "max_isl", "max_rows"),
    )
    if parsed.get("config", "SFT") != "SFT":
        raise ValueError("toucan config must be SFT")
    parsed["config"] = "SFT"
    parsed["max_isl"] = _positive(parsed.get("max_isl"), "max_isl")
    parsed["max_rows"] = _positive(parsed.get("max_rows"), "max_rows")
    return parsed


def _positive(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"toucan {name} must be a positive integer")
    return value


@register_plugin(
    stage="normalization",
    name="toucan",
    description="Normalize Toucan-1.5M SFT tool trajectories to OpenAI chat snapshots",
    settings_parser=parse_settings,
)
class ToucanNormalization(RecordNormalizationPlugin):
    tool_calling_eval = True
    tool_calling_eval_name = "toucan"

    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        if source_order >= self.settings["max_rows"]:
            return
        identifier = required_text(record, "uuid")
        subset = required_text(record, "subset_name")
        messages = _messages(_json_field(record.get("messages"), "messages"))
        tools = _tools(_json_field(record.get("tools"), "tools"))
        messages, recorded = _split_recorded(messages)
        parts = _length_parts(messages, tools)
        estimate = _estimate(parts)
        if estimate > self.settings["max_isl"]:
            logger.warning(
                "toucan: skipped source_order=%s uuid=%s reason=max_isl estimate=%s limit=%s",
                source_order,
                identifier,
                estimate,
                self.settings["max_isl"],
            )
            return
        metadata: dict[str, Any] = {
            "dataset": "toucan",
            "config": "SFT",
            "subset_name": subset,
            "isl_estimate": estimate,
            "isl_source": "estimate",
        }
        targets = record.get("target_tools")
        if targets is not None:
            if not isinstance(targets, str) or not targets:
                raise ValueError("target_tools must be non-empty text")
            metadata["target_tools"] = targets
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
    messages: list[dict[str, Any]] = []
    pending: list[str] = []
    call_no = 0
    index = 0
    while index < len(value):
        item = value[index]
        if not isinstance(item, Mapping):
            raise TypeError("messages must be objects")
        role = required_text(item, "role")
        if role == "tool_call":
            calls = []
            while (
                index < len(value)
                and isinstance(value[index], Mapping)
                and value[index].get("role") == "tool_call"
            ):
                call_no += 1
                call = _swift_call(value[index], call_no)
                calls.append(call)
                pending.append(call["id"])
                index += 1
            messages.append({"role": "assistant", "content": "", "tool_calls": calls})
            continue
        if pending and role != "tool_response" and role != "tool":
            raise ValueError("tool_call is missing tool_response")
        if role == "tool_response":
            if not pending:
                raise ValueError("tool_response without a tool_call")
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": pending.pop(0),
                    "content": _content_text(item),
                }
            )
            index += 1
            continue
        if role not in {"system", "user", "assistant", "tool"}:
            raise ValueError(f"unsupported message role: {role}")
        message = _openai_message(item, role)
        if role == "assistant":
            for call in message.get("tool_calls") or []:
                pending.append(call["id"])
        elif role == "tool":
            identifier = message["tool_call_id"]
            if identifier not in pending:
                raise ValueError("unmatched tool result")
            pending.remove(identifier)
        messages.append(message)
        index += 1
    if pending:
        raise ValueError("tool_call is missing tool_response")
    return messages


def _split_recorded(messages: list[dict[str, Any]]):
    recorded = None
    if messages and messages[-1]["role"] == "assistant" and not messages[-1].get("tool_calls"):
        last = messages.pop()
        content = last.get("content") or ""
        if not isinstance(content, str) or not content:
            raise ValueError("final assistant message must have text")
        recorded = {"role": "assistant", "content": content}
    if not messages or not any(item["role"] == "user" for item in messages):
        raise ValueError("messages must include a user turn")
    return messages, recorded


def _swift_call(item: Mapping[str, Any], number: int) -> dict[str, Any]:
    payload = _object_value(item.get("content"), "tool_call")
    return {
        "id": f"call_{number}",
        "type": "function",
        "function": {
            "name": required_text(payload, "name"),
            "arguments": _arguments_text(payload.get("arguments")),
        },
    }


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


def _content_text(item: Mapping[str, Any]) -> str:
    content = item.get("content")
    if not isinstance(content, str):
        raise TypeError("message content must be text")
    return content


def _object_value(value: object, name: str) -> Mapping[str, Any]:
    if isinstance(value, str):
        parsed: object | None
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            parsed = None
        if parsed is None:
            try:
                parsed = ast.literal_eval(value)
            except (SyntaxError, ValueError) as exc:
                raise ValueError(f"{name} must be a JSON object") from exc
        value = parsed
    if not isinstance(value, Mapping):
        raise TypeError(f"{name} must be an object")
    return value


def _arguments_text(value: object) -> str:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError("tool arguments must be a JSON object") from exc
    if not isinstance(value, dict):
        raise TypeError("tool arguments must be a JSON object")
    return compact_json_text(value)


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
        strict = function.get("strict", item.get("strict") if function is not item else None)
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


def _estimate(parts: list[str]) -> int:
    return sum((len(part) + 3) // 4 for part in parts)


__all__ = ["ToucanNormalization"]
