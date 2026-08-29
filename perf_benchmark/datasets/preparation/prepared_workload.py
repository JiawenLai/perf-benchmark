from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.ipc as ipc
import pyarrow.parquet as pq

from perf_benchmark.core.models import ContextMode, ExecutionSequence, WorkloadView
from perf_benchmark.corpus import record_to_obj
from perf_benchmark.datasets.preparation.serde import request_to_json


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
        pa.field("turn_offset", pa.int64(), nullable=False),
        pa.field("turn_count", pa.int64(), nullable=False),
        pa.field("serialized_bytes", pa.int64(), nullable=False),
        pa.field("metadata_json", pa.large_string(), nullable=False),
    )
)

TURN_SCHEMA = pa.schema(
    (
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
    SCHEMA_VERSION = "prepared-workload-v4"
    UNITS_NAME = "units.parquet"
    TURNS_NAME = "turns.arrow"
    METADATA_NAME = "metadata.json"
    BATCH_ROWS = 256
    UNIT_SCHEMA = UNIT_SCHEMA
    TURN_SCHEMA = TURN_SCHEMA

    @classmethod
    def read_metadata(cls, target: str | Path) -> Mapping[str, Any]:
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
        try:
            ContextMode(metadata["context_mode"])
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("Prepared Workload has invalid Context mode") from error
        if metadata.get("turn_shape") != ContextMode(metadata["context_mode"]).turn_shape:
            raise ValueError("Prepared Workload Turn shape does not match Context mode")
        return metadata

    @classmethod
    def validate(cls, target: str | Path) -> Mapping[str, Any]:
        path = Path(target).resolve()
        metadata = cls.read_metadata(path)
        if metadata.get("artifact_identity") != cls._identity(path, metadata):
            raise ValueError("Prepared Workload artifact identity mismatch")
        try:
            units = pq.ParquetFile(path / cls.UNITS_NAME)
            try:
                if units.schema_arrow != UNIT_SCHEMA:
                    raise ValueError("Prepared Workload Unit schema mismatch")
                if units.metadata.num_rows != metadata.get("unit_count"):
                    raise ValueError("Prepared Workload Unit count mismatch")
                if units.metadata.num_row_groups != metadata.get("unit_count"):
                    raise ValueError("Prepared Workload Unit offsets are incomplete")
            finally:
                units.close()
            with pa.memory_map(str(path / cls.TURNS_NAME), "r") as source:
                turns = ipc.open_file(source)
                if turns.schema != TURN_SCHEMA:
                    raise ValueError("Prepared Workload Turn schema mismatch")
                turn_rows = 0
                for index in range(turns.num_record_batches):
                    batch_rows = turns.get_batch(index).num_rows
                    if not 0 < batch_rows <= cls.BATCH_ROWS:
                        raise ValueError("Prepared Workload Turn batch size is invalid")
                    turn_rows += batch_rows
                if turn_rows != metadata.get("turn_count"):
                    raise ValueError("Prepared Workload Turn count mismatch")
                if not 0 < int(metadata.get("turn_batch_rows", 0)) <= cls.BATCH_ROWS:
                    raise ValueError("Prepared Workload Turn batch size is invalid")
        except (OSError, pa.ArrowException) as error:
            raise ValueError("Prepared Workload columnar data is unreadable") from error
        return metadata

    @classmethod
    def reference(cls, target: str | Path) -> tuple[Path, str]:
        path = Path(target).resolve()
        metadata = cls.validate(path)
        return path, str(metadata["artifact_identity"])

    @classmethod
    def _identity(cls, target: Path, metadata: Mapping[str, Any]) -> str:
        digest = hashlib.sha256(b"prepared-workload-arrow-v1\0")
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

    @classmethod
    def publish(cls, staging: Path, target: Path) -> None:
        target = target.resolve()
        if target.exists():
            staged = cls.read_metadata(staging)
            published = cls.validate(target)
            if staged.get("artifact_identity") != published.get("artifact_identity"):
                raise FileExistsError(
                    f"Prepared Workload target already has another identity: {target}"
                )
            shutil.rmtree(staging, ignore_errors=True)
            return
        try:
            os.replace(staging, target)
        except OSError:
            if not target.exists():
                raise
            staged = cls.read_metadata(staging)
            published = cls.validate(target)
            if staged.get("artifact_identity") != published.get("artifact_identity"):
                raise
            shutil.rmtree(staging, ignore_errors=True)


class PreparedWorkloadStaging:
    """Write the final columnar workload in bounded batches before publication."""

    def __init__(self, path: Path) -> None:
        self.path = path.resolve()
        if self.path.exists():
            shutil.rmtree(self.path)
        self.path.mkdir(parents=True)
        self._unit_writer = pq.ParquetWriter(
            self.path / PreparedWorkloadArtifact.UNITS_NAME, UNIT_SCHEMA
        )
        self._turn_sink = pa.OSFile(str(self.path / PreparedWorkloadArtifact.TURNS_NAME), "wb")
        self._turn_writer = ipc.new_file(self._turn_sink, TURN_SCHEMA)
        self._turn_rows: list[dict[str, object]] = []
        self._unit_count = 0
        self._turn_count = 0
        self._closed = False
        self._published = False

    def add_unit(self, rank: int, unit, records: Mapping[str, object]) -> None:
        if not isinstance(unit, ExecutionSequence):
            raise TypeError(f"unsupported Prepared Workload unit: {type(unit)!r}")
        if rank != self._unit_count:
            raise ValueError("Prepared Workload ranks must be dense and ordered")
        turn_offset = self._turn_count
        if unit.workload_view is WorkloadView.REQUEST:
            record = records[unit.request.source_request_id]
            request_json = request_to_json(unit.request)
            serialized_bytes = len(request_json.encode()) + _request_media_bytes(unit.request)
            unit_row = {
                "rank": rank,
                "unit_id": unit.unit_id,
                "kind": "request",
                "group_key": None,
                "user_key": record.user_key,
                "historical_start_ns": _datetime_ns(record.source_created_at),
                "input_tokens": unit.request.expected_input_tokens,
                "output_tokens": record.historical_usage.completion_tokens,
                "turn_offset": turn_offset,
                "turn_count": 1,
                "serialized_bytes": serialized_bytes,
                "metadata_json": json.dumps(
                    record_to_obj(record)["metadata"], separators=(",", ":")
                ),
            }
        else:
            metadata_json = json.dumps(dict(unit.metadata), separators=(",", ":"))
            unit_row = {
                "rank": rank,
                "unit_id": unit.unit_id,
                "kind": "session",
                "group_key": unit.session_key,
                "user_key": unit.user_key,
                "historical_start_ns": _datetime_ns(unit.historical_started_at),
                "input_tokens": None,
                "output_tokens": None,
                "turn_offset": turn_offset,
                "turn_count": unit.turn_count,
                "serialized_bytes": max(1, len(metadata_json.encode())),
                "metadata_json": metadata_json,
            }
        self._unit_writer.write_batch(pa.RecordBatch.from_pylist((unit_row,), schema=UNIT_SCHEMA))
        self._unit_count += 1
        for turn in unit.turns:
            record = records[turn.request.source_request_id]
            self._turn_rows.append(
                {
                    "ordinal": turn.ordinal,
                    "turn_id": turn.turn_id,
                    "source_request_id": record.source_request_id,
                    "created_ns": _datetime_ns(record.source_created_at),
                    "completed_ns": _datetime_ns(record.source_completed_at),
                    "input_tokens": turn.request.expected_input_tokens,
                    "output_tokens": record.historical_usage.completion_tokens,
                    "request_json": request_to_json(turn.request),
                    "metadata_json": json.dumps(
                        record_to_obj(record)["metadata"], separators=(",", ":")
                    ),
                }
            )
            self._turn_count += 1
            if len(self._turn_rows) >= PreparedWorkloadArtifact.BATCH_ROWS:
                self._flush_turns()

    @property
    def unit_count(self) -> int:
        return self._unit_count

    def publish(
        self,
        target: Path,
        *,
        snapshot_id: str,
        selection_id: str,
        construction_identity: str,
        workload_view: str,
        context_mode: ContextMode,
        sequence_ids_hash: str,
        selection_metadata: Mapping[str, object],
        media_facts: Mapping[str, object],
        protocol: str,
        media_building: Path,
    ) -> Path:
        self._finish_writers()
        if media_building.exists():
            if any(media_building.rglob("*")):
                os.replace(media_building, self.path / "media")
            else:
                shutil.rmtree(media_building)
        metadata: dict[str, Any] = {
            "schema_version": PreparedWorkloadArtifact.SCHEMA_VERSION,
            "record_format": "parquet+arrow-ipc",
            "snapshot_id": snapshot_id,
            "selection_id": selection_id,
            "selection": dict(selection_metadata),
            "construction_identity": construction_identity,
            "workload_view": workload_view,
            "context_mode": ContextMode(context_mode).value,
            "turn_shape": ContextMode(context_mode).turn_shape,
            "sequence_ids_hash": sequence_ids_hash,
            "unit_count": self._unit_count,
            "turn_count": self._turn_count,
            "turn_batch_rows": PreparedWorkloadArtifact.BATCH_ROWS,
            "reuse_policy": "run-scoped",
            "protocol": protocol,
            "media": dict(media_facts),
        }
        metadata["artifact_identity"] = PreparedWorkloadArtifact._identity(self.path, metadata)
        (self.path / PreparedWorkloadArtifact.METADATA_NAME).write_text(
            json.dumps(metadata, sort_keys=True, separators=(",", ":")), encoding="utf-8"
        )
        PreparedWorkloadArtifact.validate(self.path)
        PreparedWorkloadArtifact.publish(self.path, target)
        self._published = True
        return target.resolve()

    def _flush_turns(self) -> None:
        if self._turn_rows:
            self._turn_writer.write_batch(
                pa.RecordBatch.from_pylist(self._turn_rows, schema=TURN_SCHEMA)
            )
            self._turn_rows.clear()

    def _finish_writers(self) -> None:
        if self._closed:
            return
        self._flush_turns()
        self._unit_writer.close()
        self._turn_writer.close()
        self._turn_sink.close()
        self._closed = True

    def close(self) -> None:
        self._finish_writers()
        if not self._published:
            shutil.rmtree(self.path, ignore_errors=True)


def _datetime_ns(value) -> int | None:
    return None if value is None else int(value.timestamp() * 1_000_000_000)


def _request_media_bytes(request) -> int:
    model_input = request.input
    if hasattr(model_input, "media"):
        return int(model_input.media.size_bytes or 0)
    return sum(
        int(getattr(part, "size_bytes", None) or 0)
        for message in getattr(model_input, "messages", ())
        for part in (message.content if isinstance(message.content, tuple) else ())
    )


__all__ = [
    "PreparedWorkloadArtifact",
    "PreparedWorkloadStaging",
    "TURN_SCHEMA",
    "UNIT_SCHEMA",
]
