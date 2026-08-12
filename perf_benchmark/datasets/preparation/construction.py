from __future__ import annotations

import os
import sqlite3
import tempfile
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from itertools import groupby
from pathlib import Path

from perf_benchmark.core.models import WorkloadView
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    record_from_json,
    record_to_json,
)


class WorkloadUnitKind(str, Enum):
    INDEPENDENT = "independent"
    SESSION = "session"


@dataclass(frozen=True, slots=True)
class ConversationKeyPartition:
    pass


ConversationPartition = ConversationKeyPartition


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
    """Frozen semantics shared by candidate indexing and later materialization."""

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
        if self.workload_view is WorkloadView.REQUEST:
            for candidate in WorkloadConstructor().iter_construct(
                records,
                unit_kind=WorkloadUnitKind.INDEPENDENT,
            ):
                yield replace(
                    candidate,
                    workload_view=WorkloadView.REQUEST,
                    construction_identity=self.identity,
                )
            return
        if self.workload_view is WorkloadView.SESSION:
            for candidate in WorkloadConstructor().iter_construct(
                records,
                unit_kind=WorkloadUnitKind.SESSION,
                explicit_membership=True,
            ):
                yield replace(
                    candidate,
                    workload_view=WorkloadView.SESSION,
                    construction_identity=self.identity,
                )
            return

    def materialize(
        self,
        candidates: Iterable[WorkloadCandidate],
        records: Mapping[str, CanonicalWorkloadRecord],
    ):
        from perf_benchmark.datasets.preparation.downstream import _materialize_workload

        return _materialize_workload(candidates, records, construction=self)


class _SpoolOwner:
    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = Path(path)

    def __del__(self) -> None:
        self.path.unlink(missing_ok=True)


class _CandidateMembership(Sequence[str]):
    """Re-openable, disk-backed membership for one complete candidate."""

    def __init__(
        self,
        database: str | os.PathLike[str],
        candidate_id: str,
        count: int,
        *,
        owner: object | None = None,
    ) -> None:
        self._database = Path(database)
        self._candidate_id = candidate_id
        self._count = count
        self._owner = owner

    def __len__(self) -> int:
        return self._count

    def __iter__(self) -> Iterator[str]:
        with sqlite3.connect(self._database) as connection:
            rows = connection.execute(
                "SELECT source_request_id FROM candidate_records "
                "WHERE candidate_id = ? ORDER BY ordinal",
                (self._candidate_id,),
            )
            for row in rows:
                yield str(row[0])

    def __getitem__(self, index: int | slice) -> str | tuple[str, ...]:
        if isinstance(index, slice):
            return tuple(self)[index]
        normalized = index if index >= 0 else self._count + index
        if normalized < 0 or normalized >= self._count:
            raise IndexError(index)
        with sqlite3.connect(self._database) as connection:
            row = connection.execute(
                "SELECT source_request_id FROM candidate_records "
                "WHERE candidate_id = ? AND ordinal = ?",
                (self._candidate_id, normalized),
            ).fetchone()
        if row is None:
            raise IndexError(index)
        return str(row[0])

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Sequence):
            return NotImplemented
        return len(self) == len(other) and all(
            left == right for left, right in zip(self, other, strict=True)
        )

    def __repr__(self) -> str:
        return f"CandidateMembership(candidate_id={self._candidate_id!r}, count={self._count})"


class WorkloadConstructor:
    """Fixed candidate construction selected only by canonical unit kind."""

    def iter_construct(
        self,
        records: Iterable[CanonicalWorkloadRecord],
        *,
        unit_kind: WorkloadUnitKind,
        partition: ConversationPartition | None = None,
        explicit_membership: bool = False,
    ) -> Iterator[WorkloadCandidate]:
        owner, connection = _spool(records)
        try:
            count = connection.execute("SELECT COUNT(*) FROM records").fetchone()[0]
            if count == 0:
                raise ValueError("Workload Construction requires at least one canonical record")
            if unit_kind is WorkloadUnitKind.INDEPENDENT:
                if partition is not None:
                    raise ValueError("independent workload does not accept a Conversation Partition Policy")
                _populate_independent_candidates(connection)
            else:
                if explicit_membership:
                    _populate_explicit_session_candidates(connection)
                else:
                    generated_count = connection.execute(
                        "SELECT COUNT(*) FROM records WHERE generated_session = 1"
                    ).fetchone()[0]
                    if generated_count:
                        raise ValueError("Session View requires explicit Session Membership")
                    if isinstance(partition, ConversationKeyPartition):
                        _populate_conversation_key_candidates(connection, generated=False)
                    else:
                        raise ValueError("source Session workload requires explicit Session Membership")

            connection.commit()
            construction_identity = _construction_identity(unit_kind, partition)
            rows = connection.execute(
                "SELECT * FROM constructed_candidates ORDER BY source_order, candidate_id"
            )
            for row in rows:
                yield _candidate_from_row(row, owner, construction_identity)
        finally:
            connection.close()


