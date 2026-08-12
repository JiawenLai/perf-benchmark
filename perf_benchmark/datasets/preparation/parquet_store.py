from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import tempfile
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from perf_benchmark.datasets.preparation.canonical_arrow import (
    CANONICAL_SCHEMA,
    canonical_record,
    canonical_record_row,
)

_PARQUET_BATCH_ROWS = 512
logger = logging.getLogger(__name__)
REJECTION_SCHEMA = pa.schema(
    (
        pa.field("ordinal", pa.int64(), nullable=False),
        pa.field("source_ref", pa.string(), nullable=False),
        pa.field("profile_identity", pa.string(), nullable=False),
        pa.field("code", pa.string(), nullable=False),
        pa.field("message", pa.string(), nullable=False),
    )
)


class _CanonicalMembership(Sequence[str]):
    def __init__(
        self, path: Path, candidate_id: str, count: int, workload_view: str
    ) -> None:
        self._path = path
        self._candidate_id = candidate_id
        self._count = count
        self._workload_view = workload_view

    @property
    def _identity_column(self) -> str:
        return "request_projection_id" if self._workload_view == "request" else "session_key"

    @property
    def _order_column(self) -> str:
        return "source_order" if self._workload_view == "request" else "turn_ordinal"

    def __len__(self) -> int:
        return self._count

    def __iter__(self) -> Iterator[str]:
        with _duckdb() as connection:
            rows = connection.execute(
                "SELECT source_request_id FROM read_parquet(?) "
                f"WHERE {self._identity_column} = ? ORDER BY {self._order_column}, source_request_id",
                (str(self._path), self._candidate_id),
            ).to_arrow_reader(_PARQUET_BATCH_ROWS)
            for batch in rows:
                column = batch.column("source_request_id")
                for index in range(batch.num_rows):
                    yield str(column[index].as_py())

    def __getitem__(self, index: int | slice) -> str | tuple[str, ...]:
        if isinstance(index, slice):
            return tuple(self)[index]
        normalized = index if index >= 0 else self._count + index
        if normalized < 0 or normalized >= self._count:
            raise IndexError(index)
        with _duckdb() as connection:
            row = connection.execute(
                "SELECT source_request_id FROM read_parquet(?) "
                f"WHERE {self._identity_column} = ? "
                f"ORDER BY {self._order_column}, source_request_id LIMIT 1 OFFSET ?",
                (str(self._path), self._candidate_id, normalized),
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
        return f"CanonicalMembership(candidate_id={self._candidate_id!r}, count={self._count})"


class PreparedDatasetStore:
    """Immutable Parquet persistence for the complete Selection-independent scope."""

    SCHEMA_VERSION = "canonical-workload-v6"
    RECORD_FORMAT = "parquet"
    METADATA_NAME = "metadata.json"
    CANONICAL_NAME = "canonical_records.parquet"
    REJECTIONS_NAME = "normalization_rejections.parquet"
    ARTIFACT_NAMES = (
        CANONICAL_NAME,
        REJECTIONS_NAME,
        METADATA_NAME,
    )

    @classmethod
    def publish(
        cls,
        location,
        *,
        records,
        journal,
        memory_budget_mb: int = 128,
    ):
        from perf_benchmark.datasets.preparation import PreparedDatasetRef

        target = Path(location).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.", dir=target.parent))
        try:
            _write_rows(
                staging / cls.CANONICAL_NAME,
                CANONICAL_SCHEMA,
                (
                    canonical_record_row(record)
                    for record in records
                ),
            )
            population_counts = cls._validate_and_count(
                staging / cls.CANONICAL_NAME,
                memory_budget_mb=memory_budget_mb,
            )
            for name, count in population_counts.items():
                journal.record_count(name, count)
            _write_rows(
                staging / cls.REJECTIONS_NAME,
                REJECTION_SCHEMA,
                (
                    {
                        "ordinal": ordinal,
                        "source_ref": item.source_ref,
                        "profile_identity": item.profile_identity,
                        "code": item.code,
                        "message": item.message,
                    }
                    for ordinal, item in enumerate(journal.iter_rejections())
                ),
            )
            rejection_counts = dict(sorted(journal.rejection_counts.items()))
            accepted_count = population_counts["accepted_canonical_records"]
            rejected_count = sum(rejection_counts.values())
            source_rows = journal.counts.get("source_rows", accepted_count + rejected_count)
            journal.counts = {
                "source_rows": source_rows,
                "accepted_canonical_records": accepted_count,
                "rejected_records": rejected_count,
                "request_projection_candidates": population_counts[
                    "request_projection_candidates"
                ],
                "source_session_population": population_counts[
                    "source_session_population"
                ],
                "executable_session_population": population_counts[
                    "executable_session_population"
                ],
            }
            metadata = {
                "schema_version": cls.SCHEMA_VERSION,
                "record_format": cls.RECORD_FORMAT,
                "counts": dict(sorted(journal.counts.items())),
                "rejection_counts": rejection_counts,
                "diagnostics": dict(sorted(journal.diagnostics.items())),
            }
            metadata["artifact_identity"] = cls._artifact_identity(staging, metadata)
            _write_json(staging / cls.METADATA_NAME, metadata)
            _publish_directory(staging, target)
            logger.info(
                "prepared_dataset_published source_rows=%d accepted_canonical_records=%d "
                "rejected_records=%d request_projection_candidates=%d "
                "source_session_population=%d executable_session_population=%d "
                "rejection_counts=%s",
                journal.counts.get("source_rows", 0),
                journal.counts.get("accepted_canonical_records", 0),
                journal.counts.get("rejected_records", 0),
                journal.counts.get("request_projection_candidates", 0),
                journal.counts.get("source_session_population", 0),
                journal.counts.get("executable_session_population", 0),
                json.dumps(rejection_counts, sort_keys=True, separators=(",", ":")),
            )
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        finally:
            journal.close()
        return PreparedDatasetRef(
            target,
            cls.SCHEMA_VERSION,
            cls.RECORD_FORMAT,
            str(metadata["artifact_identity"]),
        )

    @classmethod
    def _validate_and_count(
        cls, path: Path, *, memory_budget_mb: int
    ) -> dict[str, int]:
        with _duckdb(memory_budget_mb) as connection:
            duplicate = connection.execute(
                "SELECT source_request_id FROM read_parquet(?) "
                "GROUP BY source_request_id HAVING COUNT(*) > 1 LIMIT 1",
                (str(path),),
            ).fetchone()
            if duplicate is not None:
                raise ValueError(f"duplicate source request identity: {duplicate[0]!r}")
            duplicate_projection = connection.execute(
                "SELECT request_projection_id FROM read_parquet(?) "
                "WHERE request_projection_id IS NOT NULL GROUP BY request_projection_id "
                "HAVING COUNT(*) > 1 LIMIT 1",
                (str(path),),
            ).fetchone()
            if duplicate_projection is not None:
                raise ValueError(
                    f"duplicate Request Projection identity: {duplicate_projection[0]!r}"
                )
            partial_session = connection.execute(
                "SELECT source_request_id FROM read_parquet(?) "
                "WHERE (session_key IS NULL) <> (turn_ordinal IS NULL) LIMIT 1",
                (str(path),),
            ).fetchone()
            if partial_session is not None:
                raise ValueError(
                    "Session Membership and Turn order must be declared together for "
                    f"{partial_session[0]!r}"
                )
            invalid_session = connection.execute(
                "WITH turns AS ("
                "SELECT session_key, COUNT(*) AS turn_count, COUNT(turn_ordinal) AS ordinal_count, "
                "MIN(turn_ordinal) AS first_ordinal, MAX(turn_ordinal) AS last_ordinal, "
                "COUNT(DISTINCT turn_ordinal) AS distinct_ordinals "
                "FROM read_parquet(?) WHERE session_key IS NOT NULL GROUP BY session_key) "
                "SELECT session_key FROM turns WHERE ordinal_count <> turn_count "
                "OR first_ordinal <> 0 OR last_ordinal <> turn_count - 1 "
                "OR distinct_ordinals <> turn_count LIMIT 1",
                (str(path),),
            ).fetchone()
            if invalid_session is not None:
                raise ValueError(f"Session {invalid_session[0]!r} has incoherent Turn ordinals")
            values = connection.execute(
                "SELECT "
                "COUNT(*), "
                "COUNT(*) FILTER (WHERE request_projection_id IS NOT NULL), "
                "COUNT(DISTINCT session_key) FILTER (WHERE session_key IS NOT NULL) "
                "FROM read_parquet(?)",
                (str(path),),
            ).fetchone()
        accepted_count, request_count, session_count = (int(value or 0) for value in values)
        return {
            "accepted_canonical_records": accepted_count,
            "request_projection_candidates": request_count,
            "source_session_population": session_count,
            "executable_session_population": session_count,
        }

    @classmethod
    def reference(cls, location):
        from perf_benchmark.datasets.preparation import PreparedDatasetRef

        target = Path(location).resolve()
        metadata = cls._read_metadata(target)
        identity = str(metadata.get("artifact_identity", ""))
        if (metadata.get("schema_version"), metadata.get("record_format")) != (
            cls.SCHEMA_VERSION,
            cls.RECORD_FORMAT,
        ):
            raise ValueError("unsupported prepared dataset identity")
        if not identity or identity != cls._artifact_identity(target, metadata):
            raise ValueError("prepared dataset artifact identity mismatch")
        return PreparedDatasetRef(
            target, cls.SCHEMA_VERSION, cls.RECORD_FORMAT, identity
        )

    @classmethod
    def _read_metadata(cls, location: Path) -> dict[str, Any]:
        missing = [name for name in cls.ARTIFACT_NAMES if not (location / name).is_file()]
        if missing:
            raise ValueError(
                "prepared dataset artifact is incomplete: " + ", ".join(missing)
            )
        try:
            value = json.loads((location / cls.METADATA_NAME).read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise ValueError("prepared dataset metadata is unreadable") from error
        if not isinstance(value, dict):
            raise ValueError("prepared dataset metadata must be an object")
        return value

    @classmethod
    def _validate(cls, prepared) -> dict[str, Any]:
        metadata = cls._read_metadata(prepared.location)
        observed = (
            metadata.get("schema_version"),
            metadata.get("record_format"),
            metadata.get("artifact_identity"),
        )
        expected = (
            prepared.schema_version,
            prepared.record_format,
            prepared.artifact_identity,
        )
        if observed != expected or expected[:2] != (cls.SCHEMA_VERSION, cls.RECORD_FORMAT):
            raise ValueError(
                f"prepared dataset identity mismatch: reference={expected!r}, artifact={observed!r}"
            )
        if observed[2] != cls._artifact_identity(prepared.location, metadata):
            raise ValueError("prepared dataset artifact identity mismatch")
        return metadata

    @classmethod
    def _artifact_identity(cls, location: Path, metadata: Mapping[str, Any]) -> str:
        digest = hashlib.sha256(b"prepared-dataset-parquet-v1\0")
        base = {key: value for key, value in metadata.items() if key != "artifact_identity"}
        digest.update(_json_bytes(base))
        for name in cls.ARTIFACT_NAMES[:-1]:
            with (location / name).open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    digest.update(chunk)
        return digest.hexdigest()

    @classmethod
    def open_records(cls, prepared):
        cls._validate(prepared)
        yield from _iter_canonical_path(prepared.location / cls.CANONICAL_NAME)

    @classmethod
    def open_candidates(cls, prepared, construction):
        cls._validate(prepared)
        yield from _iter_candidates(
            prepared.location / cls.CANONICAL_NAME,
            construction.workload_view.value,
            construction.identity,
        )

    @classmethod
    def open_candidate(cls, prepared, construction, candidate_id: str):
        cls._validate(prepared)
        workload_view = construction.workload_view.value
        construction_identity = construction.identity
        path = prepared.location / cls.CANONICAL_NAME
        if workload_view == "request":
            query = (
                "SELECT request_projection_id, MIN(input_kind), MIN(source_order), "
                "MIN(user_key), MIN(source_created_at), COUNT(*) "
                "FROM read_parquet(?) WHERE request_projection_id = ? "
                "GROUP BY request_projection_id"
            )
        elif workload_view == "session":
            query = (
                "SELECT session_key, MIN(input_kind), MIN(source_order), MIN(user_key), "
                "MIN(source_created_at), COUNT(*) FROM read_parquet(?) "
                "WHERE session_key = ? GROUP BY session_key"
            )
        else:
            raise ValueError(f"unsupported Workload View: {workload_view!r}")
        with _duckdb() as connection:
            reader = connection.execute(
                query, (str(path), candidate_id)
            ).to_arrow_reader(1)
            batch = next(iter(reader), None)
        if batch is None or batch.num_rows == 0:
            raise KeyError(candidate_id)
        from perf_benchmark.core.models import WorkloadView
        from perf_benchmark.datasets.preparation import CanonicalInputKind
        from perf_benchmark.datasets.preparation.construction import WorkloadCandidate

        values = tuple(column[0].as_py() for column in batch.columns)
        candidate, input_kind, source_order, user_key, historical_start, count = values
        return WorkloadCandidate(
            str(candidate),
            WorkloadView(workload_view),
            CanonicalInputKind(str(input_kind)),
            _CanonicalMembership(path, str(candidate), int(count), workload_view),
            int(source_order),
            user_key,
            historical_start,
            int(count),
            construction_identity,
        )

    @classmethod
    def open_candidate_records(cls, prepared, construction, candidate_id: str):
        cls._validate(prepared)
        candidate = cls.open_candidate(prepared, construction, candidate_id)
        record_path = prepared.location / cls.CANONICAL_NAME
        identity_column = (
            "request_projection_id"
            if candidate.workload_view.value == "request"
            else "session_key"
        )
        order_column = (
            "source_order" if candidate.workload_view.value == "request" else "turn_ordinal"
        )
        with _duckdb() as connection:
            reader = connection.execute(
                f"SELECT * FROM read_parquet(?) WHERE {identity_column} = ? "
                f"ORDER BY {order_column}, source_request_id",
                (str(record_path), candidate.candidate_id),
            ).to_arrow_reader(_PARQUET_BATCH_ROWS)
            for batch in reader:
                for index in range(batch.num_rows):
                    yield canonical_record(batch, index)

    @classmethod
    def open_journal(cls, prepared):
        from perf_benchmark.datasets.preparation import (
            PreparationJournal,
        )

        value = cls._validate(prepared)
        sample_values = []
        for ordinal, item in enumerate(cls.iter_rejections(prepared)):
            if ordinal >= PreparationJournal.REJECTION_SAMPLE_LIMIT:
                break
            sample_values.append(item)
        sample = tuple(sample_values)
        journal = PreparationJournal(
            counts=dict(value.get("counts", {})),
            diagnostics=dict(value.get("diagnostics", {})),
            rejections=sample,
        )
        journal._rejection_counts.update(value.get("rejection_counts", {}))
        return journal

    @classmethod
    def iter_rejections(cls, prepared):
        from perf_benchmark.datasets.preparation import NormalizationRejection

        cls._validate(prepared)
        path = prepared.location / cls.REJECTIONS_NAME
        with _duckdb() as connection:
            reader = connection.execute(
                "SELECT source_ref, code, message, profile_identity "
                "FROM read_parquet(?) ORDER BY ordinal",
                (str(path),),
            ).to_arrow_reader(_PARQUET_BATCH_ROWS)
            for batch in reader:
                for index in range(batch.num_rows):
                    yield NormalizationRejection(
                        batch.column("source_ref")[index].as_py(),
                        batch.column("code")[index].as_py(),
                        batch.column("message")[index].as_py(),
                        batch.column("profile_identity")[index].as_py(),
                    )


def _iter_canonical_path(path: Path):
    with _duckdb() as connection:
        reader = connection.execute(
            "SELECT * FROM read_parquet(?) ORDER BY source_order, source_request_id",
            (str(path),),
        ).to_arrow_reader(_PARQUET_BATCH_ROWS)
        for batch in reader:
            for index in range(batch.num_rows):
                yield canonical_record(batch, index)


def _iter_candidates(path: Path, workload_view: str, construction_identity: str):
    from perf_benchmark.core.models import WorkloadView
    from perf_benchmark.datasets.preparation import CanonicalInputKind
    from perf_benchmark.datasets.preparation.construction import WorkloadCandidate

    if workload_view == "request":
        query = (
            "SELECT request_projection_id AS candidate_id, input_kind, source_order, user_key, "
            "source_created_at AS historical_start, 1 AS turn_count "
            "FROM read_parquet(?) WHERE request_projection_id IS NOT NULL "
            "ORDER BY source_order, candidate_id"
        )
    elif workload_view == "session":
        query = (
            "SELECT session_key AS candidate_id, MIN(input_kind) AS input_kind, "
            "MIN(source_order) AS source_order, MIN(user_key) AS user_key, "
            "MIN(source_created_at) AS historical_start, COUNT(*) AS turn_count "
            "FROM read_parquet(?) WHERE session_key IS NOT NULL GROUP BY session_key "
            "ORDER BY source_order, candidate_id"
        )
    else:
        raise ValueError(f"unsupported Workload View: {workload_view!r}")
    with _duckdb() as connection:
        reader = connection.execute(query, (str(path),)).to_arrow_reader(_PARQUET_BATCH_ROWS)
        for batch in reader:
            for index in range(batch.num_rows):
                def value(name: str):
                    return batch.column(name)[index].as_py()

                count = int(value("turn_count"))
                candidate_id = str(value("candidate_id"))
                yield WorkloadCandidate(
                    candidate_id,
                    WorkloadView(workload_view),
                    CanonicalInputKind(value("input_kind")),
                    _CanonicalMembership(path, candidate_id, count, workload_view),
                    int(value("source_order")),
                    value("user_key"),
                    value("historical_start"),
                    count,
                    construction_identity,
                )


def _write_rows(path: Path, schema: pa.Schema, rows: Iterable[Mapping[str, Any]]) -> None:
    writer = pq.ParquetWriter(path, schema)
    buffered: list[Mapping[str, Any]] = []
    try:
        for row in rows:
            buffered.append(row)
            if len(buffered) >= _PARQUET_BATCH_ROWS:
                _flush(writer, schema, buffered)
        _flush(writer, schema, buffered)
    finally:
        writer.close()


def _flush(
    writer: pq.ParquetWriter,
    schema: pa.Schema,
    rows: list[Mapping[str, Any]],
) -> None:
    if not rows:
        return
    writer.write_batch(pa.RecordBatch.from_pylist(rows, schema=schema))
    rows.clear()


def _json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _json_bytes(value: Any) -> bytes:
    return _json_text(value).encode("utf-8")


def _write_json(path: Path, value: Mapping[str, Any]) -> None:
    path.write_bytes(_json_bytes(value))


def _publish_directory(staging: Path, target: Path) -> None:
    if not target.exists():
        staging.rename(target)
        return
    retired = target.parent / f".{target.name}.retired-{os.getpid()}"
    retired.exists() and shutil.rmtree(retired)
    os.replace(target, retired)
    try:
        os.replace(staging, target)
    except BaseException:
        os.replace(retired, target)
        raise
    shutil.rmtree(retired)


@contextmanager
def _duckdb(memory_budget_mb: int = 128):
    connection = duckdb.connect()
    connection.execute(f"SET memory_limit='{max(memory_budget_mb, 1)}MB'")
    connection.execute("SET threads=2")
    connection.execute("SET preserve_insertion_order=false")
    try:
        yield connection
    finally:
        connection.close()


__all__ = ["PreparedDatasetStore"]
