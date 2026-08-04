from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sqlite3
import time
import uuid
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Iterable

from perf_benchmark.core.errors import DatasetStorageLimitError as CanonicalStorageLimitError
from perf_benchmark.core.models import (
    CachePolicy,
    DatasetDiagnostics,
    DatasetIssue,
    DatasetManifest,
    NormalizedRequest,
    PreparedDataset,
    RequestTemplate,
)
from perf_benchmark.datasets.pipeline.diagnostics import process_rss_high_water_bytes
from perf_benchmark.datasets.pipeline.serde import (
    datetime_to_ns,
    mapping_to_json,
    request_to_json,
)
from perf_benchmark.datasets.pipeline.store import (
    connect,
    create_staging_indexes,
    initialize_prepared,
    initialize_staging,
)
from perf_benchmark.datasets.io.path_index import iter_disk_sorted_files


logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class DatasetPrepareConfig:
    work_dir: Path
    memory_budget_mb: int = 512
    ingest_batch_rows: int = 500
    ingest_batch_bytes: int = 32 * 1024 * 1024
    cache_policy: CachePolicy = CachePolicy.REUSE
    cache_ttl_hours: int = 168
    max_work_db_bytes: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "cache_policy", CachePolicy(self.cache_policy))
        if self.memory_budget_mb <= 0:
            raise ValueError("memory_budget_mb must be positive")
        if self.ingest_batch_rows <= 0 or self.ingest_batch_bytes <= 0:
            raise ValueError("ingest batch limits must be positive")
        if self.cache_ttl_hours <= 0:
            raise ValueError("cache_ttl_hours must be positive")
        if self.max_work_db_bytes is not None and self.max_work_db_bytes <= 0:
            raise ValueError("max_work_db_bytes must be positive")


class DatasetStorageLimitError(CanonicalStorageLimitError, ValueError):
    pass


