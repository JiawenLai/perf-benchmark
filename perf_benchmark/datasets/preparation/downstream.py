from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Mapping

from perf_benchmark.core.models import (
    AudioInput,
    ChatInput,
    ConversationTraceRef,
    IndependentRequest,
    RequestTemplate,
    Turn,
    WorkloadUnit,
    MediaReference,
    ExecutionSequence,
    WorkloadView,
)
from perf_benchmark.datasets.preparation import CanonicalWorkloadRecord, MediaLocator
from perf_benchmark.datasets.preparation.construction import (
    WorkloadCandidate,
    WorkloadConstruction,
    WorkloadUnitKind,
)


@dataclass(frozen=True, slots=True)
class SelectionDemand:
    limit: int | None = None

    def __post_init__(self) -> None:
        if self.limit is not None and self.limit <= 0:
            raise ValueError("selection demand limit must be positive")


@dataclass(frozen=True, slots=True)
class PreparedWorkload:
    units: tuple[WorkloadUnit, ...]
    candidates: tuple[WorkloadCandidate, ...]


def select_candidates(
    candidates, demand: SelectionDemand
) -> tuple[WorkloadCandidate, ...]:
    ordered = sorted(candidates, key=lambda item: (item.source_order, item.candidate_id))
    return ordered if demand.limit is None else ordered[: demand.limit]


def materialize_workload(
    candidates,
    records: Mapping[str, CanonicalWorkloadRecord],
    *,
    construction: WorkloadConstruction,
) -> PreparedWorkload:
    selected = tuple(candidates)
    return construction.materialize(selected, records)


def _materialize_workload(
    candidates,
    records: Mapping[str, CanonicalWorkloadRecord],
    *,
    construction: WorkloadConstruction,
) -> PreparedWorkload:
    selected = tuple(candidates)
    explicit_view = getattr(construction, "_explicit_view", None)
    if explicit_view is not None:
        units: list[WorkloadUnit] = []
        for candidate in selected:
            if candidate.workload_view is not explicit_view:
                raise ValueError("candidate does not belong to the frozen Workload View contract")
            member_records = []
            for record_id in candidate.record_ids:
                try:
                    member_records.append(records[record_id])
                except KeyError as error:
                    raise ValueError(
                        f"candidate references missing canonical record {record_id!r}"
                    ) from error
            turns = tuple(
                Turn(
                    turn_id=record.source_request_id,
                    ordinal=index,
                    request=canonical_request(record),
                )
                for index, record in enumerate(member_records)
            )
            units.append(
                ExecutionSequence(
                    sequence_id=candidate.candidate_id,
                    workload_view=explicit_view,
                    turn_count=len(turns),
                    request_projection_id=(
                        candidate.candidate_id
                        if explicit_view is WorkloadView.REQUEST
                        else None
                    ),
                    session_key=(
                        candidate.candidate_id
                        if explicit_view is WorkloadView.SESSION
                        else None
                    ),
                    user_key=candidate.user_key,
                    historical_started_at=candidate.historical_start,
                    turns=turns,
                )
            )
        return PreparedWorkload(units=tuple(units), candidates=selected)
    if any(candidate.unit_kind is not construction.unit_kind for candidate in selected):
        raise ValueError("candidate does not belong to the frozen Workload Construction contract")
    if any(
        candidate.construction_identity
        and candidate.construction_identity != construction.identity
        for candidate in selected
    ):
        raise ValueError("candidate does not belong to the frozen Workload Construction contract")
    units: list[WorkloadUnit] = []
    for candidate in selected:
        member_records = []
        for record_id in candidate.record_ids:
            try:
                record = records[record_id]
            except KeyError as error:
                raise ValueError(f"candidate references missing canonical record {record_id!r}") from error
            member_records.append(record)
        if candidate.unit_kind is WorkloadUnitKind.INDEPENDENT:
            units.append(IndependentRequest(candidate.candidate_id, canonical_request(member_records[0])))
        else:
            turns = tuple(
                Turn(
                    turn_id=record.source_request_id,
                    ordinal=index,
                    request=canonical_request(record),
                )
                for index, record in enumerate(member_records)
            )
            units.append(
                ConversationTraceRef(
                    unit_id=candidate.candidate_id,
                    session_key=candidate.candidate_id,
                    user_key=candidate.user_key,
                    turn_count=len(turns),
                    historical_started_at=candidate.historical_start,
                    turns=turns,
                )
            )
    return PreparedWorkload(units=tuple(units), candidates=selected)


def canonical_request(record: CanonicalWorkloadRecord) -> RequestTemplate:
    return RequestTemplate(
        source_request_id=record.source_request_id,
        input=_media_references(record.model_input),
        expected_input_tokens=(
            record.prepared_input_token_count
            if record.prepared_input_token_count is not None
            else record.historical_usage.prompt_tokens
        ),
        max_output_tokens=record.requested_output_limit,
        historical_created_at=record.source_created_at,
        historical_completed_at=record.source_completed_at,
        metadata={"user_key": record.user_key, **dict(record.metadata)},
    )


def _media_references(model_input):
    if isinstance(model_input, ChatInput):
        messages = []
        for message in model_input.messages:
            if isinstance(message.content, str):
                messages.append(message)
                continue
            parts = tuple(_media_reference(part) for part in message.content)
            messages.append(replace(message, content=parts))
        return replace(model_input, messages=tuple(messages))
    if isinstance(model_input, AudioInput):
        return AudioInput(_media_reference(model_input.media))
    return model_input


def _media_reference(value):
    if not isinstance(value, MediaLocator):
        return value
    return MediaReference(
        value.kind,
        value.uri,
        value.mime_type,
        sha256=value.identity,
        size_bytes=value.size_bytes,
        source_uri=value.uri,
    )


__all__ = [
    "PreparedWorkload", "SelectionDemand", "canonical_request", "materialize_workload",
    "select_candidates",
]
