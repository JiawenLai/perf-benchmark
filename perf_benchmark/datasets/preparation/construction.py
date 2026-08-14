from __future__ import annotations

import shutil
import tempfile
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from pathlib import Path
from types import MappingProxyType

import duckdb
import pyarrow.parquet as pq

from perf_benchmark.core.models import (
    AudioInput,
    ChatInput,
    ExecutionSequence,
    MediaReference,
    RequestTemplate,
    Turn,
    WorkloadView,
)
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    MediaLocator,
)
from perf_benchmark.datasets.preparation.canonical_arrow import (
    CANONICAL_SCHEMA,
    canonical_record_batch,
)

_BATCH_ROWS = 512


class WorkloadUnitKind(str, Enum):
    INDEPENDENT = "independent"
    SESSION = "session"


@dataclass(frozen=True, slots=True)
class PreparedWorkload:
    units: tuple[ExecutionSequence, ...]
    candidates: tuple["WorkloadCandidate", ...]


@dataclass(frozen=True, slots=True)
class WorkloadConstructionRequest:
    """Immutable selected-candidate input for one construction operation."""

    candidates: tuple["WorkloadCandidate", ...]
    records: Mapping[str, CanonicalWorkloadRecord]

    def __post_init__(self) -> None:
        object.__setattr__(self, "candidates", tuple(self.candidates))
        object.__setattr__(self, "records", MappingProxyType(dict(self.records)))


@dataclass(frozen=True, slots=True)
class WorkloadCandidate:
    candidate_id: str
    workload_view: WorkloadView
    input_kind: CanonicalInputKind
    record_ids: Sequence[str]
    source_order: int
    user_key: str | None = None
    historical_start: datetime | None = None
    turn_count: int = 1
    construction_identity: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "workload_view", WorkloadView(self.workload_view))
        if not self.candidate_id or not self.record_ids:
            raise ValueError("workload candidate identity and records must not be empty")
        if self.turn_count != len(self.record_ids):
            raise ValueError("workload candidate turn count does not match record membership")
        if not self.construction_identity:
            raise ValueError("workload candidate must carry a Workload Construction identity")


@dataclass(frozen=True, slots=True)
class WorkloadConstruction:
    """Frozen semantics shared by candidate queries and later materialization."""

    workload_view: WorkloadView
    contract_version: str = "workload-construction-v1"

    def __post_init__(self) -> None:
        object.__setattr__(self, "workload_view", WorkloadView(self.workload_view))
        if self.contract_version != "workload-construction-v1":
            raise ValueError(
                f"unsupported Workload Construction contract version: {self.contract_version!r}"
            )

    @property
    def identity(self) -> str:
        return f"workload-view-v1:{self.workload_view.value}"

    def iter_construct(
        self, records: Iterable[CanonicalWorkloadRecord]
    ) -> Iterator[WorkloadCandidate]:
        unit_kind = (
            WorkloadUnitKind.INDEPENDENT
            if self.workload_view is WorkloadView.REQUEST
            else WorkloadUnitKind.SESSION
        )
        for candidate in WorkloadConstructor().iter_construct(
            records,
            unit_kind=unit_kind,
            explicit_membership=self.workload_view is WorkloadView.SESSION,
        ):
            yield replace(
                candidate,
                workload_view=self.workload_view,
                construction_identity=self.identity,
            )

    def materialize(
        self,
        candidates: Iterable[WorkloadCandidate],
        records: Mapping[str, CanonicalWorkloadRecord],
    ):
        return self.materialize_request(WorkloadConstructionRequest(tuple(candidates), records))

    def materialize_request(self, request: WorkloadConstructionRequest) -> PreparedWorkload:
        """Materialize all selected sequences after validating the complete input set.

        Validation is deliberately completed before constructing any sequence. This keeps the
        operation atomic at its public seam: malformed membership cannot return a partially
        materialized workload.
        """
        selected = request.candidates
        if any(candidate.workload_view is not self.workload_view for candidate in selected):
            raise ValueError("candidate does not belong to the frozen Workload View contract")
        if any(
            candidate.construction_identity and candidate.construction_identity != self.identity
            for candidate in selected
        ):
            raise ValueError("candidate does not belong to the frozen Workload Construction contract")
        candidate_ids = [candidate.candidate_id for candidate in selected]
        if len(candidate_ids) != len(set(candidate_ids)):
            raise ValueError("selected Workload Candidates must have unique identities")
        memberships: list[tuple[WorkloadCandidate, tuple[CanonicalWorkloadRecord, ...]]] = []
        for candidate in selected:
            if len(candidate.record_ids) != candidate.turn_count:
                raise ValueError(
                    f"candidate {candidate.candidate_id!r} has incomplete Execution Sequence membership"
                )
            if len(set(candidate.record_ids)) != candidate.turn_count:
                raise ValueError(
                    f"candidate {candidate.candidate_id!r} has duplicate Execution Sequence members"
                )
            member_records = []
            for record_id in candidate.record_ids:
                try:
                    record = request.records[record_id]
                except KeyError as error:
                    raise ValueError(
                        f"candidate references missing canonical record {record_id!r}"
                    ) from error
                if record.source_request_id != record_id:
                    raise ValueError(
                        f"canonical record identity mismatch for {record_id!r}"
                    )
                member_records.append(record)
            memberships.append((candidate, tuple(member_records)))
        units: list[ExecutionSequence] = []
        for candidate, member_records in memberships:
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
                    workload_view=self.workload_view,
                    turn_count=len(turns),
                    request_projection_id=(
                        candidate.candidate_id
                        if self.workload_view is WorkloadView.REQUEST
                        else None
                    ),
                    session_key=(
                        candidate.candidate_id
                        if self.workload_view is WorkloadView.SESSION
                        else None
                    ),
                    user_key=candidate.user_key,
                    historical_started_at=candidate.historical_start,
                    turns=turns,
                )
            )
        return PreparedWorkload(tuple(units), selected)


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


