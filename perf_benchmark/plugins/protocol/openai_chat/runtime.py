"""OpenAI Chat Plugin runtime — reuses shared OpenAI-compatible stack."""

from perf_benchmark.plugins.protocol.common.chat_runtime import (
    FirstOutputReceived,
    OpenAIChatClient,
    OpenAIChatDecoder,
    OpenAIChatEncoder,
    OpenAIChatTarget,
    ResponseCompleted,
    ResponseEvent,
    TextDelta,
    ToolCallDelta,
    UsageReceived,
    _plain,
    _usage_events,
)

__all__ = [
    "FirstOutputReceived",
    "OpenAIChatClient",
    "OpenAIChatDecoder",
    "OpenAIChatEncoder",
    "OpenAIChatTarget",
    "ResponseCompleted",
    "ResponseEvent",
    "TextDelta",
    "ToolCallDelta",
    "UsageReceived",
    "_plain",
    "_usage_events",
]