def _spool(
    records: Iterable[CanonicalWorkloadRecord],
) -> tuple[_SpoolOwner, sqlite3.Connection]:
    descriptor, path = tempfile.mkstemp(prefix="workload-construction-", suffix=".sqlite3")
    os.close(descriptor)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.executescript(
        """
        CREATE TABLE records (
            source_request_id TEXT PRIMARY KEY,
            source_order INTEGER NOT NULL,
            input_kind TEXT NOT NULL,
            user_key TEXT,
            request_projection_id TEXT,
            conversation_key TEXT,
            session_key TEXT,
            turn_ordinal INTEGER,
            created_us INTEGER,
            generated_session INTEGER NOT NULL,
            record_json TEXT NOT NULL
        );
        CREATE INDEX records_source_order ON records(source_order, source_request_id);
        CREATE INDEX records_conversation ON records(conversation_key, turn_ordinal, source_order);
        CREATE INDEX records_user_time ON records(user_key, created_us, source_order);
        CREATE TABLE constructed_candidates (
            candidate_id TEXT PRIMARY KEY,
            unit_kind TEXT NOT NULL,
            input_kind TEXT NOT NULL,
            source_order INTEGER NOT NULL,
            user_key TEXT,
            historical_start TEXT,
            turn_count INTEGER NOT NULL
        );
        CREATE TABLE candidate_records (
            candidate_id TEXT NOT NULL,
            ordinal INTEGER NOT NULL,
            source_request_id TEXT NOT NULL,
            PRIMARY KEY(candidate_id, ordinal)
        );
        """
    )
    try:
        for record in records:
            created_us = (
                None
                if record.source_created_at is None
                else int(record.source_created_at.timestamp() * 1_000_000)
            )
            try:
                connection.execute(
                    "INSERT INTO records VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        record.source_request_id,
                        record.source_order,
                        record.input_kind.value,
                        record.user_key,
                        record.request_projection_id,
                        record.conversation_key,
                        record.session_key,
                        record.turn_ordinal,
                        created_us,
                        int(record.generated_session),
                        record_to_json(record),
                    ),
                )
            except sqlite3.IntegrityError as error:
                raise ValueError(
                    f"duplicate source request identity: {record.source_request_id!r}"
                ) from error
        connection.commit()
    except BaseException:
        connection.close()
        os.unlink(path)
        raise
    return _SpoolOwner(path), connection


def _populate_independent_candidates(connection: sqlite3.Connection) -> None:
    rows = connection.execute(
        "SELECT * FROM records WHERE request_projection_id IS NOT NULL "
        "ORDER BY source_order, source_request_id"
    )
    for row in rows:
        candidate_id = str(row["request_projection_id"])
        source_request_id = str(row["source_request_id"])
        duplicate = connection.execute(
            "SELECT 1 FROM constructed_candidates WHERE candidate_id = ?", (candidate_id,)
        ).fetchone()
        if duplicate is not None:
            raise ValueError(f"duplicate Request Projection identity: {candidate_id!r}")
        connection.execute(
            "INSERT INTO candidate_records VALUES (?, 0, ?)",
            (candidate_id, source_request_id),
        )
        _insert_candidate(
            connection,
            candidate_id=candidate_id,
            unit_kind=WorkloadUnitKind.INDEPENDENT,
            input_kind=str(row["input_kind"]),
            source_order=int(row["source_order"]),
            user_key=row["user_key"],
            historical_start=_record_datetime(row["record_json"]),
            turn_count=1,
        )


def _populate_conversation_key_candidates(
    connection: sqlite3.Connection, *, generated: bool
) -> None:
    missing = connection.execute(
        "SELECT source_request_id FROM records WHERE conversation_key IS NULL OR turn_ordinal IS NULL LIMIT 1"
    ).fetchone()
    if missing is not None:
        label = "generated Session membership" if generated else "Conversation Key and Turn ordinal"
        raise ValueError(f"{label} is required for {missing['source_request_id']!r}")
    rows = connection.execute(
        "SELECT * FROM records ORDER BY conversation_key, turn_ordinal, source_order, source_request_id"
    )
    for candidate_id, group in groupby(rows, key=lambda row: str(row["conversation_key"])):
        _write_session_candidate(connection, candidate_id, group)


