from __future__ import annotations

import hashlib
import ast
from collections.abc import Mapping

from perf_benchmark.core.models import ChatInput, Message, NormalizedRequest
from perf_benchmark.datasets.readers import RawRecord


class ConversationTurnReader:
    def __init__(
        self,
        reader,
        *,
        recipe: str,
        context_mode: str,
        shared_prefix: bool = False,
    ) -> None:
        if recipe not in {
            "sharegpt-multi",
            "mt-bench",
            "loogle",
            "openai-conversation",
        }:
            raise ValueError(f"unsupported conversation recipe: {recipe}")
        if context_mode not in {"recorded", "append-actual"}:
            raise ValueError(f"unsupported conversation context: {context_mode}")
        if recipe == "mt-bench" and context_mode != "append-actual":
            raise ValueError("mt-bench requires append-actual context")
        if shared_prefix and recipe != "loogle":
            raise ValueError("shared_prefix is only supported by loogle")
        self.reader = reader
        self.recipe = recipe
        self.context_mode = context_mode
        self.shared_prefix = shared_prefix
        prefix_id = ":shared-prefix" if shared_prefix else ""
        self.name = (
            f"conversation-turn:{recipe}:{context_mode}{prefix_id}:{reader.name}"
        )
        self.version = f"1:{reader.version}"

    def read(self, source):
        for raw in self.reader.read(source):
            if self.recipe == "sharegpt-multi":
                pairs = self._sharegpt(raw)
            elif self.recipe == "mt-bench":
                pairs = self._mt_bench(raw)
            elif self.recipe == "loogle":
                pairs = self._loogle(raw)
            else:
                pairs = self._openai_conversation(raw)
            yield from self._emit_pairs(raw, pairs)

    def _sharegpt(self, raw: RawRecord):
        if not isinstance(raw.value, Mapping):
            raise ValueError(f"{raw.source_ref}: expected a conversation object")
        turns = raw.value.get("conversations")
        if not isinstance(turns, list) or len(turns) < 2 or len(turns) % 2:
            raise ValueError(
                f"{raw.source_ref}: conversations must contain complete pairs"
            )
        return [
            (_turn_text(turns[index]), _turn_text(turns[index + 1]))
            for index in range(0, len(turns), 2)
        ]

    def _mt_bench(self, raw: RawRecord):
        if not isinstance(raw.value, Mapping):
            raise ValueError(f"{raw.source_ref}: expected a conversation object")
        turns = raw.value.get("turns") or raw.value.get("prompt")
        if not isinstance(turns, list) or not turns:
            raise ValueError(f"{raw.source_ref}: mt-bench turns must not be empty")
        return [(_required_string(value, "mt-bench turn"), None) for value in turns]

    def _loogle(self, raw: RawRecord):
        if not isinstance(raw.value, Mapping):
            raise ValueError(f"{raw.source_ref}: expected a conversation object")
        document = _required_string(raw.value.get("input"), "loogle input")
        qa_pairs = raw.value.get("qa_pairs")
        if qa_pairs in (None, "none", []):
            return [
                (
                    f"Input: {document} Question: Please summarize the input",
                    document[:1024],
                )
            ]
        if isinstance(qa_pairs, str):
            try:
                qa_pairs = ast.literal_eval(qa_pairs)
            except (SyntaxError, ValueError) as error:
                raise ValueError("loogle qa_pairs must contain a list") from error
        if not isinstance(qa_pairs, list) or not qa_pairs:
            raise ValueError("loogle qa_pairs must be a non-empty list")
        pairs = []
        for index, pair in enumerate(qa_pairs):
            if not isinstance(pair, Mapping):
                raise ValueError("loogle qa pair must be an object")
            question = _required_string(pair.get("Q"), "loogle question")
            answer = _required_string(pair.get("A"), "loogle answer")
            prompt = (
                f"Input: {document} Question: {question}"
                if index == 0 or self.shared_prefix
                else question
            )
            pairs.append((prompt, answer))
        return pairs

    def _openai_conversation(self, raw: RawRecord):
        if not isinstance(raw.value, Mapping):
            raise ValueError(f"{raw.source_ref}: expected a conversation object")
        messages = raw.value.get("messages")
        if not isinstance(messages, list) or len(messages) < 2 or len(messages) % 2:
            raise ValueError(
                f"{raw.source_ref}: messages must contain complete user/assistant pairs"
            )
        pairs = []
        for index in range(0, len(messages), 2):
            user, assistant = messages[index : index + 2]
            if not isinstance(user, Mapping) or user.get("role") != "user":
                raise ValueError(f"{raw.source_ref}: expected user message at {index}")
            if not isinstance(assistant, Mapping) or assistant.get("role") != "assistant":
                raise ValueError(
                    f"{raw.source_ref}: expected assistant message at {index + 1}"
                )
            pairs.append(
                (
                    _required_string(user.get("content"), "user content"),
                    _required_string(assistant.get("content"), "assistant content"),
                )
            )
        return pairs

    def _emit_pairs(self, raw: RawRecord, pairs):
        assert isinstance(raw.value, Mapping)
        value = raw.value.get("id", raw.value.get("title"))
        conversation_id = _stable_id(raw.source_ref) if value in (None, "") else str(value)
        history: list[dict[str, str]] = []
        for ordinal, (user, answer) in enumerate(pairs):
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
                if answer is None:
                    raise ValueError("recorded context requires recorded assistant answers")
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


def _required_string(value: object, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} must be non-empty text")
    return value


def _required_text(value: Mapping, field: str) -> str:
    item = value.get(field)
    if item in (None, ""):
        raise ValueError(f"missing {field}")
    return str(item)


def _stable_id(source_ref: str) -> str:
    return hashlib.sha256(source_ref.encode()).hexdigest()[:24]
