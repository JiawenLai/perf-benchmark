from __future__ import annotations

import hashlib
from collections.abc import Mapping

from perf_benchmark.core.models import ChatInput, Message, NormalizedRequest
from perf_benchmark.datasets.readers import RawRecord


class ConversationTurnReader:
    def __init__(self, reader, *, recipe: str, context_mode: str) -> None:
        if recipe != "sharegpt-multi":
            raise ValueError(f"unsupported conversation recipe: {recipe}")
        if context_mode not in {"recorded", "append-actual"}:
            raise ValueError(f"unsupported conversation context: {context_mode}")
        self.reader = reader
        self.recipe = recipe
        self.context_mode = context_mode
        self.name = f"conversation-turn:{recipe}:{context_mode}:{reader.name}"
        self.version = f"1:{reader.version}"

    def read(self, source):
        for raw in self.reader.read(source):
            yield from self._sharegpt(raw)

    def _sharegpt(self, raw: RawRecord):
        if not isinstance(raw.value, Mapping):
            raise ValueError(f"{raw.source_ref}: expected a conversation object")
        row = raw.value
        turns = row.get("conversations")
        if not isinstance(turns, list) or len(turns) < 2 or len(turns) % 2:
            raise ValueError(
                f"{raw.source_ref}: conversations must contain complete pairs"
            )
        value = row.get("id")
        conversation_id = (
            _stable_id(raw.source_ref) if value in (None, "") else str(value)
        )
        history: list[dict[str, str]] = []
        for ordinal in range(len(turns) // 2):
            user = _turn_text(turns[ordinal * 2])
            answer = _turn_text(turns[ordinal * 2 + 1])
            current = {"role": "user", "content": user}
            messages = [*history, current] if self.context_mode == "recorded" else [current]
            yield RawRecord(
                {
                    "id": f"{conversation_id}:{ordinal}",
                    "conversation_id": conversation_id,
                    "sequence": ordinal,
                    "messages": messages,
                    "answer": answer,
                },
                f"{raw.source_ref}#turn-{ordinal}",
            )
            if self.context_mode == "recorded":
                history.extend(
                    [current, {"role": "assistant", "content": answer}]
                )


class ConversationTurnNormalizer:
    version = "1"

    def __init__(self, recipe: str, *, token_counter=None) -> None:
        self.recipe = recipe
        self.token_counter = token_counter
        counter_id = (
            ""
            if token_counter is None
            else f":{token_counter.name}:{token_counter.version}"
        )
        self.name = f"conversation-turn:{recipe}{counter_id}"

    def normalize(self, raw: RawRecord) -> NormalizedRequest:
        if not isinstance(raw.value, Mapping):
            raise ValueError(f"{raw.source_ref}: expected a turn object")
        row = raw.value
        raw_messages = row.get("messages")
        if not isinstance(raw_messages, list) or not raw_messages:
            raise ValueError(f"{raw.source_ref}: turn messages must not be empty")
        messages = tuple(_message(value) for value in raw_messages)
        answer = row.get("answer")
        input_tokens = None
        output_tokens = None
        if self.token_counter is not None:
            input_tokens = sum(
                self.token_counter.count(message.content)
                for message in messages
                if isinstance(message.content, str)
            )
            if isinstance(answer, str) and answer:
                output_tokens = self.token_counter.count(answer)
        return NormalizedRequest(
            source_request_id=_required_text(row, "id"),
            input=ChatInput(messages),
            user_key=None,
            conversation_key=_required_text(row, "conversation_id"),
            created_at=None,
            completed_at=None,
            stable_sequence=int(row["sequence"]),
            expected_input_tokens=input_tokens,
            expected_output_tokens=output_tokens,
            metadata={"source_ref": raw.source_ref, "recipe": self.recipe},
        )


def _message(value: object) -> Message:
    if not isinstance(value, Mapping):
        raise ValueError("turn message must be an object")
    return Message(_required_text(value, "role"), value.get("content"))


def _turn_text(value: object) -> str:
    if not isinstance(value, Mapping):
        raise ValueError("conversation turn must be an object")
    text = value.get("value", value.get("content"))
    if not isinstance(text, str) or not text:
        raise ValueError("conversation turn text must not be empty")
    return text


def _required_text(value: Mapping, field: str) -> str:
    item = value.get(field)
    if item in (None, ""):
        raise ValueError(f"missing {field}")
    return str(item)


def _stable_id(source_ref: str) -> str:
    return hashlib.sha256(source_ref.encode()).hexdigest()[:24]
