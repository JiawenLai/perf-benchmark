"""Canonical dataset preparation contracts and the published record store.

The preparation package is deliberately independent of source formats and protocol encoders.  A
``CanonicalWorkloadRecord`` is the only record shape allowed beyond normalization; the physical source
and preparation journal are separate concerns.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Iterator, Mapping

from perf_benchmark.core.models import (
    AudioInput,
    ChatInput,
    CompletionInput,
    EmbeddingInput,
    MediaReference,
    Message,
    ModelInput,
    RerankInput,
    TextPart,
)

if TYPE_CHECKING:
    from perf_benchmark.datasets.preparation.construction import (
        WorkloadCandidate,
        WorkloadConstruction,
    )


class CanonicalInputKind(str, Enum):
    CHAT = "chat"
    COMPLETION = "completion"
    EMBEDDING = "embedding"
    RERANK = "rerank"
    AUDIO = "audio"


@dataclass(frozen=True, slots=True)
class MediaLocator:
    """A source media location retained until workload materialization."""

    kind: str
    uri: str
    mime_type: str | None = None
    identity: str | None = None
    size_bytes: int | None = None

    def __post_init__(self) -> None:
        if self.kind not in {"image", "audio", "video"}:
            raise ValueError(f"unsupported media kind: {self.kind!r}")
        if not self.uri:
            raise ValueError("media locator URI must not be empty")
        if self.size_bytes is not None and self.size_bytes < 0:
            raise ValueError("media locator size must not be negative")


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    name: str
    payload: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("tool definition name must not be empty")
        object.__setattr__(self, "payload", _freeze(self.payload))

    def as_mapping(self) -> Mapping[str, Any]:
        value = dict(self.payload)
        value.setdefault("name", self.name)
        return value


@dataclass(frozen=True, slots=True)
class ToolCall:
    call_id: str
    name: str
    arguments: Mapping[str, Any] = field(default_factory=dict)
    result: Mapping[str, Any] | None = None

    def __post_init__(self) -> None:
        if not self.call_id or not self.name:
            raise ValueError("tool call identity and name must not be empty")
        object.__setattr__(self, "arguments", _freeze(self.arguments))
        if self.result is not None:
            object.__setattr__(self, "result", _freeze(self.result))


@dataclass(frozen=True, slots=True)
class HistoricalTokenUsage:
    prompt_tokens: int | None = None
    completion_tokens: int | None = None

    def __post_init__(self) -> None:
        for field_name in ("prompt_tokens", "completion_tokens"):
            value = getattr(self, field_name)
            if value is not None and value < 0:
                raise ValueError(f"{field_name} must not be negative")


@dataclass(frozen=True, slots=True)
class CanonicalWorkloadRecord:
    """Source-format-independent workload facts produced by a Record Normalizer."""

    source_request_id: str
    model_input: ModelInput
    input_kind: CanonicalInputKind
    source_order: int
    user_key: str | None = None
    conversation_key: str | None = None
    turn_ordinal: int | None = None
    source_created_at: datetime | None = None
    source_completed_at: datetime | None = None
    historical_usage: HistoricalTokenUsage = field(default_factory=HistoricalTokenUsage)
    prepared_input_token_count: int | None = None
    requested_output_limit: int | None = None
    historical_response: Any = None
    tool_calls: tuple[ToolCall, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)
    generated_session: bool = False

    def __post_init__(self) -> None:
        if not self.source_request_id:
            raise ValueError("source_request_id must not be empty")
        if self.source_order < 0:
            raise ValueError("source_order must not be negative")
        if self.turn_ordinal is not None and self.turn_ordinal < 0:
            raise ValueError("turn_ordinal must not be negative")
        for field_name in ("prepared_input_token_count", "requested_output_limit"):
            value = getattr(self, field_name)
            if value is not None and value < 0:
                raise ValueError(f"{field_name} must not be negative")
        if self.source_created_at and self.source_completed_at:
            if self.source_completed_at < self.source_created_at:
                raise ValueError("source completion cannot precede source creation")
        object.__setattr__(self, "tool_calls", tuple(self.tool_calls))
        object.__setattr__(self, "metadata", _freeze(self.metadata))


@dataclass(frozen=True, slots=True)
class NormalizationRejection:
    source_ref: str
    code: str
    message: str
    profile_identity: str = ""


@dataclass(frozen=True, slots=True)
class ProfileDetectionFact:
    profile_identity: str
    conclusion: str
    evidence: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.profile_identity or not self.conclusion:
            raise ValueError("profile detection identity and conclusion must not be empty")
        object.__setattr__(self, "evidence", tuple(self.evidence))


@dataclass(frozen=True, slots=True)
class PreparedDatasetRef:
    """Minimal locator for a published prepared result."""

    location: Path
    schema_version: str = "canonical-workload-v2"
    record_format: str = "sqlite"

    def __post_init__(self) -> None:
        object.__setattr__(self, "location", Path(self.location).resolve())
        if not self.schema_version or not self.record_format:
            raise ValueError("prepared dataset schema and record format must not be empty")


@dataclass(slots=True)
class PreparationJournal:
    counts: dict[str, int] = field(default_factory=dict)
    diagnostics: dict[str, str] = field(default_factory=dict)
    rejections: tuple[NormalizationRejection, ...] = ()
    profile_detections: tuple[ProfileDetectionFact, ...] = ()
    _rejection_path: Path | None = field(default=None, init=False, repr=False)
    _rejection_connection: sqlite3.Connection | None = field(
        default=None, init=False, repr=False
    )

    REJECTION_SAMPLE_LIMIT = 100

    def __post_init__(self) -> None:
        initial = self.rejections
        self.rejections = ()
        for rejection in initial:
            self.reject(rejection)

    def record_count(self, name: str, count: int) -> None:
        if count < 0:
            raise ValueError("preparation counts must not be negative")
        self.counts[name] = count

    def increment(self, name: str, amount: int = 1) -> None:
        if amount < 0:
            raise ValueError("preparation count increments must not be negative")
        self.counts[name] = self.counts.get(name, 0) + amount

    def diagnostic(self, name: str, value: object) -> None:
        self.diagnostics[name] = str(value)

    def reject(self, rejection: NormalizationRejection) -> None:
        if self._rejection_connection is None:
            descriptor, name = tempfile.mkstemp(
                prefix="preparation-rejections-", suffix=".sqlite3"
            )
            os.close(descriptor)
            self._rejection_path = Path(name)
            self._rejection_connection = sqlite3.connect(name)
            self._rejection_connection.execute(
                "CREATE TABLE rejections (ordinal INTEGER PRIMARY KEY, source_ref TEXT NOT NULL, "
                "profile_identity TEXT NOT NULL, code TEXT NOT NULL, message TEXT NOT NULL)"
            )
        self._rejection_connection.execute(
            "INSERT INTO rejections(source_ref, profile_identity, code, message) VALUES (?, ?, ?, ?)",
            (rejection.source_ref, rejection.profile_identity, rejection.code, rejection.message),
        )
        if len(self.rejections) < self.REJECTION_SAMPLE_LIMIT:
            self.rejections = (*self.rejections, rejection)

    def iter_rejections(self) -> Iterator[NormalizationRejection]:
        if self._rejection_connection is None:
            yield from self.rejections
            return
        self._rejection_connection.commit()
        rows = self._rejection_connection.execute(
            "SELECT source_ref, code, message, profile_identity FROM rejections ORDER BY ordinal"
        )
        for row in rows:
            yield NormalizationRejection(row[0], row[1], row[2], row[3])

    def close(self) -> None:
        if self._rejection_connection is not None:
            self._rejection_connection.close()
            self._rejection_connection = None
        if self._rejection_path is not None:
            self._rejection_path.unlink(missing_ok=True)
            self._rejection_path = None


class PreparedDatasetStore:
    """Atomic SQLite persistence for a Selection-independent candidate universe."""

    SCHEMA_VERSION = "canonical-workload-v2"
    RECORD_FORMAT = "sqlite"
    DATABASE_NAME = "prepared.sqlite3"

    @classmethod
    def publish(
        cls,
        location: str | os.PathLike[str],
        *,
        records: Iterable[CanonicalWorkloadRecord],
        journal: PreparationJournal,
        construction: WorkloadConstruction,
    ) -> PreparedDatasetRef:
        target = Path(location).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.", dir=target.parent))
        connection = sqlite3.connect(staging / cls.DATABASE_NAME)
        try:
            cls._initialize(connection)
            for record in records:
                connection.execute(
                    "INSERT INTO canonical_records VALUES (?, ?, ?, ?)",
                    (
                        record.source_request_id,
                        record.source_order,
                        record.input_kind.value,
                        record_to_json(record),
                    ),
                )
            connection.commit()
            cls._write_construction(connection, construction)

            canonical = (
                record_from_json(row[0])
                for row in connection.execute(
                    "SELECT record_json FROM canonical_records ORDER BY source_order, source_request_id"
                )
            )
            for candidate in construction.iter_construct(canonical):
                connection.execute(
                    "INSERT INTO workload_candidates VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        candidate.candidate_id,
                        candidate.unit_kind.value,
                        candidate.input_kind.value,
                        candidate.source_order,
                        candidate.user_key,
                        None
                        if candidate.historical_start is None
                        else candidate.historical_start.isoformat(),
                        candidate.turn_count,
                        candidate.construction_identity,
                    ),
                )
                connection.executemany(
                    "INSERT INTO candidate_records VALUES (?, ?, ?)",
                    (
                        (candidate.candidate_id, ordinal, record_id)
                        for ordinal, record_id in enumerate(candidate.record_ids)
                    ),
                )
                journal.increment("candidates")
            connection.executemany(
                "INSERT INTO preparation_counts VALUES (?, ?)",
                sorted(journal.counts.items()),
            )
            connection.executemany(
                "INSERT INTO preparation_diagnostics VALUES (?, ?)",
                sorted(journal.diagnostics.items()),
            )
            connection.executemany(
                "INSERT INTO normalization_rejections "
                "(source_ref, profile_identity, code, message) VALUES (?, ?, ?, ?)",
                (
                    (item.source_ref, item.profile_identity, item.code, item.message)
                    for item in journal.iter_rejections()
                ),
            )
            connection.executemany(
                "INSERT INTO profile_detection_facts "
                "(profile_identity, conclusion, evidence_json) VALUES (?, ?, ?)",
                (
                    (
                        item.profile_identity,
                        item.conclusion,
                        json.dumps(item.evidence, ensure_ascii=False, separators=(",", ":")),
                    )
                    for item in journal.profile_detections
                ),
            )
            connection.commit()
            connection.close()
            if target.exists():
                if not target.is_dir():
                    raise ValueError(f"prepared dataset target is not a directory: {target}")
                os.replace(staging / cls.DATABASE_NAME, target / cls.DATABASE_NAME)
                shutil.rmtree(staging, ignore_errors=True)
            else:
                staging.rename(target)
        except BaseException:
            connection.close()
            shutil.rmtree(staging, ignore_errors=True)
            raise
        finally:
            journal.close()
        return PreparedDatasetRef(target, cls.SCHEMA_VERSION, cls.RECORD_FORMAT)

    @classmethod
    def _initialize(cls, connection: sqlite3.Connection) -> None:
        connection.executescript(
            """
            PRAGMA journal_mode=DELETE;
            CREATE TABLE prepared_dataset_metadata (
              schema_version TEXT NOT NULL,
              record_format TEXT NOT NULL
            );
            CREATE TABLE canonical_records (
              source_request_id TEXT PRIMARY KEY,
              source_order INTEGER NOT NULL,
              input_kind TEXT NOT NULL,
              record_json TEXT NOT NULL
            );
            CREATE INDEX canonical_order ON canonical_records(source_order, source_request_id);
            CREATE TABLE workload_candidates (
              candidate_id TEXT PRIMARY KEY,
              unit_kind TEXT NOT NULL,
              input_kind TEXT NOT NULL,
              source_order INTEGER NOT NULL,
              user_key TEXT,
              historical_start TEXT,
              turn_count INTEGER NOT NULL,
              construction_identity TEXT NOT NULL
            );
            CREATE TABLE candidate_records (
              candidate_id TEXT NOT NULL,
              ordinal INTEGER NOT NULL,
              source_request_id TEXT NOT NULL,
              PRIMARY KEY(candidate_id, ordinal),
              FOREIGN KEY(candidate_id) REFERENCES workload_candidates(candidate_id),
              FOREIGN KEY(source_request_id) REFERENCES canonical_records(source_request_id)
            );
            CREATE TABLE workload_construction_contract (
              singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
              contract_version TEXT NOT NULL,
              unit_kind TEXT NOT NULL,
              partition_kind TEXT NOT NULL,
              idle_gap_us INTEGER
            );
            CREATE TABLE workload_units (
              source_rank INTEGER NOT NULL,
              unit_id TEXT PRIMARY KEY,
              kind TEXT NOT NULL,
              group_key TEXT,
              user_key TEXT,
              historical_start_ns INTEGER,
              input_tokens INTEGER,
              output_tokens INTEGER,
              turn_count INTEGER NOT NULL DEFAULT 0,
              request_json TEXT,
              metadata_json TEXT NOT NULL DEFAULT '{}'
            );
            CREATE TABLE workload_turns (
              unit_id TEXT NOT NULL,
              ordinal INTEGER NOT NULL,
              turn_id TEXT NOT NULL,
              source_request_id TEXT NOT NULL,
              created_ns INTEGER,
              completed_ns INTEGER,
              input_tokens INTEGER,
              output_tokens INTEGER,
              request_json TEXT NOT NULL,
              metadata_json TEXT NOT NULL DEFAULT '{}',
              PRIMARY KEY(unit_id, ordinal),
              UNIQUE(unit_id, turn_id)
            );
            CREATE INDEX idx_units_history ON workload_units(historical_start_ns, unit_id);
            CREATE INDEX idx_units_source_rank ON workload_units(source_rank, unit_id);
            CREATE INDEX idx_turn_lookup ON workload_turns(unit_id, ordinal);
            CREATE TABLE preparation_counts (name TEXT PRIMARY KEY, value INTEGER NOT NULL);
            CREATE TABLE preparation_diagnostics (name TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE normalization_rejections (
              ordinal INTEGER PRIMARY KEY,
              source_ref TEXT NOT NULL,
              profile_identity TEXT NOT NULL,
              code TEXT NOT NULL,
              message TEXT NOT NULL
            );
            CREATE TABLE profile_detection_facts (
              ordinal INTEGER PRIMARY KEY,
              profile_identity TEXT NOT NULL,
              conclusion TEXT NOT NULL,
              evidence_json TEXT NOT NULL
            );
            """
        )
        connection.execute(
            "INSERT INTO prepared_dataset_metadata VALUES (?, ?)",
            (cls.SCHEMA_VERSION, cls.RECORD_FORMAT),
        )

    @staticmethod
    def _write_construction(
        connection: sqlite3.Connection,
        construction: WorkloadConstruction,
    ) -> None:
        from perf_benchmark.datasets.preparation.construction import (
            ConversationKeyPartition,
            UserIdleGapPartition,
        )

        partition_kind = "none"
        idle_gap_us = None
        if isinstance(construction.partition, ConversationKeyPartition):
            partition_kind = "conversation-key"
        elif isinstance(construction.partition, UserIdleGapPartition):
            partition_kind = "user-idle-gap"
            idle_gap_us = int(construction.partition.idle_gap.total_seconds() * 1_000_000)
        connection.execute(
            "INSERT INTO workload_construction_contract VALUES (1, ?, ?, ?, ?)",
            (
                construction.contract_version,
                construction.unit_kind.value,
                partition_kind,
                idle_gap_us,
            ),
        )

    @classmethod
    def reference(cls, location: str | os.PathLike[str]) -> PreparedDatasetRef:
        target = Path(location).resolve()
        database = target / cls.DATABASE_NAME
        if not database.is_file():
            raise ValueError(f"prepared dataset database does not exist: {database}")
        with sqlite3.connect(database) as connection:
            schema_version, record_format = cls._read_identity(connection)
        if (schema_version, record_format) != (cls.SCHEMA_VERSION, cls.RECORD_FORMAT):
            raise ValueError(
                "unsupported prepared dataset identity: "
                f"{(schema_version, record_format)!r}"
            )
        return PreparedDatasetRef(target, schema_version, record_format)

    @classmethod
    @contextmanager
    def _connect(cls, prepared: PreparedDatasetRef) -> Iterator[sqlite3.Connection]:
        database = prepared.location / cls.DATABASE_NAME
        if not database.is_file():
            raise ValueError(f"prepared dataset database does not exist: {database}")
        connection = sqlite3.connect(database)
        reference_identity = (prepared.schema_version, prepared.record_format)
        artifact_identity = cls._read_identity(connection)
        expected_identity = (cls.SCHEMA_VERSION, cls.RECORD_FORMAT)
        if artifact_identity != expected_identity or reference_identity != artifact_identity:
            connection.close()
            raise ValueError(
                "prepared dataset identity mismatch: "
                f"reference={reference_identity!r}, artifact={artifact_identity!r}"
            )
        try:
            yield connection
        finally:
            connection.close()

    @staticmethod
    def _read_identity(connection: sqlite3.Connection) -> tuple[str, str]:
        try:
            row = connection.execute(
                "SELECT schema_version, record_format FROM prepared_dataset_metadata"
            ).fetchone()
        except sqlite3.Error as error:
            raise ValueError("prepared dataset artifact has no readable identity") from error
        if row is None:
            raise ValueError("prepared dataset artifact has no identity")
        return str(row[0]), str(row[1])

    @staticmethod
    def _project_runtime_unit(connection: sqlite3.Connection, candidate: object) -> None:
        from perf_benchmark.datasets.pipeline.serde import request_to_json
        from perf_benchmark.datasets.preparation.construction import WorkloadUnitKind
        from perf_benchmark.datasets.preparation.downstream import canonical_request

        def load(record_id: str) -> CanonicalWorkloadRecord:
            row = connection.execute(
                "SELECT record_json FROM canonical_records WHERE source_request_id = ?",
                (record_id,),
            ).fetchone()
            if row is None:
                raise ValueError(
                    f"candidate references missing canonical record {record_id!r}"
                )
            return record_from_json(row[0])

        if candidate.unit_kind is WorkloadUnitKind.INDEPENDENT:
            record = load(candidate.record_ids[0])
            request = canonical_request(record)
            connection.execute(
                "INSERT INTO workload_units VALUES (?, ?, 'request', NULL, ?, ?, ?, ?, 1, ?, ?)",
                (
                    candidate.source_order,
                    candidate.candidate_id,
                    candidate.user_key,
                    _datetime_ns(candidate.historical_start),
                    request.expected_input_tokens,
                    record.historical_usage.completion_tokens,
                    request_to_json(request),
                    json.dumps(record_to_obj(record)["metadata"], separators=(",", ":")),
                ),
            )
            return
        connection.execute(
            "INSERT INTO workload_units VALUES (?, ?, 'conversation', ?, ?, ?, NULL, NULL, ?, NULL, '{}')",
            (
                candidate.source_order,
                candidate.candidate_id,
                candidate.candidate_id,
                candidate.user_key,
                _datetime_ns(candidate.historical_start),
                candidate.turn_count,
            ),
        )
        for ordinal, record_id in enumerate(candidate.record_ids):
            record = load(record_id)
            request = canonical_request(record)
            connection.execute(
                "INSERT INTO workload_turns VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    candidate.candidate_id,
                    ordinal,
                    record.source_request_id,
                    record.source_request_id,
                    _datetime_ns(record.source_created_at),
                    _datetime_ns(record.source_completed_at),
                    request.expected_input_tokens,
                    record.historical_usage.completion_tokens,
                    request_to_json(request),
                    json.dumps(record_to_obj(record)["metadata"], separators=(",", ":")),
                ),
            )

    @classmethod
    def open_records(cls, prepared: PreparedDatasetRef) -> Iterator[CanonicalWorkloadRecord]:
        with cls._connect(prepared) as connection:
            rows = connection.execute(
                "SELECT record_json FROM canonical_records ORDER BY source_order, source_request_id"
            )
            for row in rows:
                yield record_from_json(row[0])

    @classmethod
    def open_construction(cls, prepared: PreparedDatasetRef) -> WorkloadConstruction:
        from perf_benchmark.datasets.preparation.construction import (
            ConversationKeyPartition,
            UserIdleGapPartition,
            WorkloadConstruction,
            WorkloadUnitKind,
        )

        with cls._connect(prepared) as connection:
            try:
                row = connection.execute(
                    "SELECT contract_version, unit_kind, partition_kind, idle_gap_us "
                    "FROM workload_construction_contract WHERE singleton = 1"
                ).fetchone()
            except sqlite3.Error as error:
                raise ValueError(
                    "prepared dataset has no readable Workload Construction contract"
                ) from error
        if row is None:
            raise ValueError("prepared dataset has no Workload Construction contract")
        contract_version, unit_kind, partition_kind, idle_gap_us = row
        if partition_kind == "none":
            partition = None
        elif partition_kind == "conversation-key":
            partition = ConversationKeyPartition()
        elif partition_kind == "user-idle-gap" and idle_gap_us is not None:
            partition = UserIdleGapPartition(timedelta(microseconds=int(idle_gap_us)))
        else:
            raise ValueError("prepared dataset has an invalid Workload Construction contract")
        return WorkloadConstruction(
            WorkloadUnitKind(unit_kind),
            partition,
            str(contract_version),
        )

    @classmethod
    def open_candidates(cls, prepared: PreparedDatasetRef) -> Iterator[WorkloadCandidate]:
        from perf_benchmark.datasets.preparation.construction import (
            WorkloadCandidate,
            WorkloadUnitKind,
            candidate_membership,
        )

        construction_identity = cls.open_construction(prepared).identity
        with cls._connect(prepared) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                "SELECT * FROM workload_candidates ORDER BY source_order, candidate_id"
            )
            for row in rows:
                if row["construction_identity"] != construction_identity:
                    raise ValueError(
                        "candidate does not belong to the persisted Workload Construction contract"
                    )
                yield WorkloadCandidate(
                    row["candidate_id"],
                    WorkloadUnitKind(row["unit_kind"]),
                    CanonicalInputKind(row["input_kind"]),
                    candidate_membership(
                        prepared.location / cls.DATABASE_NAME,
                        row["candidate_id"],
                        row["turn_count"],
                    ),
                    row["source_order"],
                    row["user_key"],
                    None
                    if row["historical_start"] is None
                    else datetime.fromisoformat(row["historical_start"]),
                    row["turn_count"],
                    row["construction_identity"],
                )

    @classmethod
    def open_candidate(
        cls, prepared: PreparedDatasetRef, candidate_id: str
    ) -> WorkloadCandidate:
        """Open one lightweight Candidate without scanning the candidate universe."""
        from perf_benchmark.datasets.preparation.construction import (
            WorkloadCandidate,
            WorkloadUnitKind,
            candidate_membership,
        )

        construction_identity = cls.open_construction(prepared).identity
        with cls._connect(prepared) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                "SELECT * FROM workload_candidates WHERE candidate_id = ?",
                (candidate_id,),
            ).fetchone()
        if row is None:
            raise KeyError(candidate_id)
        if row["construction_identity"] != construction_identity:
            raise ValueError(
                "candidate does not belong to the persisted Workload Construction contract"
            )
        return WorkloadCandidate(
            row["candidate_id"],
            WorkloadUnitKind(row["unit_kind"]),
            CanonicalInputKind(row["input_kind"]),
            candidate_membership(
                prepared.location / cls.DATABASE_NAME,
                row["candidate_id"],
                row["turn_count"],
            ),
            row["source_order"],
            row["user_key"],
            None
            if row["historical_start"] is None
            else datetime.fromisoformat(row["historical_start"]),
            row["turn_count"],
            row["construction_identity"],
        )

    @classmethod
    def open_candidate_records(
        cls, prepared: PreparedDatasetRef, candidate_id: str
    ) -> Iterator[CanonicalWorkloadRecord]:
        with cls._connect(prepared) as connection:
            exists = connection.execute(
                "SELECT 1 FROM workload_candidates WHERE candidate_id = ?",
                (candidate_id,),
            ).fetchone()
            if exists is None:
                raise KeyError(candidate_id)
            rows = connection.execute(
                "SELECT records.record_json "
                "FROM candidate_records AS members "
                "JOIN canonical_records AS records "
                "ON records.source_request_id = members.source_request_id "
                "WHERE members.candidate_id = ? ORDER BY members.ordinal",
                (candidate_id,),
            )
            for row in rows:
                yield record_from_json(row[0])

    @classmethod
    def open_journal(cls, prepared: PreparedDatasetRef) -> PreparationJournal:
        with cls._connect(prepared) as connection:
            counts = dict(connection.execute("SELECT name, value FROM preparation_counts"))
            diagnostics = dict(
                connection.execute("SELECT name, value FROM preparation_diagnostics")
            )
            sample = tuple(
                NormalizationRejection(row[0], row[2], row[3], row[1])
                for row in connection.execute(
                    "SELECT source_ref, profile_identity, code, message "
                    "FROM normalization_rejections ORDER BY ordinal LIMIT ?",
                    (PreparationJournal.REJECTION_SAMPLE_LIMIT,),
                )
            )
            detections = tuple(
                ProfileDetectionFact(row[0], row[1], tuple(json.loads(row[2])))
                for row in connection.execute(
                    "SELECT profile_identity, conclusion, evidence_json "
                    "FROM profile_detection_facts ORDER BY ordinal"
                )
            )
        journal = PreparationJournal(
            counts=counts,
            diagnostics=diagnostics,
            profile_detections=detections,
        )
        journal.rejections = sample
        return journal

    @classmethod
    def set_diagnostic(
        cls, prepared: PreparedDatasetRef, name: str, value: object
    ) -> None:
        with cls._connect(prepared) as connection:
            connection.execute(
                "INSERT INTO preparation_diagnostics(name, value) VALUES (?, ?) "
                "ON CONFLICT(name) DO UPDATE SET value = excluded.value",
                (name, str(value)),
            )
            connection.commit()

    @classmethod
    def iter_rejections(cls, prepared: PreparedDatasetRef) -> Iterator[NormalizationRejection]:
        with cls._connect(prepared) as connection:
            rows = connection.execute(
                "SELECT source_ref, profile_identity, code, message "
                "FROM normalization_rejections ORDER BY ordinal"
            )
            for row in rows:
                yield NormalizationRejection(row[0], row[2], row[3], row[1])

def _freeze(value: Mapping[str, Any]) -> Mapping[str, Any]:
    return {str(key): _freeze_value(item) for key, item in value.items()}


def _datetime_ns(value: datetime | None) -> int | None:
    return None if value is None else int(value.timestamp() * 1_000_000_000)


def _freeze_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return _freeze(value)
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_value(item) for item in value)
    return value


def _jsonable(value: Any) -> Any:
    if isinstance(value, MediaLocator):
        return {
            "_canonical_type": "media-locator",
            "kind": value.kind,
            "uri": value.uri,
            "mime_type": value.mime_type,
            "identity": value.identity,
            "size_bytes": value.size_bytes,
        }
    if isinstance(value, MediaReference):
        return {
            "_canonical_type": "media-reference",
            "kind": value.kind,
            "uri": value.uri,
            "mime_type": value.mime_type,
            "sha256": value.sha256,
            "size_bytes": value.size_bytes,
            "source_uri": value.source_uri,
        }
    if isinstance(value, TextPart):
        return {"_canonical_type": "text-part", "text": value.text}
    if isinstance(value, ToolDefinition):
        return {"_canonical_type": "tool-definition", "name": value.name, "payload": _jsonable(value.payload)}
    if isinstance(value, ToolCall):
        return {
            "_canonical_type": "tool-call",
            "call_id": value.call_id,
            "name": value.name,
            "arguments": _jsonable(value.arguments),
            "result": _jsonable(value.result),
        }
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, datetime):
        return {"_canonical_type": "datetime", "value": value.isoformat()}
    return value


def _from_jsonable(value: Any) -> Any:
    if isinstance(value, list):
        return tuple(_from_jsonable(item) for item in value)
    if not isinstance(value, Mapping):
        return value
    marker = value.get("_canonical_type")
    if marker == "media-locator":
        return MediaLocator(value["kind"], value["uri"], value.get("mime_type"), value.get("identity"), value.get("size_bytes"))
    if marker == "media-reference":
        return MediaReference(
            kind=value["kind"], uri=value["uri"], mime_type=value.get("mime_type"),
            sha256=value.get("sha256"), size_bytes=value.get("size_bytes"), source_uri=value.get("source_uri"),
        )
    if marker == "text-part":
        return TextPart(value["text"])
    if marker == "tool-definition":
        return ToolDefinition(value["name"], value.get("payload") or {})
    if marker == "tool-call":
        return ToolCall(value["call_id"], value["name"], value.get("arguments") or {}, value.get("result"))
    if marker == "datetime":
        return datetime.fromisoformat(value["value"])
    return {str(key): _from_jsonable(item) for key, item in value.items() if key != "_canonical_type"}


def _input_to_obj(value: ModelInput) -> dict[str, Any]:
    if isinstance(value, ChatInput):
        return {
            "kind": CanonicalInputKind.CHAT.value,
            "messages": [
                {"role": item.role, "content": _jsonable(item.content), "extra": _jsonable(item.extra)}
                for item in value.messages
            ],
            "tools": _jsonable(value.tools),
            "tool_choice": _jsonable(value.tool_choice),
        }
    if isinstance(value, CompletionInput):
        return {"kind": CanonicalInputKind.COMPLETION.value, "prompt": value.prompt}
    if isinstance(value, EmbeddingInput):
        return {"kind": CanonicalInputKind.EMBEDDING.value, "texts": _jsonable(value.texts)}
    if isinstance(value, RerankInput):
        return {"kind": CanonicalInputKind.RERANK.value, "query": value.query, "documents": _jsonable(value.documents)}
    if isinstance(value, AudioInput):
        return {"kind": CanonicalInputKind.AUDIO.value, "media": _jsonable(value.media)}
    raise TypeError(f"unsupported model input: {type(value)!r}")


def _input_from_obj(value: Mapping[str, Any]) -> ModelInput:
    kind = value["kind"]
    if kind == CanonicalInputKind.CHAT.value:
        return ChatInput(
            messages=tuple(
                Message(
                    item["role"], _from_jsonable(item.get("content")), _from_jsonable(item.get("extra") or {})
                )
                for item in value["messages"]
            ),
            tools=tuple(_from_jsonable(value.get("tools") or ())),
            tool_choice=_from_jsonable(value.get("tool_choice")),
        )
    if kind == CanonicalInputKind.COMPLETION.value:
        return CompletionInput(value["prompt"])
    if kind == CanonicalInputKind.EMBEDDING.value:
        return EmbeddingInput(tuple(_from_jsonable(value["texts"])))
    if kind == CanonicalInputKind.RERANK.value:
        return RerankInput(value["query"], tuple(_from_jsonable(value["documents"])))
    if kind == CanonicalInputKind.AUDIO.value:
        media = _from_jsonable(value["media"])
        if isinstance(media, MediaLocator):
            media = MediaReference(media.kind, media.uri, media.mime_type, size_bytes=media.size_bytes)
        return AudioInput(media)
    raise ValueError(f"unsupported canonical input kind: {kind!r}")


def record_to_obj(record: CanonicalWorkloadRecord) -> dict[str, Any]:
    usage = record.historical_usage
    return {
        "source_request_id": record.source_request_id,
        "model_input": _input_to_obj(record.model_input),
        "input_kind": record.input_kind.value,
        "source_order": record.source_order,
        "user_key": record.user_key,
        "conversation_key": record.conversation_key,
        "turn_ordinal": record.turn_ordinal,
        "source_created_at": _jsonable(record.source_created_at),
        "source_completed_at": _jsonable(record.source_completed_at),
        "historical_usage": {"prompt_tokens": usage.prompt_tokens, "completion_tokens": usage.completion_tokens},
        "prepared_input_token_count": record.prepared_input_token_count,
        "requested_output_limit": record.requested_output_limit,
        "historical_response": _jsonable(record.historical_response),
        "tool_calls": _jsonable(record.tool_calls),
        "metadata": _jsonable(record.metadata),
        "generated_session": record.generated_session,
    }


def record_from_obj(value: Mapping[str, Any]) -> CanonicalWorkloadRecord:
    return CanonicalWorkloadRecord(
        source_request_id=str(value["source_request_id"]),
        model_input=_input_from_obj(value["model_input"]),
        input_kind=CanonicalInputKind(value["input_kind"]),
        source_order=int(value["source_order"]),
        user_key=value.get("user_key"),
        conversation_key=value.get("conversation_key"),
        turn_ordinal=value.get("turn_ordinal"),
        source_created_at=_from_jsonable(value.get("source_created_at")),
        source_completed_at=_from_jsonable(value.get("source_completed_at")),
        historical_usage=HistoricalTokenUsage(**(value.get("historical_usage") or {})),
        prepared_input_token_count=value.get("prepared_input_token_count"),
        requested_output_limit=value.get("requested_output_limit"),
        historical_response=_from_jsonable(value.get("historical_response")),
        tool_calls=tuple(_from_jsonable(value.get("tool_calls") or ())),
        metadata=_from_jsonable(value.get("metadata") or {}),
        generated_session=bool(value.get("generated_session", False)),
    )


def record_to_json(record: CanonicalWorkloadRecord) -> str:
    return json.dumps(record_to_obj(record), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def record_from_json(value: str) -> CanonicalWorkloadRecord:
    return record_from_obj(json.loads(value))


CanonicalRecordStore = PreparedDatasetStore


__all__ = [
    "CanonicalInputKind", "CanonicalRecordStore", "CanonicalWorkloadRecord", "HistoricalTokenUsage",
    "MediaLocator", "NormalizationRejection", "PreparationJournal", "ProfileDetectionFact",
    "PreparedDatasetRef",
    "PreparedDatasetStore", "ToolCall", "ToolDefinition", "record_from_json", "record_to_json",
    "record_from_obj", "record_to_obj",
]
