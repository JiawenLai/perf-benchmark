from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from perf_benchmark.core.models import ExecutionSequence, WorkloadView
from perf_benchmark.datasets.preparation import workload_store
from perf_benchmark.datasets.preparation.serde import request_to_json
from perf_benchmark.datasets.preparation import record_to_obj


UNIT_SCHEMA = pa.schema(
    (
        pa.field("rank", pa.int64(), nullable=False),
        pa.field("unit_id", pa.string(), nullable=False),
        pa.field("kind", pa.string(), nullable=False),
        pa.field("group_key", pa.string()),
        pa.field("user_key", pa.string()),
        pa.field("historical_start_ns", pa.int64()),
        pa.field("input_tokens", pa.int64()),
        pa.field("output_tokens", pa.int64()),
        pa.field("turn_count", pa.int64(), nullable=False),
        pa.field("request_json", pa.large_string()),
        pa.field("metadata_json", pa.large_string(), nullable=False),
    )
)

TURN_SCHEMA = pa.schema(
    (
        pa.field("unit_id", pa.string(), nullable=False),
        pa.field("ordinal", pa.int64(), nullable=False),
        pa.field("turn_id", pa.string(), nullable=False),
        pa.field("source_request_id", pa.string(), nullable=False),
        pa.field("created_ns", pa.int64()),
        pa.field("completed_ns", pa.int64()),
        pa.field("input_tokens", pa.int64()),
        pa.field("output_tokens", pa.int64()),
        pa.field("request_json", pa.large_string(), nullable=False),
        pa.field("metadata_json", pa.large_string(), nullable=False),
    )
)


