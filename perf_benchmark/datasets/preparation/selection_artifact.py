from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq


ITEM_SCHEMA = pa.schema(
    (
        pa.field("selection_id", pa.string(), nullable=False),
        pa.field("rank", pa.int64(), nullable=False),
        pa.field("unit_id", pa.string(), nullable=False),
        pa.field("sample_key", pa.int64()),
    )
)


class SelectionArtifact:
    SCHEMA_VERSION = "selection-parquet-v1"
    ITEMS_NAME = "items.parquet"
    METADATA_NAME = "metadata.json"
    BATCH_ROWS = 512

    @classmethod
    def publish(cls, connection: Any, selection_id: str, target: Path, metadata: Mapping[str, object]) -> Path:
        target = target.resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.", dir=target.parent))
        try:
            writer = pq.ParquetWriter(staging / cls.ITEMS_NAME, ITEM_SCHEMA)
            try:
                cursor = connection.execute(
                    "SELECT selection_id, rank, unit_id, sample_key FROM selection_items "
                    "WHERE selection_id = ? ORDER BY rank",
                    (selection_id,),
                )
                while rows := cursor.fetchmany(cls.BATCH_ROWS):
                    writer.write_batch(
                        pa.RecordBatch.from_pylist(
                            [
                                {
                                    "selection_id": row[0],
                                    "rank": row[1],
                                    "unit_id": row[2],
                                    "sample_key": row[3],
                                }
                                for row in rows
                            ],
                            schema=ITEM_SCHEMA,
                        )
                    )
            finally:
                writer.close()
            value = dict(metadata)
            value["schema_version"] = cls.SCHEMA_VERSION
            value["record_format"] = "parquet"
            value["artifact_identity"] = cls._identity(staging, value)
            (staging / cls.METADATA_NAME).write_text(
                json.dumps(value, sort_keys=True, separators=(",", ":")), encoding="utf-8"
            )
            cls._replace(staging, target)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        return target

    @classmethod
    def iter_items(cls, target: str | Path, selection_id: str) -> Iterator[tuple[int, str]]:
        path, metadata = cls.reference(target)
        if metadata.get("selection_id") != selection_id:
            raise ValueError("Selection artifact identity does not match selection")
        import duckdb

        with duckdb.connect() as connection:
            reader = connection.execute(
                "SELECT rank, unit_id FROM read_parquet(?) "
                "WHERE selection_id = ? ORDER BY rank",
                (str(path / cls.ITEMS_NAME), selection_id),
            ).to_arrow_reader(cls.BATCH_ROWS)
            for batch in reader:
                ranks = batch.column("rank")
                unit_ids = batch.column("unit_id")
                for index in range(batch.num_rows):
                    yield int(ranks[index].as_py()), str(unit_ids[index].as_py())

    @classmethod
    def reference(cls, target: str | Path) -> tuple[Path, Mapping[str, object]]:
        path = Path(target).resolve()
        try:
            metadata = json.loads((path / cls.METADATA_NAME).read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise ValueError("Selection artifact metadata is unreadable") from error
        if not isinstance(metadata, dict) or metadata.get("schema_version") != cls.SCHEMA_VERSION:
            raise ValueError("unsupported Selection artifact schema")
        identity = metadata.get("artifact_identity")
        if not isinstance(identity, str) or identity != cls._identity(path, metadata):
            raise ValueError("Selection artifact identity mismatch")
        return path, metadata

    @classmethod
    def identity(cls, target: str | Path) -> str:
        return str(cls.reference(target)[1]["artifact_identity"])

    @classmethod
    def rank_hash(cls, target: str | Path, selection_id: str, start: int, count: int) -> str:
        digest = hashlib.sha256()
        observed = 0
        stop = start + count
        for rank, unit_id in cls.iter_items(target, selection_id):
            if rank < start:
                continue
            if rank >= stop:
                break
            digest.update(unit_id.encode())
            digest.update(b"\0")
            observed += 1
        if observed != count:
            raise ValueError(
                f"allocation rank range [{start}, {stop}) expected {count} unit(s), found {observed}"
            )
        return digest.hexdigest()

    @classmethod
    def cycle_rank_hash(
        cls, target: str | Path, selection_id: str, start: int, count: int
    ) -> str:
        items = tuple(cls.iter_items(target, selection_id))
        if not items:
            raise ValueError("cannot cycle an empty Selection")
        unit_ids = tuple(unit_id for _, unit_id in items)
        digest = hashlib.sha256()
        for virtual_rank in range(start, start + count):
            digest.update(unit_ids[virtual_rank % len(unit_ids)].encode())
            digest.update(b"\0")
        return digest.hexdigest()

    @classmethod
    def _identity(cls, target: Path, metadata: Mapping[str, object]) -> str:
        digest = hashlib.sha256(b"selection-parquet-v1\0")
        digest.update(json.dumps({k: v for k, v in metadata.items() if k != "artifact_identity"}, sort_keys=True, separators=(",", ":")).encode())
        with (target / cls.ITEMS_NAME).open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _replace(staging: Path, target: Path) -> None:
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


__all__ = ["SelectionArtifact"]