class _ParquetMembership(Sequence[str]):
    def __init__(
        self,
        path: Path,
        candidate_id: str,
        count: int,
        unit_kind: WorkloadUnitKind,
        owner: object,
    ):
        self._path = path
        self._candidate_id = candidate_id
        self._count = count
        self._unit_kind = unit_kind
        self._owner = owner

    def __len__(self) -> int:
        return self._count

    def __iter__(self) -> Iterator[str]:
        identity = (
            "request_projection_id"
            if self._unit_kind is WorkloadUnitKind.INDEPENDENT
            else "session_key"
        )
        order = "source_order" if self._unit_kind is WorkloadUnitKind.INDEPENDENT else "turn_ordinal"
        with duckdb.connect() as connection:
            reader = connection.execute(
                f"SELECT source_request_id FROM read_parquet(?) WHERE {identity} = ? "
                f"ORDER BY {order}, source_request_id",
                (str(self._path), self._candidate_id),
            ).to_arrow_reader(_BATCH_ROWS)
            for batch in reader:
                for value in batch.column("source_request_id"):
                    yield str(value.as_py())

    def __getitem__(self, index: int | slice) -> str | tuple[str, ...]:
        if isinstance(index, slice):
            return tuple(self)[index]
        normalized = index if index >= 0 else self._count + index
        if normalized < 0 or normalized >= self._count:
            raise IndexError(index)
        return next(value for offset, value in enumerate(self) if offset == normalized)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Sequence):
            return NotImplemented
        return len(self) == len(other) and all(
            left == right for left, right in zip(self, other, strict=True)
        )


class WorkloadConstructor:
    """Query complete candidates from one task-local canonical Parquet relation."""

    def iter_construct(
        self,
        records: Iterable[CanonicalWorkloadRecord],
        *,
        unit_kind: WorkloadUnitKind,
        explicit_membership: bool = False,
    ) -> Iterator[WorkloadCandidate]:
        if unit_kind is WorkloadUnitKind.SESSION and not explicit_membership:
            raise ValueError("Session View requires explicit Session Membership")
        temporary = Path(tempfile.mkdtemp(prefix="workload-construction-"))
        owner = _ScratchOwner(temporary)
        canonical = temporary / "canonical_records.parquet"
        try:
            _write_canonical(canonical, records)
            with duckdb.connect() as connection:
                count = connection.execute(
                    "SELECT COUNT(*) FROM read_parquet(?)", (str(canonical),)
                ).fetchone()[0]
                if count == 0:
                    raise ValueError("Workload Construction requires at least one canonical record")
                _validate_relation(connection, canonical, unit_kind)
                reader = connection.execute(
                    _candidate_query(unit_kind), (str(canonical),)
                ).to_arrow_reader(_BATCH_ROWS)
                identity = (
                    "workload-view-v1:request"
                    if unit_kind is WorkloadUnitKind.INDEPENDENT
                    else "workload-view-v1:session"
                )
                for batch in reader:
                    for index in range(batch.num_rows):
                        def value(name: str):
                            return batch.column(name)[index].as_py()

                        candidate_id = str(value("candidate_id"))
                        turn_count = int(value("turn_count"))
                        yield WorkloadCandidate(
                            candidate_id=candidate_id,
                            workload_view=(
                                WorkloadView.REQUEST
                                if unit_kind is WorkloadUnitKind.INDEPENDENT
                                else WorkloadView.SESSION
                            ),
                            input_kind=CanonicalInputKind(value("input_kind")),
                            record_ids=_ParquetMembership(
                                canonical, candidate_id, turn_count, unit_kind, owner
                            ),
                            source_order=int(value("source_order")),
                            user_key=value("user_key"),
                            historical_start=value("historical_start"),
                            turn_count=turn_count,
                            construction_identity=identity,
                        )
        except BaseException:
            owner.close()
            raise


