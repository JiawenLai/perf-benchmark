"""openai-conversation Dataset Plugin."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from perf_benchmark.plugins.dataset.contract import ConversationDatasetPlugin, nonempty_text


class OpenAIConversationDatasetPlugin(ConversationDatasetPlugin):
    profile = "openai-conversation"
    unit_kinds = ("session",)

    def conversation_pairs(
        self, row: Mapping[str, Any], source_ref: str
    ) -> tuple[tuple[str, str | None], ...]:
        messages = row.get("messages")
        if not isinstance(messages, list) or len(messages) < 2 or len(messages) % 2:
            raise ValueError(f"{source_ref}: messages must contain user/assistant pairs")
        pairs = []
        for index in range(0, len(messages), 2):
            user, assistant = messages[index : index + 2]
            if not isinstance(user, Mapping) or user.get("role") != "user":
                raise ValueError(f"{source_ref}: expected user message at {index}")
            if not isinstance(assistant, Mapping) or assistant.get("role") != "assistant":
                raise ValueError(f"{source_ref}: expected assistant message at {index + 1}")
            pairs.append(
                (
                    nonempty_text(user.get("content"), "user content"),
                    nonempty_text(assistant.get("content"), "assistant content"),
                )
            )
        return tuple(pairs)


PLUGIN = OpenAIConversationDatasetPlugin()
DESCRIPTOR = PLUGIN.descriptor()
PROFILE_DEFINITION = PLUGIN.profile_definition


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "OpenAIConversationDatasetPlugin",
    "DESCRIPTOR",
    "PLUGIN",
    "PROFILE_DEFINITION",
    "register",
]
