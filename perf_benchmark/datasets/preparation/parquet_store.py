from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq


_PARQUET_BATCH_ROWS = 512
_JSON_TYPE = pa.json_(pa.large_string())

_MODEL_INPUT_TYPE = pa.struct(
    [
        pa.field("kind", pa.string(), nullable=False),
        pa.field("chat_messages", pa.list_(pa.struct([
            pa.field("role", pa.string(), nullable=False),
            pa.field("content", pa.large_string(), nullable=False),
            pa.field("extra", pa.large_string(), nullable=False),
        ]))),
        pa.field("tools", pa.large_string()),
        pa.field("tool_choice", pa.large_string()),
        pa.field("completion_prompt", pa.large_string()),
        pa.field("embedding_texts", pa.list_(pa.string())),
        pa.field("rerank_query", pa.large_string()),
        pa.field("rerank_documents", pa.list_(pa.string())),
        pa.field("audio_media", pa.large_string()),
    ]
)


CANONICAL_SCHEMA = pa.schema(
    (
        pa.field("source_request_id", pa.string(), nullable=False),
        pa.field("source_order", pa.int64(), nullable=False),
        pa.field("input_kind", pa.string(), nullable=False),
        pa.field("user_key", pa.string()),
        pa.field("conversation_key", pa.string()),
        pa.field("turn_ordinal", pa.int64()),
        pa.field("source_created_at", pa.timestamp("us", tz="UTC")),
        pa.field("source_completed_at", pa.timestamp("us", tz="UTC")),
        pa.field("historical_prompt_tokens", pa.int64()),
        pa.field("historical_completion_tokens", pa.int64()),
        pa.field("prepared_input_token_count", pa.int64()),
        pa.field("requested_output_limit", pa.int64()),
        pa.field("generated_session", pa.bool_(), nullable=False),
        pa.field("model_input", _MODEL_INPUT_TYPE, nullable=False),
        pa.field("historical_response", _JSON_TYPE, nullable=False),
        pa.field("tool_calls", _JSON_TYPE, nullable=False),
        pa.field("metadata", _JSON_TYPE, nullable=False),
    )
)

CANDIDATE_SCHEMA = pa.schema(
    (
        pa.field("candidate_id", pa.string(), nullable=False),
        pa.field("unit_kind", pa.string(), nullable=False),
        pa.field("input_kind", pa.string(), nullable=False),
        pa.field("source_order", pa.int64(), nullable=False),
        pa.field("user_key", pa.string()),
        pa.field("historical_start", pa.timestamp("us", tz="UTC")),
        pa.field("turn_count", pa.int64(), nullable=False),
        pa.field("construction_identity", pa.string(), nullable=False),
    )
)

MEMBERSHIP_SCHEMA = pa.schema(
    (
        pa.field("candidate_id", pa.string(), nullable=False),
        pa.field("ordinal", pa.int64(), nullable=False),
        pa.field("source_request_id", pa.string(), nullable=False),
    )
)

REJECTION_SCHEMA = pa.schema(
    (
        pa.field("ordinal", pa.int64(), nullable=False),
        pa.field("source_ref", pa.string(), nullable=False),
        pa.field("profile_identity", pa.string(), nullable=False),
        pa.field("code", pa.string(), nullable=False),
        pa.field("message", pa.string(), nullable=False),
    )
)


