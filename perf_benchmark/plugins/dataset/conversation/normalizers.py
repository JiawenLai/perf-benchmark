"""Conversation-family Record Normalizers owned by the Dataset Plugin package."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict

from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
)
from perf_benchmark.datasets.preparation.profile_contract import (
    ProfileInputBatch,
    ProfileNormalizationResult,
    canonical_result,
    source_values,
)
from perf_benchmark.datasets.preparation.profiles import (
    EmptyProfileSettings,
    ProfileCapabilities,
    ProfileDefinition,
)
from perf_benchmark.datasets.preparation import profiles as profile_support


class ConversationProfileSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ConversationProfileNormalizer:
    def __init__(self, profile: str, settings: Mapping[str, Any] | None = None) -> None:
        del settings
        self.profile = profile

    def normalize(self, batch: ProfileInputBatch) -> ProfileNormalizationResult:
        pairs_by_index = {
            index: _conversation_pairs(
                self.profile,
                source_values(batch, index),
                batch.context.source_references[index],
            )
            for index in range(batch.records.num_rows)
        }
        return canonical_result(
            batch,
            (
                record
                for index, pairs in pairs_by_index.items()
                for record in self._normalize_source(batch, index, pairs)
            ),
            accepted_source_counts={
                batch.context.source_references[index]: len(pairs)
                for index, pairs in pairs_by_index.items()
            },
        )

    def _normalize_source(
        self,
        batch: ProfileInputBatch,
        index: int,
        pairs: tuple[tuple[str, str | None], ...],
    ) -> Iterator[CanonicalWorkloadRecord]:
        source_ref = batch.context.source_references[index]
        row = source_values(batch, index)
        if not isinstance(row, Mapping):
            raise ValueError(f"{source_ref}: expected a conversation object")
        conversation_id = row.get("id")
        if not isinstance(conversation_id, str) or not conversation_id:
            raise ValueError(f"{source_ref}: conversation identity is required")
        user_key = row.get("user_key")
        if user_key is not None and (
            not isinstance(user_key, str) or not user_key
        ):
            raise ValueError(f"{source_ref}: user_key must be non-empty text")
        created = profile_support._optional_datetime(row.get("created"), source_ref)
        history: list[Message] = []
        for ordinal, (user_text, answer) in enumerate(pairs):
            current = Message("user", user_text)
            messages = (current,) if self.profile == "mt-bench" else (*history, current)
            yield CanonicalWorkloadRecord(
                source_request_id=f"{conversation_id}:{ordinal}",
                model_input=ChatInput(messages),
                input_kind=CanonicalInputKind.CHAT,
                source_order=batch.context.source_orders[index] * 1_000_000 + ordinal,
                request_projection_id=(
                    conversation_id if ordinal == len(pairs) - 1 else None
                ),
                user_key=user_key,
                conversation_key=conversation_id,
                session_key=conversation_id,
                turn_ordinal=ordinal,
                source_created_at=created,
                historical_response=answer,
                metadata={"profile": self.profile},
            )
            if self.profile != "mt-bench":
                if not isinstance(answer, str) or not answer:
                    raise ValueError(
                        f"{source_ref}: recorded conversation requires assistant answers"
                    )
                history.extend((current, Message("assistant", answer)))


def _conversation_pairs(
    profile: str, row: Mapping[str, Any], source_ref: str
) -> tuple[tuple[str, str | None], ...]:
    if profile == "sharegpt-multi":
        from perf_benchmark.datasets.recipes.common import conversation_pairs

        return tuple(conversation_pairs(row, require_complete=True))
    if profile == "mt-bench":
        turns = row.get("turns")
        if not isinstance(turns, list) or not turns:
            raise ValueError(f"{source_ref}: mt-bench turns must not be empty")
        return tuple((_nonempty_text(item, "mt-bench turn"), None) for item in turns)
    if profile == "loogle":
        document = _nonempty_text(row.get("input"), "loogle input")
        values = row.get("qa_pairs")
        if values in (None, "none", []):
            return ((f"Input: {document} Question: Please summarize the input", document[:1024]),)
        if not isinstance(values, list) or not values:
            raise ValueError(f"{source_ref}: loogle qa_pairs must be a non-empty array")
        pairs = []
        for index, item in enumerate(values):
            if not isinstance(item, Mapping):
                raise ValueError(f"{source_ref}: loogle QA pair must be an object")
            question = _nonempty_text(item.get("Q"), "loogle question")
            answer = _nonempty_text(item.get("A"), "loogle answer")
            prompt = f"Input: {document} Question: {question}" if index == 0 else question
            pairs.append((prompt, answer))
        return tuple(pairs)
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
                _nonempty_text(user.get("content"), "user content"),
                _nonempty_text(assistant.get("content"), "assistant content"),
            )
        )
    return tuple(pairs)


def _nonempty_text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} must be non-empty text")
    return value


def _conversation_definition(name: str) -> ProfileDefinition:
    return ProfileDefinition(
        name=name,
        version="2",
        capabilities=ProfileCapabilities(
            (CanonicalInputKind.CHAT,),
            (
                ("independent", "session")
                if name in {"sharegpt-multi", "loogle"}
                else ("session",)
            ),
            tokenizer_supported=True,
            live_text_continuation=name in {"sharegpt-multi", "loogle"},
        ),
        factory=lambda _settings, profile=name: ConversationProfileNormalizer(profile),
        settings_model=EmptyProfileSettings,
    )


CONVERSATION_PROFILE_NAMES = (
    "sharegpt-multi",
    "mt-bench",
    "loogle",
    "openai-conversation",
)

CONVERSATION_PROFILE_DEFINITIONS = tuple(
    _conversation_definition(name) for name in CONVERSATION_PROFILE_NAMES
)

__all__ = [
    "CONVERSATION_PROFILE_DEFINITIONS",
    "CONVERSATION_PROFILE_NAMES",
    "ConversationProfileNormalizer",
    "ConversationProfileSettings",
]