def _populate_explicit_session_candidates(connection: sqlite3.Connection) -> None:
    missing = connection.execute(
        "SELECT source_request_id FROM records "
        "WHERE session_key IS NULL OR turn_ordinal IS NULL LIMIT 1"
    ).fetchone()
    if missing is not None:
        raise ValueError(
            "explicit Session Membership and Turn order are required for "
            f"{missing['source_request_id']!r}"
        )
    rows = connection.execute(
        "SELECT * FROM records ORDER BY session_key, turn_ordinal"
    )
    for candidate_id, group in groupby(rows, key=lambda row: str(row["session_key"])):
        _write_session_candidate(connection, candidate_id, group)


def _write_session_candidate(
    connection: sqlite3.Connection,
    candidate_id: str,
    rows: Iterable[sqlite3.Row],
    *,
    derive_ordinals: bool = False,
) -> None:
    input_kind = None
    source_order = None
    user_key = None
    historical_start = None
    turn_count = 0
    for ordinal, row in enumerate(rows):
        row_input_kind = str(row["input_kind"])
        if input_kind is None:
            input_kind = row_input_kind
        elif row_input_kind != input_kind:
            raise ValueError("Session records must share one canonical input kind")
        if not derive_ordinals and row["turn_ordinal"] != ordinal:
            raise ValueError(f"Session {candidate_id!r} has incoherent Turn ordinals")
        row_user_key = row["user_key"]
        if row_user_key is not None:
            if user_key is not None and row_user_key != user_key:
                raise ValueError(f"Session {candidate_id!r} contains multiple User Keys")
            user_key = str(row_user_key)
        row_order = int(row["source_order"])
        source_order = row_order if source_order is None else min(source_order, row_order)
        created_at = _record_datetime(row["record_json"])
        if created_at is not None:
            historical_start = (
                created_at
                if historical_start is None
                else min(historical_start, created_at)
            )
        connection.execute(
            "INSERT INTO candidate_records VALUES (?, ?, ?)",
            (candidate_id, ordinal, row["source_request_id"]),
        )
        turn_count += 1
    if turn_count == 0 or input_kind is None or source_order is None:
        raise ValueError("Session must not be empty")
    _insert_candidate(
        connection,
        candidate_id=candidate_id,
        unit_kind=WorkloadUnitKind.SESSION,
        input_kind=input_kind,
        source_order=source_order,
        user_key=user_key,
        historical_start=historical_start,
        turn_count=turn_count,
    )


def _insert_candidate(
    connection: sqlite3.Connection,
    *,
    candidate_id: str,
    unit_kind: WorkloadUnitKind,
    input_kind: str,
    source_order: int,
    user_key: str | None,
    historical_start: datetime | None,
    turn_count: int,
) -> None:
    connection.execute(
        "INSERT INTO constructed_candidates VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            candidate_id,
            unit_kind.value,
            input_kind,
            source_order,
            user_key,
            None if historical_start is None else historical_start.isoformat(),
            turn_count,
        ),
    )


def _candidate_from_row(
    row: sqlite3.Row, owner: _SpoolOwner, construction_identity: str
) -> WorkloadCandidate:
    return WorkloadCandidate(
        candidate_id=row["candidate_id"],
        workload_view=(
            WorkloadView.REQUEST
            if WorkloadUnitKind(row["unit_kind"]) is WorkloadUnitKind.INDEPENDENT
            else WorkloadView.SESSION
        ),
        input_kind=CanonicalInputKind(row["input_kind"]),
        record_ids=_CandidateMembership(
            owner.path,
            row["candidate_id"],
            row["turn_count"],
            owner=owner,
        ),
        source_order=row["source_order"],
        user_key=row["user_key"],
        historical_start=(
            None
            if row["historical_start"] is None
            else datetime.fromisoformat(row["historical_start"])
        ),
        turn_count=row["turn_count"],
        construction_identity=construction_identity,
    )


def _construction_identity(
    unit_kind: WorkloadUnitKind, partition: ConversationPartition | None
) -> str:
    if partition is None:
        partition_identity = "none"
    elif isinstance(partition, ConversationKeyPartition):
        partition_identity = "conversation-key"
    else:
        raise TypeError("unsupported Conversation Partition Policy")
    return f"workload-construction-v1:{WorkloadUnitKind(unit_kind).value}:{partition_identity}"


def candidate_membership(
    database: str | os.PathLike[str], candidate_id: str, count: int
) -> Sequence[str]:
    return _CandidateMembership(database, candidate_id, count)


def _record_datetime(record_json: str) -> datetime | None:
    return record_from_json(record_json).source_created_at


__all__ = [
    "ConversationKeyPartition", "ConversationPartition", "candidate_membership",
    "WorkloadCandidate", "WorkloadConstruction", "WorkloadConstructor", "WorkloadUnitKind",
]