class PreparedWorkloadArtifact:
    SCHEMA_VERSION = "prepared-workload-v2"
    UNITS_NAME = "units.parquet"
    TURNS_NAME = "turns.parquet"
    METADATA_NAME = "metadata.json"
    BATCH_ROWS = 256

    @classmethod
    def publish_from_staging(
        cls,
        target: Path,
        connection: sqlite3.Connection,
        *,
        snapshot_id: str,
        selection_id: str,
        selection_artifact_identity: str,
        construction_identity: str,
        workload_view: str,
        sequence_ids_hash: str,
        media_facts: Mapping[str, object],
        protocol: str,
        media_building: Path,
    ) -> Path:
        target = target.resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.", dir=target.parent))
        try:
            cls._write_query(
                connection,
                "SELECT source_rank, unit_id, kind, group_key, user_key, "
                "historical_start_ns, input_tokens, output_tokens, turn_count, "
                "request_json, metadata_json FROM workload_units "
                "ORDER BY source_rank, unit_id",
                staging / cls.UNITS_NAME,
                UNIT_SCHEMA,
            )
            cls._write_query(
                connection,
                "SELECT unit_id, ordinal, turn_id, source_request_id, created_ns, "
                "completed_ns, input_tokens, output_tokens, request_json, metadata_json "
                "FROM workload_turns ORDER BY unit_id, ordinal",
                staging / cls.TURNS_NAME,
                TURN_SCHEMA,
            )
            if media_building.exists():
                if any(media_building.rglob("*")):
                    os.replace(media_building, staging / "media")
                else:
                    shutil.rmtree(media_building)
            metadata: dict[str, Any] = {
                "schema_version": cls.SCHEMA_VERSION,
                "record_format": "parquet",
                "snapshot_id": snapshot_id,
                "selection_id": selection_id,
                "selection_artifact_identity": selection_artifact_identity,
                "construction_identity": construction_identity,
                "workload_view": workload_view,
                "sequence_ids_hash": sequence_ids_hash,
                "reuse_policy": "run-scoped",
                "protocol": protocol,
                "media": dict(media_facts),
            }
            metadata["artifact_identity"] = cls._identity(staging, metadata)
            (staging / cls.METADATA_NAME).write_text(
                json.dumps(metadata, sort_keys=True, separators=(",", ":")),
                encoding="utf-8",
            )
            cls._publish(staging, target)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        return target

    @classmethod
    def validate(cls, target: str | Path) -> Mapping[str, Any]:
        path = Path(target).resolve()
        required = (cls.UNITS_NAME, cls.TURNS_NAME, cls.METADATA_NAME)
        missing = [name for name in required if not (path / name).is_file()]
        if missing:
            raise ValueError("Prepared Workload is incomplete: " + ", ".join(missing))
        try:
            metadata = json.loads((path / cls.METADATA_NAME).read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise ValueError("Prepared Workload metadata is unreadable") from error
        if metadata.get("schema_version") != cls.SCHEMA_VERSION:
            raise ValueError("unsupported Prepared Workload schema")
        if metadata.get("artifact_identity") != cls._identity(path, metadata):
            raise ValueError("Prepared Workload artifact identity mismatch")
        return metadata

    @classmethod
    def reference(cls, target: str | Path) -> tuple[Path, str]:
        """Return a verified Prepared Workload locator and its immutable identity."""

        path = Path(target).resolve()
        metadata = cls.validate(path)
        return path, str(metadata["artifact_identity"])

    @classmethod
    def _write_query(
        cls,
        connection: sqlite3.Connection,
        query: str,
        path: Path,
        schema: pa.Schema,
    ) -> None:
        writer = pq.ParquetWriter(path, schema)
        cursor = connection.execute(query)
        names = tuple(field.name for field in schema)
        try:
            while rows := cursor.fetchmany(cls.BATCH_ROWS):
                values = [dict(zip(names, tuple(row))) for row in rows]
                writer.write_batch(pa.RecordBatch.from_pylist(values, schema=schema))
        finally:
            writer.close()

    @classmethod
    def _identity(cls, target: Path, metadata: Mapping[str, Any]) -> str:
        digest = hashlib.sha256(b"prepared-workload-parquet-v1\0")
        digest.update(
            json.dumps(
                {key: value for key, value in metadata.items() if key != "artifact_identity"},
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        )
        for name in (cls.UNITS_NAME, cls.TURNS_NAME):
            with (target / name).open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    digest.update(chunk)
        media = target / "media"
        if media.exists():
            for item in sorted(path for path in media.rglob("*") if path.is_file()):
                digest.update(str(item.relative_to(media)).encode())
                with item.open("rb") as stream:
                    while chunk := stream.read(1024 * 1024):
                        digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _publish(staging: Path, target: Path) -> None:
        retired = target.parent / f".{target.name}.retired-{os.getpid()}"
        if retired.exists():
            shutil.rmtree(retired)
        if target.exists():
            os.replace(target, retired)
        try:
            os.replace(staging, target)
        except BaseException:
            if retired.exists():
                os.replace(retired, target)
            raise
        if retired.exists():
            shutil.rmtree(retired)


class PreparedWorkloadStaging:
    """Own the private row staging schema behind Prepared Workload publication."""

    def __init__(self, path: Path, *, memory_budget_mb: int = 512) -> None:
        self.path = path.resolve()
        self.path.unlink(missing_ok=True)
        self.connection = workload_store.connect(self.path)
        workload_store.initialize_prepared(
            self.connection, memory_budget_mb=memory_budget_mb
        )

    def add_unit(self, source_rank: int, unit, records: Mapping[str, object]) -> None:
        if not isinstance(unit, ExecutionSequence):
            raise TypeError(f"unsupported Prepared Workload unit: {type(unit)!r}")
        if unit.workload_view is WorkloadView.REQUEST:
            record = records[unit.request.source_request_id]
            self.connection.execute(
                "INSERT INTO workload_units VALUES "
                "(?, ?, 'request', NULL, ?, ?, ?, ?, 1, ?, ?)",
                (
                    source_rank,
                    unit.unit_id,
                    record.user_key,
                    _datetime_ns(record.source_created_at),
                    unit.request.expected_input_tokens,
                    record.historical_usage.completion_tokens,
                    request_to_json(unit.request),
                    json.dumps(record_to_obj(record)["metadata"], separators=(",", ":")),
                ),
            )
            return
        self.connection.execute(
            "INSERT INTO workload_units VALUES "
            "(?, ?, 'conversation', ?, ?, ?, NULL, NULL, ?, NULL, '{}')",
            (
                source_rank,
                unit.unit_id,
                unit.session_key,
                unit.user_key,
                _datetime_ns(unit.historical_started_at),
                unit.turn_count,
            ),
        )
        for turn in unit.turns:
            record = records[turn.request.source_request_id]
            self.connection.execute(
                "INSERT INTO workload_turns VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    unit.unit_id,
                    turn.ordinal,
                    turn.turn_id,
                    record.source_request_id,
                    _datetime_ns(record.source_created_at),
                    _datetime_ns(record.source_completed_at),
                    turn.request.expected_input_tokens,
                    record.historical_usage.completion_tokens,
                    request_to_json(turn.request),
                    json.dumps(record_to_obj(record)["metadata"], separators=(",", ":")),
                ),
            )

    def publish(
        self,
        target: Path,
        *,
        snapshot_id: str,
        selection_id: str,
        selection_artifact_identity: str,
        construction_identity: str,
        workload_view: str,
        sequence_ids_hash: str,
        media_facts: Mapping[str, object],
        protocol: str,
        media_building: Path,
    ) -> Path:
        self.connection.commit()
        return PreparedWorkloadArtifact.publish_from_staging(
            target,
            self.connection,
            snapshot_id=snapshot_id,
            selection_id=selection_id,
            selection_artifact_identity=selection_artifact_identity,
            construction_identity=construction_identity,
            workload_view=workload_view,
            sequence_ids_hash=sequence_ids_hash,
            media_facts=media_facts,
            protocol=protocol,
            media_building=media_building,
        )

    def close(self) -> None:
        self.connection.close()
        self.path.unlink(missing_ok=True)


def _datetime_ns(value) -> int | None:
    return None if value is None else int(value.timestamp() * 1_000_000_000)


__all__ = [
    "PreparedWorkloadArtifact",
    "PreparedWorkloadStaging",
    "TURN_SCHEMA",
    "UNIT_SCHEMA",
]