class _ParquetMembership(Sequence[str]):
    def __init__(self, path: Path, candidate_id: str, count: int) -> None:
        self._path = path
        self._candidate_id = candidate_id
        self._count = count

    def __len__(self) -> int:
        return self._count

    def __iter__(self) -> Iterator[str]:
        with _duckdb() as connection:
            rows = connection.execute(
                "SELECT source_request_id FROM read_parquet(?) "
                "WHERE candidate_id = ? ORDER BY ordinal",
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
                "WHERE candidate_id = ? AND ordinal = ?",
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
        return f"ParquetMembership(candidate_id={self._candidate_id!r}, count={self._count})"


class PreparedDatasetStore:
    """Immutable Parquet persistence for the complete Selection-independent scope."""

    SCHEMA_VERSION = "canonical-workload-v3"
    RECORD_FORMAT = "parquet"
    METADATA_NAME = "metadata.json"
    CANONICAL_NAME = "canonical_records.parquet"
    CANDIDATES_NAME = "workload_candidates.parquet"
    MEMBERSHIP_NAME = "candidate_records.parquet"
    REJECTIONS_NAME = "normalization_rejections.parquet"
    ARTIFACT_NAMES = (
        CANONICAL_NAME,
        CANDIDATES_NAME,
        MEMBERSHIP_NAME,
        REJECTIONS_NAME,
        METADATA_NAME,
    )

    @classmethod
    def publish(cls, location, *, records, journal, construction):
        from perf_benchmark.datasets.preparation import PreparedDatasetRef

        target = Path(location).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.", dir=target.parent))
        try:
            _write_rows(
                staging / cls.CANONICAL_NAME,
                CANONICAL_SCHEMA,
                (_canonical_row(record) for record in records),
            )
            candidate_count = cls._write_candidates(staging, construction)
            journal.record_count("candidates", candidate_count)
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
            metadata = {
                "schema_version": cls.SCHEMA_VERSION,
                "record_format": cls.RECORD_FORMAT,
                "construction": _construction_metadata(construction),
                "counts": dict(sorted(journal.counts.items())),
                "diagnostics": dict(sorted(journal.diagnostics.items())),
                "profile_detections": [
                    {
                        "profile_identity": item.profile_identity,
                        "conclusion": item.conclusion,
                        "evidence": list(item.evidence),
                    }
                    for item in journal.profile_detections
                ],
            }
            metadata["artifact_identity"] = cls._artifact_identity(staging, metadata)
            _write_json(staging / cls.METADATA_NAME, metadata)
            _publish_directory(staging, target)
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
    def _write_candidates(cls, staging: Path, construction) -> int:
        candidate_path = staging / cls.CANDIDATES_NAME
        membership_path = staging / cls.MEMBERSHIP_NAME
        candidate_writer = pq.ParquetWriter(candidate_path, CANDIDATE_SCHEMA)
        membership_writer = pq.ParquetWriter(membership_path, MEMBERSHIP_SCHEMA)
        candidate_rows: list[Mapping[str, Any]] = []
        membership_rows: list[Mapping[str, Any]] = []
        count = 0
        try:
            records = _iter_canonical_path(staging / cls.CANONICAL_NAME)
            for candidate in construction.iter_construct(records):
                candidate_rows.append(
                    {
                        "candidate_id": candidate.candidate_id,
                        "unit_kind": candidate.unit_kind.value,
                        "input_kind": candidate.input_kind.value,
                        "source_order": candidate.source_order,
                        "user_key": candidate.user_key,
                        "historical_start": candidate.historical_start,
                        "turn_count": candidate.turn_count,
                        "construction_identity": candidate.construction_identity,
                    }
                )
                for ordinal, record_id in enumerate(candidate.record_ids):
                    membership_rows.append(
                        {
                            "candidate_id": candidate.candidate_id,
                            "ordinal": ordinal,
                            "source_request_id": record_id,
                        }
                    )
                    if len(membership_rows) >= _PARQUET_BATCH_ROWS:
                        _flush(membership_writer, MEMBERSHIP_SCHEMA, membership_rows)
                count += 1
                if len(candidate_rows) >= _PARQUET_BATCH_ROWS:
                    _flush(candidate_writer, CANDIDATE_SCHEMA, candidate_rows)
            _flush(candidate_writer, CANDIDATE_SCHEMA, candidate_rows)
            _flush(membership_writer, MEMBERSHIP_SCHEMA, membership_rows)
        finally:
            candidate_writer.close()
            membership_writer.close()
        return count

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
    def open_construction(cls, prepared):
        from perf_benchmark.datasets.preparation.construction import (
            ConversationKeyPartition,
            UserIdleGapPartition,
            WorkloadConstruction,
            WorkloadUnitKind,
        )

        value = cls._validate(prepared)["construction"]
        kind = value["partition_kind"]
        if kind == "none":
            partition = None
        elif kind == "conversation-key":
            partition = ConversationKeyPartition()
        elif kind == "user-idle-gap":
            partition = UserIdleGapPartition(
                timedelta(microseconds=int(value["idle_gap_us"]))
            )
        else:
            raise ValueError("prepared dataset has an invalid Workload Construction contract")
        return WorkloadConstruction(
            WorkloadUnitKind(value["unit_kind"]),
            partition,
            str(value["contract_version"]),
        )

    @classmethod
    def open_candidates(cls, prepared):
        cls._validate(prepared)
        path = prepared.location / cls.CANDIDATES_NAME
        membership = prepared.location / cls.MEMBERSHIP_NAME
        yield from _iter_candidates(path, membership)

    @classmethod
    def open_candidate(cls, prepared, candidate_id: str):
        cls._validate(prepared)
        path = prepared.location / cls.CANDIDATES_NAME
        membership = prepared.location / cls.MEMBERSHIP_NAME
        with _duckdb() as connection:
            batches = connection.execute(
                "SELECT * FROM read_parquet(?) WHERE candidate_id = ?",
                (str(path), candidate_id),
            ).to_arrow_reader(1)
            for batch in batches:
                return _candidate_from_batch(batch, 0, membership)
        raise KeyError(candidate_id)

    @classmethod
    def open_candidate_records(cls, prepared, candidate_id: str):
        cls._validate(prepared)
        candidate = cls.open_candidate(prepared, candidate_id)
        record_path = prepared.location / cls.CANONICAL_NAME
        member_path = prepared.location / cls.MEMBERSHIP_NAME
        with _duckdb() as connection:
            reader = connection.execute(
                "SELECT records.* FROM read_parquet(?) AS members "
                "JOIN read_parquet(?) AS records USING (source_request_id) "
                "WHERE members.candidate_id = ? ORDER BY members.ordinal",
                (str(member_path), str(record_path), candidate.candidate_id),
            ).to_arrow_reader(_PARQUET_BATCH_ROWS)
            for batch in reader:
                for index in range(batch.num_rows):
                    yield _canonical_from_batch(batch, index)

    @classmethod
    def open_journal(cls, prepared):
        from perf_benchmark.datasets.preparation import (
            PreparationJournal,
            ProfileDetectionFact,
        )

        value = cls._validate(prepared)
        sample_values = []
        for ordinal, item in enumerate(cls.iter_rejections(prepared)):
            if ordinal >= PreparationJournal.REJECTION_SAMPLE_LIMIT:
                break
            sample_values.append(item)
        sample = tuple(sample_values)
        detections = tuple(
            ProfileDetectionFact(
                item["profile_identity"], item["conclusion"], tuple(item["evidence"])
            )
            for item in value.get("profile_detections", ())
        )
        return PreparationJournal(
            counts=dict(value.get("counts", {})),
            diagnostics=dict(value.get("diagnostics", {})),
            rejections=sample,
            profile_detections=detections,
        )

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


def _canonical_row(record) -> Mapping[str, Any]:
    from perf_benchmark.datasets.preparation import record_to_obj

    value = record_to_obj(record)
    usage = record.historical_usage
    return {
        "source_request_id": record.source_request_id,
        "source_order": record.source_order,
        "input_kind": record.input_kind.value,
        "user_key": record.user_key,
        "conversation_key": record.conversation_key,
        "turn_ordinal": record.turn_ordinal,
        "source_created_at": record.source_created_at,
        "source_completed_at": record.source_completed_at,
        "historical_prompt_tokens": usage.prompt_tokens,
        "historical_completion_tokens": usage.completion_tokens,
        "prepared_input_token_count": record.prepared_input_token_count,
        "requested_output_limit": record.requested_output_limit,
        "generated_session": record.generated_session,
        "model_input": _model_input_value(record.model_input),
        "historical_response": _json_text(value["historical_response"]),
        "tool_calls": _json_text(value["tool_calls"]),
        "metadata": _json_text(value["metadata"]),
    }


def _model_input_value(model_input) -> Mapping[str, Any]:
    from perf_benchmark.datasets.preparation import _input_to_obj

    value = _input_to_obj(model_input)
    kind = value["kind"]
    result = {
        "kind": kind,
        "chat_messages": None,
        "tools": None,
        "tool_choice": None,
        "completion_prompt": None,
        "embedding_texts": None,
        "rerank_query": None,
        "rerank_documents": None,
        "audio_media": None,
    }
    if kind == "chat":
        result["chat_messages"] = [
            {
                "role": item["role"],
                "content": _json_text(item["content"]),
                "extra": _json_text(item["extra"]),
            }
            for item in value["messages"]
        ]
        result["tools"] = _json_text(value["tools"])
        result["tool_choice"] = _json_text(value["tool_choice"])
    elif kind == "completion":
        result["completion_prompt"] = value["prompt"]
    elif kind == "embedding":
        result["embedding_texts"] = list(value["texts"])
    elif kind == "rerank":
        result["rerank_query"] = value["query"]
        result["rerank_documents"] = list(value["documents"])
    elif kind == "audio":
        result["audio_media"] = _json_text(value["media"])
    return result


def _model_input_obj(value: Mapping[str, Any]) -> Mapping[str, Any]:
    kind = value["kind"]
    if kind == "chat":
        return {
            "kind": kind,
            "messages": [
                {
                    "role": item["role"],
                    "content": json.loads(item["content"]),
                    "extra": json.loads(item["extra"]),
                }
                for item in value["chat_messages"]
            ],
            "tools": json.loads(value["tools"]),
            "tool_choice": json.loads(value["tool_choice"]),
        }
    if kind == "completion":
        return {"kind": kind, "prompt": value["completion_prompt"]}
    if kind == "embedding":
        return {"kind": kind, "texts": value["embedding_texts"]}
    if kind == "rerank":
        return {
            "kind": kind,
            "query": value["rerank_query"],
            "documents": value["rerank_documents"],
        }
    if kind == "audio":
        return {"kind": kind, "media": json.loads(value["audio_media"])}
    raise ValueError(f"unsupported canonical input kind: {kind!r}")


def _canonical_from_batch(batch: pa.RecordBatch, index: int):
    from perf_benchmark.datasets.preparation import record_from_obj

    def value(name: str):
        return batch.column(name)[index].as_py()

    return record_from_obj(
        {
            "source_request_id": value("source_request_id"),
            "source_order": value("source_order"),
            "input_kind": value("input_kind"),
            "user_key": value("user_key"),
            "conversation_key": value("conversation_key"),
            "turn_ordinal": value("turn_ordinal"),
            "source_created_at": _datetime_obj(value("source_created_at")),
            "source_completed_at": _datetime_obj(value("source_completed_at")),
            "historical_usage": {
                "prompt_tokens": value("historical_prompt_tokens"),
                "completion_tokens": value("historical_completion_tokens"),
            },
            "prepared_input_token_count": value("prepared_input_token_count"),
            "requested_output_limit": value("requested_output_limit"),
            "generated_session": value("generated_session"),
            "model_input": _model_input_obj(value("model_input")),
            "historical_response": json.loads(value("historical_response")),
            "tool_calls": json.loads(value("tool_calls")),
            "metadata": json.loads(value("metadata")),
        }
    )


def _iter_canonical_path(path: Path):
    with _duckdb() as connection:
        reader = connection.execute(
            "SELECT * FROM read_parquet(?) ORDER BY source_order, source_request_id",
            (str(path),),
        ).to_arrow_reader(_PARQUET_BATCH_ROWS)
        for batch in reader:
            for index in range(batch.num_rows):
                yield _canonical_from_batch(batch, index)


def _iter_candidates(path: Path, membership: Path):
    with _duckdb() as connection:
        reader = connection.execute(
            "SELECT * FROM read_parquet(?) ORDER BY source_order, candidate_id",
            (str(path),),
        ).to_arrow_reader(_PARQUET_BATCH_ROWS)
        for batch in reader:
            for index in range(batch.num_rows):
                yield _candidate_from_batch(batch, index, membership)


def _candidate_from_batch(batch: pa.RecordBatch, index: int, membership: Path):
    from perf_benchmark.datasets.preparation import CanonicalInputKind
    from perf_benchmark.datasets.preparation.construction import (
        WorkloadCandidate,
        WorkloadUnitKind,
    )

    def value(name: str):
        return batch.column(name)[index].as_py()

    count = int(value("turn_count"))
    candidate_id = str(value("candidate_id"))
    return WorkloadCandidate(
        candidate_id,
        WorkloadUnitKind(value("unit_kind")),
        CanonicalInputKind(value("input_kind")),
        _ParquetMembership(membership, candidate_id, count),
        int(value("source_order")),
        value("user_key"),
        value("historical_start"),
        count,
        str(value("construction_identity")),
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
    storage_fields = [
        field.with_type(field.type.storage_type)
        if isinstance(field.type, pa.BaseExtensionType)
        else field
        for field in schema
    ]
    storage = pa.RecordBatch.from_pylist(rows, schema=pa.schema(storage_fields))
    arrays = [
        pa.ExtensionArray.from_storage(field.type, array)
        if isinstance(field.type, pa.BaseExtensionType)
        else array
        for field, array in zip(schema, storage.columns, strict=True)
    ]
    writer.write_batch(pa.RecordBatch.from_arrays(arrays, schema=schema))
    rows.clear()


def _construction_metadata(construction) -> dict[str, Any]:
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
    return {
        "contract_version": construction.contract_version,
        "unit_kind": construction.unit_kind.value,
        "partition_kind": partition_kind,
        "idle_gap_us": idle_gap_us,
        "identity": construction.identity,
    }


def _datetime_obj(value: datetime | None) -> Any:
    return None if value is None else {"_canonical_type": "datetime", "value": value.isoformat()}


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
def _duckdb():
    connection = duckdb.connect()
    connection.execute("SET memory_limit='128MB'")
    connection.execute("SET threads=2")
    connection.execute("SET preserve_insertion_order=false")
    try:
        yield connection
    finally:
        connection.close()


__all__ = ["PreparedDatasetStore"]
