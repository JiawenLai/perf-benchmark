from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.plugins.normalization._support import (
    AdapterNormalization,
    Draft,
    combine_tokens,
    compact_json_text,
    message_tokens,
    parse_created,
    required_text,
    setting_bool,
    token_texts,
)


class OpenAIMessagesNormalization(AdapterNormalization):
    def normalize_record(
        self,
        record: Mapping[str, Any],
        source_order: int,
        settings: Mapping[str, Any],
    ):
        del source_order
        if setting_bool(settings, "live_continuation"):
            raise ValueError("openai-messages does not support live_continuation")
        identifier = required_text(record, "id")
        source_session = required_text(record, "token_name")
        created = parse_created(record.get("created"))
        messages = record.get("messages")
        if not isinstance(messages, list) or not messages or not all(
            isinstance(item, Mapping) for item in messages
        ):
            raise ValueError("messages must be a non-empty object array")
        request: dict[str, object] = {"messages": messages}
        tools = record.get("tools")
        if tools is not None:
            if not isinstance(tools, list) or not all(
                isinstance(item, Mapping) for item in tools
            ):
                raise TypeError("tools must be an object array")
            request["tools"] = tools
        if record.get("tool_choice") is not None:
            request["tool_choice"] = record["tool_choice"]
        if any(message.get("token_count") is not None for message in messages):
            input_tokens = combine_tokens(*(
                message_tokens(message, _message_text(message))
                for message in messages
            ))
            request_extras = {
                name: request[name]
                for name in ("tools", "tool_choice")
                if name in request
            }
            if request_extras:
                input_tokens = combine_tokens(
                    input_tokens,
                    token_texts(compact_json_text(request_extras)),
                )
        else:
            input_tokens = token_texts(compact_json_text(request))
        response = record.get("response_body_content")
        output_tokens = (
            token_texts(
                response if isinstance(response, str) else compact_json_text(response)
            )
            if response is not None else None
        )
        multi_turn = setting_bool(settings, "multi_turn")
        yield Draft(
            source_session if multi_turn else identifier,
            identifier,
            _epoch_microseconds(created) if multi_turn else 0,
            request,
            input_tokens,
            output_tokens,
            created_at=created,
            metadata={"source_session_id": source_session},
        )


def _epoch_microseconds(value: datetime) -> int:
    return int(value.timestamp()) * 1_000_000 + value.microsecond


def _message_text(message: Mapping[str, Any]) -> str:
    content = message.get("content")
    return content if isinstance(content, str) else compact_json_text(message)


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "openai-messages",
        "normalization",
        OpenAIMessagesNormalization,
        "Normalize OpenAI message request snapshots",
    ))


__all__ = ["OpenAIMessagesNormalization", "register"]
