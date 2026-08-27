"""openai-messages Record Normalizer owned by the Dataset Plugin package."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from perf_benchmark.core.models import ChatInput
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    HistoricalTokenUsage,
)
from perf_benchmark.datasets.preparation.profile_contract import (
    ProfileInputBatch,
    ProfileNormalizationResult,
    canonical_result,
    source_values,
)
from perf_benchmark.datasets.preparation import profiles as profile_support


class OpenAIMessagesRecordNormalizer:
    def __init__(self, settings: Mapping[str, Any] | None = None) -> None:
        del settings

    def normalize(self, batch: ProfileInputBatch) -> ProfileNormalizationResult:
        return canonical_result(
            batch,
            (self._normalize(batch, index) for index in range(batch.records.num_rows)),
            accepted_source_counts=profile_support._accepted_one_per_source(batch),
        )

    def _normalize(self, batch: ProfileInputBatch, index: int) -> CanonicalWorkloadRecord:
        source_ref = batch.context.source_references[index]
        row = source_values(batch, index)
        if not isinstance(row, Mapping):
            raise ValueError(f"{source_ref}: expected an object")

        request_id = profile_support._required_text(row, "id", source_ref)
        token_name = profile_support._required_text(row, "token_name", source_ref)
        created = profile_support._required_datetime(row, "created", source_ref)
        usage = row.get("usage")
        if not isinstance(usage, Mapping):
            raise ValueError(f"{source_ref}: usage must be an object")
        prompt_tokens = profile_support._required_non_negative_int(
            usage, "prompt_tokens", source_ref
        )
        completion_tokens = profile_support._required_non_negative_int(
            usage, "completion_tokens", source_ref
        )

        messages_value = row.get("messages")
        if not isinstance(messages_value, list) or not messages_value:
            raise ValueError(f"{source_ref}: messages must be a non-empty array")
        messages = tuple(
            profile_support._message(value, source_ref) for value in messages_value
        )

        tools_value = row.get("tools", ())
        if tools_value is None:
            tools_value = ()
        if not isinstance(tools_value, (list, tuple)) or not all(
            isinstance(item, Mapping) for item in tools_value
        ):
            raise ValueError(f"{source_ref}: tools must be an array of objects")

        conversation_key = row.get("conversation_id")
        if conversation_key is not None and (
            not isinstance(conversation_key, str) or not conversation_key
        ):
            raise ValueError(f"{source_ref}: conversation_id must be non-empty text")
        sequence = row.get("sequence")
        if sequence is not None and (
            isinstance(sequence, bool) or not isinstance(sequence, int)
        ):
            raise ValueError(f"{source_ref}: sequence must be an integer")
        historical_response = row.get("response_body_content")
        if historical_response is not None and not isinstance(historical_response, str):
            raise ValueError(f"{source_ref}: response_body_content must be text")

        return CanonicalWorkloadRecord(
            source_request_id=request_id,
            model_input=ChatInput(
                messages=messages,
                tools=tuple(dict(item) for item in tools_value),
                tool_choice=row.get("tool_choice"),
            ),
            input_kind=CanonicalInputKind.CHAT,
            source_order=batch.context.source_orders[index],
            request_projection_id=request_id,
            user_key=token_name,
            session_key=conversation_key,
            conversation_key=conversation_key,
            turn_ordinal=sequence,
            source_created_at=created,
            source_completed_at=profile_support._optional_datetime(
                row.get("response_completed_at"), source_ref
            ),
            historical_usage=HistoricalTokenUsage(prompt_tokens, completion_tokens),
            requested_output_limit=profile_support._optional_non_negative_int(
                row.get("max_tokens"), source_ref
            ),
            historical_response=historical_response,
            metadata={},
        )


__all__ = ["OpenAIMessagesRecordNormalizer"]