class _ScratchOwner:
    def __init__(self, path: Path) -> None:
        self.path = path

    def close(self) -> None:
        shutil.rmtree(self.path, ignore_errors=True)

    def __del__(self) -> None:
        self.close()


def _write_canonical(path: Path, records: Iterable[CanonicalWorkloadRecord]) -> None:
    writer = pq.ParquetWriter(path, CANONICAL_SCHEMA)
    batch: list[CanonicalWorkloadRecord] = []
    try:
        for record in records:
            batch.append(record)
            if len(batch) >= _BATCH_ROWS:
                writer.write_batch(canonical_record_batch(batch))
                batch.clear()
        if batch:
            writer.write_batch(canonical_record_batch(batch))
    finally:
        writer.close()


def _validate_relation(connection, path: Path, unit_kind: WorkloadUnitKind) -> None:
    duplicate = connection.execute(
        "SELECT source_request_id FROM read_parquet(?) GROUP BY source_request_id "
        "HAVING COUNT(*) > 1 LIMIT 1",
        (str(path),),
    ).fetchone()
    if duplicate is not None:
        raise ValueError(f"duplicate source request identity: {duplicate[0]!r}")
    if unit_kind is WorkloadUnitKind.INDEPENDENT:
        duplicate = connection.execute(
            "SELECT request_projection_id FROM read_parquet(?) "
            "WHERE request_projection_id IS NOT NULL GROUP BY request_projection_id "
            "HAVING COUNT(*) > 1 LIMIT 1",
            (str(path),),
        ).fetchone()
        if duplicate is not None:
            raise ValueError(f"duplicate Request Projection identity: {duplicate[0]!r}")
        return
    missing = connection.execute(
        "SELECT source_request_id FROM read_parquet(?) "
        "WHERE session_key IS NULL OR turn_ordinal IS NULL LIMIT 1",
        (str(path),),
    ).fetchone()
    if missing is not None:
        raise ValueError(
            "explicit Session Membership and Turn order are required for "
            f"{missing[0]!r}"
        )
    invalid = connection.execute(
        "SELECT session_key FROM read_parquet(?) GROUP BY session_key "
        "HAVING COUNT(DISTINCT input_kind) <> 1 OR COUNT(DISTINCT user_key) > 1 "
        "OR MIN(turn_ordinal) <> 0 OR MAX(turn_ordinal) <> COUNT(*) - 1 "
        "OR COUNT(DISTINCT turn_ordinal) <> COUNT(*) LIMIT 1",
        (str(path),),
    ).fetchone()
    if invalid is not None:
        raise ValueError(f"Session {invalid[0]!r} has incoherent Turn ordinals")


def _candidate_query(unit_kind: WorkloadUnitKind) -> str:
    if unit_kind is WorkloadUnitKind.INDEPENDENT:
        return (
            "SELECT request_projection_id AS candidate_id, input_kind, source_order, user_key, "
            "source_created_at AS historical_start, 1 AS turn_count FROM read_parquet(?) "
            "WHERE request_projection_id IS NOT NULL ORDER BY source_order, candidate_id"
        )
    return (
        "SELECT session_key AS candidate_id, MIN(input_kind) AS input_kind, "
        "MIN(source_order) AS source_order, MIN(user_key) AS user_key, "
        "MIN(source_created_at) AS historical_start, COUNT(*) AS turn_count "
        "FROM read_parquet(?) GROUP BY session_key ORDER BY source_order, candidate_id"
    )


__all__ = [
    "PreparedWorkload",
    "WorkloadConstructionRequest",
    "WorkloadCandidate",
    "WorkloadConstruction",
    "WorkloadConstructor",
    "WorkloadUnitKind",
    "canonical_request",
]
