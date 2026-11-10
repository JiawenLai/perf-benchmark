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

# Parquet roles include terminus-2 "agent". The card text also names "tool".
_ROLES = {
    "user": "user",
    "assistant": "assistant",
    "agent": "assistant",
    "system": "system",
    "tool": "tool",
}
_SCHEMA_TYPES = {
    "integer": "integer",
    "number": "number",
    "string": "string",
    "boolean": "boolean",
    "array": "array",
    "object": "object",
    "null": "null",
    "float": "number",
    "double": "number",
    "int": "integer",
    "bool": "boolean",
    "dict": "object",
    "list": "array",
    "tuple": "array",
}
_TEXT_META = (
    "original_source",
    "original_teacher",
    "result",
    "task",
    "episode",
    "trial_name",
    "model",
    "agent",
)
_HELD_BODIES = (
    "instruction",
    "verifier_output",
    "ground_truth",
    "judgment",
    "task_binary",
)


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(
        settings,
        plugin="agenttrove",
        extra=("split", "config", "max_rows"),
    )
    config = parsed.get("config", "default")
    if not isinstance(config, str) or config != "default":
        raise ValueError("agenttrove config must be default")
    split = parsed.get("split", "train")
    if not isinstance(split, str) or split != "train":
        raise ValueError("agenttrove split must be train")
    parsed["config"] = config
    parsed["split"] = split
    parsed["max_rows"] = _required_positive(parsed.get("max_rows"), "agenttrove max_rows")
    return parsed


def _required_positive(value: object, name: str) -> int:
    if value is None:
        raise ValueError(f"{name} is required")
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


@register_plugin(
    stage="normalization",
    name="agenttrove",
    description="Normalize AgentTrove trajectories to chat messages without executing commands",
    settings_parser=parse_settings,
)
class AgentTroveNormalization(RecordNormalizationPlugin):
    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        max_rows = self.settings["max_rows"]
        if source_order >= max_rows:
            return
        # conversations is the parquet column. Command text stays in message
        # content. task_binary, verifier output, and tools are not executed.
        messages, recorded, held_tools = _conversation(record)
        tools = _optional_tools(record.get("tools"))
        identifier = f"agenttrove/{self.settings['split']}/{source_order}"
        metadata: dict[str, Any] = {
            "dataset": "agenttrove",
            "split": self.settings["split"],
            "config": self.settings["config"],
            "license": "apache-2.0",
        }
        for name in _TEXT_META:
            _remember_text(metadata, record, name)
        source_split = record.get("split")
        if source_split not in (None, ""):
            if not isinstance(source_split, str):
                raise TypeError("split must be text")
            metadata["source_split"] = source_split
        if held_tools:
            metadata["held_tool_messages"] = held_tools
        for name in _HELD_BODIES:
            if _present(record.get(name)):
                metadata[f"{name}_present"] = True
        request: dict[str, Any] = {"messages": messages}
        parts = [message["content"] for message in messages if message.get("content")]
        if tools is not None:
            request["tools"] = tools
            parts.append(compact_json_text(tools))
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            request,
            token_texts(*parts),
            token_texts(recorded["content"]) if recorded is not None else None,
            recorded_response=recorded,
            metadata=metadata,
        )


def _conversation(
    record: Mapping[str, Any],
) -> tuple[list[dict[str, str]], dict[str, str] | None, int]:
    raw = record.get("conversations")
    if not isinstance(raw, list) or not raw:
        raise ValueError("conversations must be a non-empty list")
    messages: list[dict[str, str]] = []
    held_tools = 0
    for item in raw:
        if not isinstance(item, Mapping):
            raise TypeError("conversations entries must be objects")
        role = item.get("role")
        if not isinstance(role, str) or role not in _ROLES:
            raise ValueError("conversations role must be user, assistant, agent, system, or tool")
        content = item.get("content")
        if not isinstance(content, str) or not content:
            raise ValueError("conversations content must be non-empty text")
        mapped = _ROLES[role]
        if mapped == "tool":
            call_id = item.get("tool_call_id")
            if not isinstance(call_id, str) or not call_id:
                held_tools += 1
                continue
            messages.append({"role": "tool", "content": content, "tool_call_id": call_id})
            continue
        messages.append({"role": mapped, "content": content})
    recorded = None
    if messages and messages[-1]["role"] == "assistant":
        recorded = messages.pop()
    if not any(message["role"] == "user" for message in messages):
        raise ValueError("conversations must include a user message")
    return messages, recorded, held_tools


def _optional_tools(value: object) -> list[dict[str, Any]] | None:
    if value is None or value == "" or value == []:
        return None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError("tools must be a JSON list") from exc
    return _tools(value)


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
        tools.append({
            "type": "function",
            "function": {
                "name": required_text(function, "name"),
                "description": description,
                "parameters": _parameters(function.get("parameters")),
            },
        })
    return tools


def _parameters(value: object) -> dict[str, Any]:
    schema = _schema(value)
    if schema.get("type") != "object":
        raise ValueError("function parameters must describe an object")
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
    else:
        result["type"] = "object"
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


def _remember_text(metadata: dict[str, Any], record: Mapping[str, Any], name: str) -> None:
    value = record.get(name)
    if value is None or value == "":
        return
    if not isinstance(value, str):
        raise TypeError(f"{name} must be text")
    metadata[name] = value


def _present(value: object) -> bool:
    if value is None or value == "" or value == b"":
        return False
    if isinstance(value, (str, bytes)):
        return True
    raise TypeError("held source fields must be text or bytes")


__all__ = ["AgentTroveNormalization"]
