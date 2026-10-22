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

_SUBSETS = {"simple": "simple_", "live_simple": "live_simple_"}
_SCHEMA_TYPES = {
    **{name: name for name in ("integer", "number", "string", "boolean", "array", "object", "null")},
    "float": "number", "double": "number", "bool": "boolean",
    "list": "array", "tuple": "array", "dict": "object",
    "any": "string", "Any": "string", "char": "string", "String": "string",
    "byte": "integer", "short": "integer", "long": "integer", "Bigint": "integer",
    "ArrayList": "array", "Array": "array", "Queue": "array", "Stack": "array",
    "HashMap": "object", "Hashtable": "object",
}


def parse_settings(settings: dict[str, Any]) -> dict[str, Any]:
    parsed = parse_record_settings(settings, plugin="bfcl", extra=("subset",))
    subset = parsed.get("subset")
    if subset not in _SUBSETS:
        raise ValueError("bfcl subset must be simple or live_simple")
    return parsed


@register_plugin(
    stage="normalization",
    name="bfcl",
    description="Normalize BFCL v3 simple and live_simple function-calling rows",
    settings_parser=parse_settings,
)
class BFCLNormalization(RecordNormalizationPlugin):
    tool_calling_eval = True
    tool_calling_eval_name = "bfcl"

    def normalize_record(self, record: Mapping[str, Any], source_order: int):
        del source_order
        subset = self.settings["subset"]
        identifier = required_text(record, "id")
        if not identifier.startswith(_SUBSETS[subset]):
            raise ValueError(f"bfcl id does not match subset {subset}")
        messages = _user_messages(record.get("question"))
        tools = _tools(record.get("function"))
        yield TurnDraft(
            identifier,
            f"{identifier}:turn-1",
            0,
            {"messages": messages, "tools": tools},
            token_texts(*(message["content"] for message in messages), compact_json_text(tools)),
            None,
            metadata={"dataset": "bfcl", "subset": subset},
        )


def _user_messages(question: object) -> list[dict[str, str]]:
    if not isinstance(question, list) or len(question) != 1 or not isinstance(question[0], list):
        raise ValueError("bfcl simple subset question must be one turn")
    messages = []
    for item in question[0]:
        if not isinstance(item, Mapping):
            raise TypeError("bfcl question messages must be objects")
        role = required_text(item, "role")
        if role != "user":
            raise ValueError("bfcl simple subset only accepts user messages")
        messages.append({"role": "user", "content": required_text(item, "content")})
    if not messages:
        raise ValueError("bfcl question turn must contain a user message")
    return messages


def _tools(functions: object) -> list[dict[str, object]]:
    if not isinstance(functions, list) or not functions:
        raise ValueError("function must be a non-empty list")
    tools = []
    for item in functions:
        if not isinstance(item, Mapping):
            raise TypeError("function docs must be objects")
        description = item.get("description", "")
        if not isinstance(description, str):
            raise TypeError("function description must be text")
        parameters = item.get("parameters")
        if not isinstance(parameters, Mapping):
            raise TypeError("function parameters must be an object")
        parameters = _schema(parameters)
        if parameters.get("type", "object") != "object":
            raise ValueError("function parameters must describe an object")
        parameters["type"] = "object"
        tools.append({
            "type": "function",
            "function": {
                "name": required_text(item, "name"),
                "description": description,
                "parameters": parameters,
            },
        })
    return tools


def _schema(value: Mapping[str, object]) -> dict[str, object]:
    # Visit schema positions only: defaults/enums can contain literal "type" keys.
    result = {str(key): _plain(item) for key, item in value.items()}
    if "type" in value:
        kind = value["type"]
        if not isinstance(kind, str) or kind not in _SCHEMA_TYPES:
            raise ValueError("unsupported BFCL parameter type")
        result["type"] = _SCHEMA_TYPES[kind]
    if "properties" in value:
        properties = value["properties"]
        if not isinstance(properties, Mapping) or not all(isinstance(item, Mapping) for item in properties.values()):
            raise TypeError("function properties must contain schemas")
        result["properties"] = {str(name): _schema(item) for name, item in properties.items()}
    for name in ("items", "additionalProperties"):
        if isinstance(value.get(name), Mapping):
            result[name] = _schema(value[name])
    return result


def _plain(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    raise TypeError("function parameters must be JSON values")


__all__ = ["BFCLNormalization"]
