"""swe Record Normalizer owned by the Dataset Plugin package."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

from perf_benchmark.core.models import ChatInput
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    HistoricalTokenUsage,
    NormalizationRejection,
)
from perf_benchmark.datasets.preparation.profile_contract import (
    ProfileInputBatch,
    ProfileNormalizationResult,
    canonical_result,
    source_values,
)
from perf_benchmark.datasets.preparation import profiles as profile_support


class SWEProfileNormalizer:
    """Normalize one SWE source file as one complete recorded Turn snapshot."""

    _SOURCE_FIELDS = frozenset(
        {
            "id",
            "usage",
            "messages",
            "created",
            "token_name",
            "response_body_content",
            "tools",
            "tool_choice",
        }
    )

    def __init__(self, settings: Mapping[str, Any] | None = None) -> None:
        del settings

    def normalize(self, batch: ProfileInputBatch) -> ProfileNormalizationResult:
        parsed = [self._normalize_row(batch, index) for index in range(batch.records.num_rows)]
        grouped: dict[str, list[tuple[int, datetime, CanonicalWorkloadRecord]]] = {}
        for index, (session_key, created, record) in enumerate(parsed):
            grouped.setdefault(session_key, []).append((index, created, record))
        rejected: list[NormalizationRejection] = []
        rejected_indexes: set[int] = set()
        ordinals: dict[int, int] = {}
        for session_key, values in grouped.items():
            ordered = sorted(values, key=lambda item: item[1])
            if len({created for _, created, _ in ordered}) != len(ordered):
                for index, _created, _record in values:
                    rejected_indexes.add(index)
                    rejected.append(
                        NormalizationRejection(
                            batch.context.source_references[index],
                            "ambiguous-turn-order",
                            f"SWE Session {session_key!r} has ambiguous created Turn order",
                            "swe@1",
                        )
                    )
                continue
            for ordinal, (index, _created, _record) in enumerate(ordered):
                ordinals[index] = ordinal
        records = []
        for index in range(batch.records.num_rows):
            if index not in rejected_indexes:
                _session_key, _created, record = parsed[index]
                records.append(replace(record, turn_ordinal=ordinals[index]))
        accepted = {
            ref: 1
            for index, ref in enumerate(batch.context.source_references)
            if index not in rejected_indexes
        }
        return canonical_result(
            batch,
            records,
            accepted_source_counts=accepted,
            rejections=rejected,
        )

    def _normalize_row(
        self, batch: ProfileInputBatch, index: int
    ) -> tuple[str, datetime, CanonicalWorkloadRecord]:
        source_ref = batch.context.source_references[index]
        row = source_values(batch, index)
        request_id = profile_support._required_text(row, "id", source_ref)
        session_key = profile_support._required_text(row, "token_name", source_ref)
        created = _swe_datetime(row.get("created"), source_ref)
        messages_value = row.get("messages")
        if not isinstance(messages_value, list) or not messages_value:
            raise ValueError(f"{source_ref}: messages must be a non-empty array")
        tools_value = row.get("tools")
        if tools_value is None:
            tools_value = ()
        if not isinstance(tools_value, (list, tuple)) or not all(
            isinstance(item, Mapping) for item in tools_value
        ):
            raise ValueError(f"{source_ref}: tools must be an array of objects")
        usage = row.get("usage")
        if usage is None:
            usage = {}
        if not isinstance(usage, Mapping):
            raise ValueError(f"{source_ref}: usage must be an object")
        controls = {
            str(key): profile_support._copy_json(value)
            for key, value in row.items()
            if key not in self._SOURCE_FIELDS
        }
        record = CanonicalWorkloadRecord(
            source_request_id=request_id,
            model_input=ChatInput(
                messages=tuple(
                    profile_support._message(value, source_ref) for value in messages_value
                ),
                tools=tuple(dict(item) for item in tools_value),
                tool_choice=profile_support._copy_json(row.get("tool_choice")),
            ),
            input_kind=CanonicalInputKind.CHAT,
            source_order=batch.context.source_orders[index],
            request_projection_id=request_id,
            user_key=session_key,
            session_key=session_key,
            source_created_at=created,
            historical_usage=HistoricalTokenUsage(
                profile_support._optional_non_negative_int(
                    usage.get("prompt_tokens"), source_ref
                ),
                profile_support._optional_non_negative_int(
                    usage.get("completion_tokens"), source_ref
                ),
            ),
            requested_output_limit=profile_support._optional_non_negative_int(
                row.get("max_tokens"), source_ref
            ),
            historical_response=profile_support._copy_json(row.get("response_body_content")),
            metadata={"profile": "swe", "request_controls": controls},
        )
        return session_key, created, record


def _swe_datetime(value: object, source_ref: str) -> datetime:
    if isinstance(value, bool):
        raise ValueError(f"{source_ref}: created must be an epoch timestamp")
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc)
    parsed = profile_support._optional_datetime(value, source_ref)
    if parsed is None:
        raise ValueError(f"{source_ref}: created must be an epoch or ISO-8601 timestamp")
    return parsed


__all__ = ["SWEProfileNormalizer"]