class DatasetPipeline:
    def __init__(
        self,
        reader,
        normalizer,
        builder,
        transforms: Iterable = (),
        *,
        plugin_bindings: Iterable[object] = (),
    ) -> None:
        self.reader = reader
        self.normalizer = normalizer
        self.builder = builder
        self.transforms = tuple(transforms)
        self.plugin_bindings = tuple(plugin_bindings)

    def prepare(self, source: str | Path, config: DatasetPrepareConfig) -> PreparedDataset:
        source_path = Path(source).resolve()
        if not source_path.exists():
            raise ValueError(f"dataset source does not exist: {source_path}")
        logger.debug("dataset_prepare_start source=%s work_dir=%s", source_path, config.work_dir)
        work_dir = Path(config.work_dir)
        work_dir.mkdir(parents=True, exist_ok=True)
        prepare_source = getattr(self.reader, "prepare_source", None)
        if prepare_source is not None:
            prepare_source(source_path)
        source_hash = _source_hash(source_path, self.reader)
        pipeline_hash = self._pipeline_hash()
        base_id = hashlib.sha256(f"{source_hash}:{pipeline_hash}".encode()).hexdigest()[:24]
        snapshot_id = (
            base_id
            if config.cache_policy is CachePolicy.REUSE
            else f"{base_id}-{uuid.uuid4().hex[:8]}"
        )
        prepared_path = work_dir / f"prepared-{snapshot_id}.db"
        if config.cache_policy is CachePolicy.REUSE:
            _expire_cache(work_dir, config.cache_ttl_hours)
            _prune_lru(work_dir, config.max_work_db_bytes, exclude=prepared_path)
        if prepared_path.exists():
            prepared = _load_prepared(prepared_path, snapshot_id)
            prepared_path.touch()
            manifest = replace(
                prepared.manifest,
                diagnostics=replace(
                    prepared.manifest.diagnostics,
                    cache_status="hit",
                    cache_key=snapshot_id,
                    process_rss_high_water_bytes=process_rss_high_water_bytes(),
                ),
            )
            logger.debug(
                "dataset_prepare_cache_hit snapshot=%s units=%s", snapshot_id, manifest.unit_count
            )
            return replace(prepared, manifest=manifest)

        minimum_free = min(
            config.ingest_batch_bytes * 2,
            config.max_work_db_bytes or config.ingest_batch_bytes * 2,
        )
        if shutil.disk_usage(work_dir).free < minimum_free:
            raise DatasetStorageLimitError(
                f"dataset work directory requires at least {minimum_free} free bytes"
            )
        build_id = uuid.uuid4().hex
        staging_path = work_dir / f".staging-{build_id}.db"
        building_path = work_dir / f".prepared-building-{build_id}.db"
        build_paths = (staging_path, building_path)
        raw_count = normalized_count = rejected_count = 0
        issue_counts: dict[str, int] = {}
        issue_sample: list[DatasetIssue] = []
        source_bytes = _source_size(source_path)

        staging = connect(staging_path)
        prepared: sqlite3.Connection | None = None
        try:
            initialize_staging(staging, config.memory_budget_mb)
            _check_build_size(build_paths, config.max_work_db_bytes)
            batch: list[tuple] = []
            batch_bytes = 0
            ingest_started = time.perf_counter()
            for raw_count, raw in enumerate(self.reader.read(source_path), start=1):
                try:
                    normalized = self.normalizer.normalize(raw)
                    for transform in self.transforms:
                        if normalized is None:
                            break
                        normalized = transform.apply(normalized)
                    if normalized is None:
                        rejected_count += 1
                        continue
                    row = _staging_row(raw_count, raw.source_ref, normalized)
                except (TypeError, ValueError) as error:
                    rejected_count += 1
                    code = "NORMALIZATION_ERROR"
                    issue_counts[code] = issue_counts.get(code, 0) + 1
                    issue = DatasetIssue(code, "error", raw.source_ref, str(error))
                    if len(issue_sample) < 100:
                        issue_sample.append(issue)
                    continue

                batch.append(row)
                batch_bytes += len(row[10].encode("utf-8")) + len(row[11].encode("utf-8"))
                normalized_count += 1
                if (
                    len(batch) >= config.ingest_batch_rows
                    or batch_bytes >= config.ingest_batch_bytes
                ):
                    _flush_staging(staging, batch)
                    _check_build_size(build_paths, config.max_work_db_bytes)
                    batch.clear()
                    batch_bytes = 0
            if batch:
                _flush_staging(staging, batch)
            ingest_duration_s = max(time.perf_counter() - ingest_started, 1e-12)
            create_staging_indexes(staging)
            staging.commit()
            _check_build_size(build_paths, config.max_work_db_bytes)

            prepared = connect(building_path)
            initialize_prepared(prepared, config.memory_budget_mb)
            _check_build_size(build_paths, config.max_work_db_bytes)
            staging_db_bytes = _sqlite_size(staging_path)
            build_started = time.perf_counter()
            unit_count = self.builder.build(staging, prepared)
            build_duration_s = max(time.perf_counter() - build_started, 1e-12)
            _check_build_size(build_paths, config.max_work_db_bytes)
            prepared_db_bytes = _sqlite_size(building_path)
            manifest = DatasetManifest(
                source_uri=str(source_path),
                source_hash=source_hash,
                reader_name=self.reader.name,
                normalizer_name=self.normalizer.name,
                builder_name=self.builder.name,
                plugin_versions={
                    self.reader.name: self.reader.version,
                    self.normalizer.name: self.normalizer.version,
                    self.builder.name: self.builder.version,
                    **{item.name: item.version for item in self.transforms},
                },
                raw_count=raw_count,
                normalized_count=normalized_count,
                unit_count=unit_count,
                rejected_count=rejected_count,
                plugin_bindings=tuple(
                    item.as_dict() if hasattr(item, "as_dict") else dict(item)
                    for item in self.plugin_bindings
                ),
                issue_counts=issue_counts,
                issue_sample=tuple(issue_sample),
                diagnostics=DatasetDiagnostics(
                    cache_status="miss",
                    cache_key=snapshot_id,
                    ingest_duration_s=ingest_duration_s,
                    ingest_rows_per_s=raw_count / ingest_duration_s,
                    ingest_bytes_per_s=source_bytes / ingest_duration_s,
                    staging_db_bytes=staging_db_bytes,
                    prepared_db_bytes=prepared_db_bytes,
                    external_sort_duration_s=(
                        build_duration_s
                        if getattr(self.builder, "records_external_sort", False)
                        else 0.0
                    ),
                    process_rss_high_water_bytes=process_rss_high_water_bytes(),
                ),
            )
            prepared.execute(
                "INSERT INTO dataset_snapshots(snapshot_id, manifest_json) VALUES (?, ?)",
                (snapshot_id, _manifest_json(manifest)),
            )
            prepared.executemany(
                "INSERT INTO dataset_issues(code, severity, source_ref, message) "
                "VALUES (?, ?, ?, ?)",
                [(i.code, i.severity, i.source_ref, i.message) for i in issue_sample],
            )
            prepared.commit()
            _check_build_size(build_paths, config.max_work_db_bytes)
            prepared.close()
            prepared = None
            os.replace(building_path, prepared_path)
            _prune_lru(work_dir, config.max_work_db_bytes, exclude=prepared_path)
            logger.debug("dataset_prepare_complete snapshot=%s units=%s", snapshot_id, unit_count)
            return PreparedDataset(snapshot_id, str(prepared_path), manifest)
        finally:
            staging.close()
            if prepared is not None:
                prepared.close()
            _unlink_sqlite(staging_path)
            _unlink_sqlite(building_path)

    def _pipeline_hash(self) -> str:
        payload = {
            "reader": [
                self.reader.name,
                self.reader.version,
                getattr(self.reader, "fingerprint", lambda: {})(),
            ],
            "normalizer": [self.normalizer.name, self.normalizer.version],
            "builder": [
                self.builder.name,
                self.builder.version,
                self.builder.fingerprint(),
            ],
            "transforms": [
                [item.name, item.version, getattr(item, "fingerprint", lambda: {})()]
                for item in self.transforms
            ],
            "bindings": [
                item.as_dict() if hasattr(item, "as_dict") else dict(item)
                for item in self.plugin_bindings
            ],
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    def release(self, prepared: PreparedDataset, config: DatasetPrepareConfig) -> None:
        if config.cache_policy is CachePolicy.RUN_SCOPED:
            _unlink_sqlite(Path(prepared.store_uri))


def _staging_row(index: int, source_ref: str, value: NormalizedRequest) -> tuple:
    request = RequestTemplate(
        source_request_id=value.source_request_id,
        input=value.input,
        expected_input_tokens=value.expected_input_tokens,
        max_output_tokens=value.expected_output_tokens,
        historical_created_at=value.created_at,
        historical_completed_at=value.completed_at,
        metadata=value.metadata,
    )
    return (
        index,
        source_ref,
        value.source_request_id,
        value.user_key,
        value.conversation_key,
        datetime_to_ns(value.created_at),
        datetime_to_ns(value.completed_at),
        value.stable_sequence if value.stable_sequence is not None else index,
        value.expected_input_tokens,
        value.expected_output_tokens,
        request_to_json(request),
        mapping_to_json(value.metadata),
    )


def _flush_staging(connection: sqlite3.Connection, rows: list[tuple]) -> None:
    connection.executemany(
        """
        INSERT INTO normalized_requests(
          row_id, source_ref, source_request_id, user_key, conversation_key,
          created_ns, completed_ns, stable_sequence, input_tokens, output_tokens,
          request_json, metadata_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    connection.commit()


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    if path.is_file():
        _update_file_hash(digest, path)
    elif path.is_dir():
        for file in iter_disk_sorted_files(path, recursive=True):
            digest.update(file.relative_to(path).as_posix().encode("utf-8"))
            digest.update(b"\0")
            _update_file_hash(digest, file)
            digest.update(b"\0")
    else:
        raise FileNotFoundError(path)
    return digest.hexdigest()


def _source_hash(path: Path, reader) -> str:
    base_hash = _file_hash(path)
    dependencies = tuple(getattr(reader, "source_dependencies", lambda _source: ())(path))
    if not dependencies:
        return base_hash
    digest = hashlib.sha256(base_hash.encode())
    for index, item in enumerate(dependencies):
        dependency = Path(item).resolve()
        digest.update(str(index).encode())
        digest.update(_file_hash(dependency).encode())
    return digest.hexdigest()


def _update_file_hash(digest, path: Path) -> None:
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)


def _source_size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def _expire_cache(work_dir: Path, ttl_hours: int) -> None:
    cutoff = time.time() - ttl_hours * 60 * 60
    for path in work_dir.glob("prepared-*.db"):
        if path.stat().st_mtime < cutoff:
            _unlink_sqlite(path)


def _prune_lru(work_dir: Path, limit: int | None, *, exclude: Path) -> None:
    if limit is None:
        return
    files = list(work_dir.glob("prepared-*.db"))
    total = sum(path.stat().st_size for path in files)
    for path in sorted(files, key=lambda item: (item.stat().st_mtime, item.name)):
        if total <= limit:
            break
        if path == exclude:
            continue
        size = path.stat().st_size
        _unlink_sqlite(path)
        total -= size
    if total > limit:
        raise DatasetStorageLimitError(f"prepared cache exceeds max_work_db_bytes={limit}")


def _check_build_size(paths: tuple[Path, ...], limit: int | None) -> None:
    if limit is None:
        return
    size = sum(_sqlite_size(path) for path in paths)
    if size > limit:
        raise DatasetStorageLimitError(
            f"dataset build exceeds max_work_db_bytes={limit}: {size} bytes"
        )


def _sqlite_size(path: Path) -> int:
    return sum(item.stat().st_size for item in path.parent.glob(f"{path.name}*") if item.is_file())


def _unlink_sqlite(path: Path) -> None:
    for item in path.parent.glob(f"{path.name}*"):
        if item.is_file():
            item.unlink(missing_ok=True)


def _manifest_json(manifest: DatasetManifest) -> str:
    return json.dumps(
        dataset_manifest_dict(manifest),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def dataset_manifest_dict(manifest: DatasetManifest) -> dict[str, object]:
    return {
        "source_uri": manifest.source_uri,
        "source_hash": manifest.source_hash,
        "reader_name": manifest.reader_name,
        "normalizer_name": manifest.normalizer_name,
        "adapter_name": manifest.adapter_name,
        "builder_name": manifest.builder_name,
        "plugin_versions": dict(manifest.plugin_versions),
        "plugin_bindings": [dict(item) for item in manifest.plugin_bindings],
        "raw_count": manifest.raw_count,
        "normalized_count": manifest.normalized_count,
        "unit_count": manifest.unit_count,
        "rejected_count": manifest.rejected_count,
        "issue_counts": dict(manifest.issue_counts),
        "issue_sample": [asdict(issue) for issue in manifest.issue_sample],
        "diagnostics": asdict(manifest.diagnostics),
    }


def _load_prepared(path: Path, snapshot_id: str) -> PreparedDataset:
    with connect(path, read_only=True) as connection:
        row = connection.execute(
            "SELECT manifest_json FROM dataset_snapshots WHERE snapshot_id = ?",
            (snapshot_id,),
        ).fetchone()
    if row is None:
        raise ValueError(f"prepared dataset is missing manifest: {path}")
    data = json.loads(row[0])
    adapter_name = data.pop("adapter_name", None)
    if "normalizer_name" not in data and adapter_name is not None:
        data["normalizer_name"] = adapter_name
    data["issue_sample"] = tuple(DatasetIssue(**item) for item in data["issue_sample"])
    data["diagnostics"] = DatasetDiagnostics(**data.get("diagnostics", {}))
    manifest = DatasetManifest(**data)
    return PreparedDataset(snapshot_id, str(path), manifest)
