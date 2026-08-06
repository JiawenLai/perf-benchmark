from __future__ import annotations

import hashlib
import json
import logging
import os
import resource
import shutil
import sqlite3
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Iterable, Mapping

from perf_benchmark.core.errors import (
    DatasetSourceChangedError,
    DatasetStorageLimitError as CanonicalStorageLimitError,
)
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
from perf_benchmark.datasets.pipeline.media import MediaLimits, PreparedMediaStore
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
    ingest_batch_bytes: int = 12 * 1024 * 1024
    cache_policy: CachePolicy = CachePolicy.REUSE
    cache_ttl_hours: int = 168
    max_work_db_bytes: int | None = None
    media_max_item_bytes: int = 32 * 1024 * 1024
    media_max_aggregate_bytes: int = 256 * 1024 * 1024
    media_max_items: int = 4096
    media_max_items_per_request: int = 32
    protocol_media: Mapping[str, object] | None = None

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
        MediaLimits(
            self.media_max_item_bytes,
            self.media_max_aggregate_bytes,
            self.media_max_items,
            self.media_max_items_per_request,
        )


class DatasetStorageLimitError(CanonicalStorageLimitError, ValueError):
    pass


class DatasetPipeline:
    def __init__(
        self,
        reader,
        normalizer,
        builder,
        *,
        plugin_bindings: Iterable[object] = (),
    ) -> None:
        self.reader = reader
        self.normalizer = normalizer
        self.builder = builder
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
        source_facts = _source_hash(
            source_path,
            self.reader,
            memory_budget_mb=config.memory_budget_mb,
        )
        source_hash = source_facts.value
        pipeline_hash = self._pipeline_hash()
        base_id = hashlib.sha256(f"{source_hash}:{pipeline_hash}".encode()).hexdigest()[:24]
        snapshot_id = (
            base_id
            if config.cache_policy is CachePolicy.REUSE
            else f"{base_id}-{uuid.uuid4().hex[:8]}"
        )
        prepared_path = work_dir / f"prepared-{snapshot_id}.db"
        media_path = work_dir / f"prepared-{snapshot_id}.media"
        if config.cache_policy is CachePolicy.REUSE:
            _expire_cache(work_dir, config.cache_ttl_hours)
            _prune_lru(work_dir, config.max_work_db_bytes, exclude=prepared_path)
        if prepared_path.exists():
            _validate_source_snapshot(source_path, self.reader, source_facts)
            prepared = _load_prepared(prepared_path, snapshot_id)
            if prepared.manifest.diagnostics.media_count and not media_path.is_dir():
                _unlink_prepared(prepared_path)
            else:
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
                return replace(
                    prepared,
                    manifest=manifest,
                    media_store_uri=str(media_path) if media_path.is_dir() else None,
                )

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
        media_building_path = work_dir / f".media-building-{build_id}"
        media_store = PreparedMediaStore(
            media_building_path,
            media_path,
            MediaLimits(
                min(
                    config.media_max_item_bytes,
                    int((config.protocol_media or {}).get("max_item_bytes") or config.media_max_item_bytes),
                ),
                min(
                    config.media_max_aggregate_bytes,
                    int((config.protocol_media or {}).get("max_aggregate_bytes") or config.media_max_aggregate_bytes),
                ),
                min(
                    config.media_max_items,
                    int((config.protocol_media or {}).get("max_items") or config.media_max_items),
                ),
                min(
                    config.media_max_items_per_request,
                    int((config.protocol_media or {}).get("max_items_per_request") or config.media_max_items_per_request),
                ),
            ),
            source_root=source_path,
            capabilities=config.protocol_media,
        )
        build_paths = (staging_path, building_path)
        raw_count = normalized_count = rejected_count = 0
        data_plane = "legacy-rows"
        issue_counts: dict[str, int] = {}
        issue_sample: list[DatasetIssue] = []
        source_bytes = source_facts.total_bytes
        batch_rows_high_water = batch_bytes_high_water = 0

        staging: sqlite3.Connection | None = None
        prepared: sqlite3.Connection | None = None
        completed = False
        try:
            append_normalized_batch = getattr(
                self.builder, "append_normalized_batch", None
            )
            read_normalized_batches = getattr(
                self.reader, "read_normalized_batches", None
            )
            read_batches = getattr(self.reader, "read_batches", None)
            normalize_batch = getattr(self.normalizer, "normalize_batch", None)
            direct_build = (
                append_normalized_batch is not None
                and normalize_batch is not None
                and (read_normalized_batches is not None or read_batches is not None)
            )
            if direct_build:
                prepared = connect(building_path)
                initialize_prepared(prepared, config.memory_budget_mb)
            else:
                staging = connect(staging_path)
                initialize_staging(staging, config.memory_budget_mb)
            _check_build_size(build_paths, config.max_work_db_bytes)
            ingest_started = time.perf_counter()
            if read_normalized_batches is not None and normalize_batch is not None:
                data_plane = "arrow-record-batch"
                for normalized_batch in read_normalized_batches(
                    source_path,
                    self.normalizer,
                    batch_rows=config.ingest_batch_rows,
                    batch_bytes=config.ingest_batch_bytes,
                ):
                    normalized_batch = media_store.localize_batch(normalized_batch)
                    batch_rows_high_water = max(
                        batch_rows_high_water, normalized_batch.num_rows
                    )
                    batch_bytes_high_water = max(
                        batch_bytes_high_water, normalized_batch.nbytes
                    )
                    raw_count += normalized_batch.num_rows
                    if direct_build:
                        normalized_count += append_normalized_batch(
                            prepared, normalized_batch, normalized_count
                        )
                    else:
                        rows = _normalized_batch_rows(normalized_batch, normalized_count)
                        normalized_count += len(rows)
                        _flush_staging(staging, rows)
                    _check_build_size(build_paths, config.max_work_db_bytes)
            elif read_batches is not None and normalize_batch is not None:
                data_plane = "arrow-record-batch"
                for raw_batch in read_batches(
                    source_path,
                    batch_rows=config.ingest_batch_rows,
                    batch_bytes=config.ingest_batch_bytes,
                ):
                    batch_rows_high_water = max(batch_rows_high_water, raw_batch.num_rows)
                    batch_bytes_high_water = max(batch_bytes_high_water, raw_batch.nbytes)
                    raw_count += raw_batch.num_rows
                    normalized_batch = normalize_batch(raw_batch)
                    normalized_batch = media_store.localize_batch(normalized_batch)
                    batch_rows_high_water = max(
                        batch_rows_high_water, normalized_batch.num_rows
                    )
                    batch_bytes_high_water = max(
                        batch_bytes_high_water, normalized_batch.nbytes
                    )
                    if direct_build:
                        normalized_count += append_normalized_batch(
                            prepared, normalized_batch, normalized_count
                        )
                    else:
                        rows = _normalized_batch_rows(normalized_batch, normalized_count)
                        normalized_count += len(rows)
                        _flush_staging(staging, rows)
                    _check_build_size(build_paths, config.max_work_db_bytes)
            else:
                raw_count, normalized_count, rejected_count = self._ingest_legacy_rows(
                    source_path,
                    staging,
                    config,
                    build_paths,
                    issue_counts,
                    issue_sample,
                    media_store,
                )
            ingest_duration_s = max(time.perf_counter() - ingest_started, 1e-12)
            staging_db_bytes = _sqlite_size(staging_path) if staging is not None else 0
            if direct_build:
                build_duration_s = 0.0
                unit_count = normalized_count
                prepared.commit()
            else:
                assert staging is not None
                create_staging_indexes(staging)
                staging.commit()
                _check_build_size(build_paths, config.max_work_db_bytes)
                prepared = connect(building_path)
                initialize_prepared(prepared, config.memory_budget_mb)
                _check_build_size(build_paths, config.max_work_db_bytes)
                build_started = time.perf_counter()
                unit_count = self.builder.build(staging, prepared)
                build_duration_s = max(time.perf_counter() - build_started, 1e-12)
            _check_build_size(build_paths, config.max_work_db_bytes)
            _validate_source_snapshot(source_path, self.reader, source_facts)
            prepared_db_bytes = _sqlite_size(building_path)
            source_provenance = getattr(
                self.reader, "source_provenance", lambda _source: {}
            )(source_path)
            if media_store.has_media:
                source_provenance = {**source_provenance, "media": media_store.facts()}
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
                source_provenance=source_provenance,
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
                    data_plane=data_plane,
                    source_file_count=source_facts.file_count,
                    source_bytes=source_facts.total_bytes,
                    hash_duration_s=source_facts.duration_s,
                    hash_bytes_per_s=source_facts.total_bytes / source_facts.duration_s,
                    hash_concurrency=source_facts.concurrency,
                    load_concurrency=max(
                        1, int(getattr(self.reader, "effective_concurrency", 1))
                    ),
                    batch_rows_high_water=batch_rows_high_water,
                    batch_bytes_high_water=batch_bytes_high_water,
                    generation_mode=str(
                        source_provenance.get("generation_mode") or ""
                    ),
                    generation_source_sessions=int(
                        source_provenance.get("source_sessions") or 0
                    ),
                    generation_sampled_sessions=int(
                        source_provenance.get("sampled_sessions") or 0
                    ),
                    media_count=media_store.reference_count,
                    media_bytes=media_store.total_bytes,
                    media_kinds=tuple(media_store.facts()["kinds"]),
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
            media_store.publish()
            os.replace(building_path, prepared_path)
            completed = True
            _prune_lru(work_dir, config.max_work_db_bytes, exclude=prepared_path)
            logger.debug("dataset_prepare_complete snapshot=%s units=%s", snapshot_id, unit_count)
            return PreparedDataset(
                snapshot_id,
                str(prepared_path),
                manifest,
                str(media_path) if media_store.has_media else None,
            )
        finally:
            if staging is not None:
                staging.close()
            if prepared is not None:
                prepared.close()
            close_normalizer = getattr(self.normalizer, "close", None)
            if close_normalizer is not None:
                close_normalizer()
            _unlink_sqlite(staging_path)
            _unlink_sqlite(building_path)
            media_store.discard()
            if not completed and media_path.exists():
                shutil.rmtree(media_path, ignore_errors=True)

    def _ingest_legacy_rows(
        self,
        source_path: Path,
        staging: sqlite3.Connection,
        config: DatasetPrepareConfig,
        build_paths: tuple[Path, ...],
        issue_counts: dict[str, int],
        issue_sample: list[DatasetIssue],
        media_store: PreparedMediaStore,
    ) -> tuple[int, int, int]:
        raw_count = normalized_count = rejected_count = 0
        batch: list[tuple] = []
        batch_bytes = 0
        for raw_count, raw in enumerate(self.reader.read(source_path), start=1):
            try:
                normalized = self.normalizer.normalize(raw)
                if normalized is None:
                    rejected_count += 1
                    continue
            except (TypeError, ValueError) as error:
                rejected_count += 1
                code = "NORMALIZATION_ERROR"
                issue_counts[code] = issue_counts.get(code, 0) + 1
                issue = DatasetIssue(code, "error", raw.source_ref, str(error))
                if len(issue_sample) < 100:
                    issue_sample.append(issue)
                continue
            try:
                request = media_store.localize_request(
                    RequestTemplate(
                        normalized.source_request_id,
                        normalized.input,
                        normalized.expected_input_tokens,
                        normalized.expected_output_tokens,
                        normalized.created_at,
                        normalized.completed_at,
                        normalized.metadata,
                    ),
                    raw.source_ref,
                )
                normalized = replace(normalized, input=request.input)
                row = _staging_row(raw_count, raw.source_ref, normalized)
            except (TypeError, ValueError) as error:
                raise ValueError(f"{raw.source_ref}: media preparation failed: {error}") from error
            batch.append(row)
            batch_bytes += len(row[10].encode("utf-8")) + len(row[11].encode("utf-8"))
            normalized_count += 1
            if len(batch) >= config.ingest_batch_rows or batch_bytes >= config.ingest_batch_bytes:
                _flush_staging(staging, batch)
                _check_build_size(build_paths, config.max_work_db_bytes)
                batch.clear()
                batch_bytes = 0
        if batch:
            _flush_staging(staging, batch)
        return raw_count, normalized_count, rejected_count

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
            _unlink_prepared(Path(prepared.store_uri))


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


def _normalized_batch_rows(batch, offset: int) -> list[tuple]:
    columns = {name: batch.column(name) for name in batch.schema.names}
    rows = []
    for index in range(batch.num_rows):
        def value(name):
            return columns[name][index].as_py()

        rows.append(
            (
                offset + index + 1,
                value("source_ref"),
                value("source_request_id"),
                value("user_key"),
                value("conversation_key"),
                value("created_ns"),
                value("completed_ns"),
                value("stable_sequence") or offset + index + 1,
                value("input_tokens"),
                value("output_tokens"),
                value("request_json"),
                value("metadata_json"),
            )
        )
    return rows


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


@dataclass(frozen=True, slots=True)
class _SourceFileState:
    key: str
    path: Path
    size: int
    mtime_ns: int


@dataclass(frozen=True, slots=True)
class _SourceHashResult:
    value: str
    states: tuple[_SourceFileState, ...]
    file_count: int
    total_bytes: int
    duration_s: float
    concurrency: int


def _source_hash(
    path: Path,
    reader,
    *,
    memory_budget_mb: int,
) -> _SourceHashResult:
    started = time.perf_counter()
    base_files = _reader_source_files(path, reader)
    base_hash, states, concurrency = _hash_path(
        path,
        base_files,
        group="source",
        memory_budget_mb=memory_budget_mb,
    )
    all_states = list(states)
    dependencies = tuple(getattr(reader, "source_dependencies", lambda _source: ())(path))
    identity = getattr(reader, "source_identity", lambda _source: None)(path)
    if dependencies or identity is not None:
        digest = hashlib.sha256(base_hash.encode())
        if identity is not None:
            digest.update(
                json.dumps(identity, sort_keys=True, separators=(",", ":")).encode(
                    "utf-8"
                )
            )
        for index, item in enumerate(dependencies):
            dependency = Path(item).resolve()
            dependency_hash, dependency_states, dependency_concurrency = _hash_path(
                dependency,
                _path_files(dependency),
                group=f"dependency-{index}",
                memory_budget_mb=memory_budget_mb,
            )
            digest.update(str(index).encode())
            digest.update(dependency_hash.encode())
            all_states.extend(dependency_states)
            concurrency = max(concurrency, dependency_concurrency)
        value = digest.hexdigest()
    else:
        value = base_hash
    duration_s = max(time.perf_counter() - started, 1e-12)
    return _SourceHashResult(
        value=value,
        states=tuple(all_states),
        file_count=len(all_states),
        total_bytes=sum(state.size for state in all_states),
        duration_s=duration_s,
        concurrency=concurrency,
    )


def _hash_path(
    root: Path,
    files: tuple[Path, ...],
    *,
    group: str,
    memory_budget_mb: int,
) -> tuple[str, tuple[_SourceFileState, ...], int]:
    states = tuple(_file_state(root, file, group) for file in files)
    workers = _bounded_file_concurrency(
        len(states), memory_budget_mb=memory_budget_mb
    )
    identities: dict[Path, bytes] = {}
    try:
        with ThreadPoolExecutor(
            max_workers=workers, thread_name_prefix="dataset-hash"
        ) as pool:
            for offset in range(0, len(states), workers * 2):
                window = states[offset : offset + workers * 2]
                futures = {
                    pool.submit(_file_digest, state): state
                    for state in window
                }
                for future in as_completed(futures):
                    state = futures[future]
                    identities[state.path] = future.result()
    except (FileNotFoundError, OSError) as error:
        raise _source_changed(root, "selected file changed during hash") from error

    if root.is_file() and len(states) == 1:
        return identities[states[0].path].hex(), states, workers
    digest = hashlib.sha256()
    digest.update(b"directory-sha256-v3\0")
    for state in states:
        digest.update(state.key.encode("utf-8"))
        digest.update(b"\0")
        digest.update(identities[state.path])
        digest.update(b"\0")
    return digest.hexdigest(), states, workers


def _file_digest(state: _SourceFileState) -> bytes:
    digest = hashlib.sha256()
    with state.path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    current = _file_state_from_stat(state.key, state.path)
    if (current.size, current.mtime_ns) != (state.size, state.mtime_ns):
        raise _source_changed(state.path, "selected file changed during hash")
    return digest.digest()


def _reader_source_files(
    path: Path,
    reader,
    *,
    refresh: bool = False,
) -> tuple[Path, ...]:
    source_files = getattr(reader, "source_files", None)
    if source_files is not None:
        try:
            files = source_files(path, refresh=refresh)
        except TypeError:
            files = source_files(path)
        return tuple(_absolute_source_file(item) for item in files)
    return _path_files(path)


def _path_files(path: Path) -> tuple[Path, ...]:
    if path.is_file():
        return (path.resolve(),)
    if path.is_dir():
        return tuple(
            _absolute_source_file(item)
            for item in iter_disk_sorted_files(path, recursive=True)
        )
    raise FileNotFoundError(path)


def _absolute_source_file(path: str | Path) -> Path:
    candidate = Path(path)
    if candidate.is_absolute() and not candidate.is_symlink():
        return candidate
    return candidate.resolve()


def _file_state(root: Path, path: Path, group: str) -> _SourceFileState:
    key = "." if root.is_file() else path.relative_to(root).as_posix()
    return _file_state_from_stat(f"{group}:{key}", path)


def _file_state_from_stat(key: str, path: Path) -> _SourceFileState:
    stat = path.stat()
    return _SourceFileState(key, path, stat.st_size, stat.st_mtime_ns)


def _bounded_file_concurrency(file_count: int, *, memory_budget_mb: int) -> int:
    if file_count <= 1:
        return 1
    cpu_limit = max(1, min(os.cpu_count() or 1, 8))
    memory_limit = max(1, memory_budget_mb // 8)
    try:
        fd_limit = max(1, (resource.getrlimit(resource.RLIMIT_NOFILE)[0] - 64) // 2)
    except (OSError, ValueError):
        fd_limit = cpu_limit
    return max(1, min(file_count, cpu_limit, memory_limit, fd_limit))


def _validate_source_snapshot(
    source: Path,
    reader,
    expected: _SourceHashResult,
) -> None:
    try:
        expected_groups: dict[str, list[_SourceFileState]] = {}
        for state in expected.states:
            group = state.key.partition(":")[0]
            expected_groups.setdefault(group, []).append(state)
        _validate_file_group(
            _reader_source_files(source, reader, refresh=True),
            expected_groups.get("source", ()),
            source=source,
        )
        for index, item in enumerate(
            getattr(reader, "source_dependencies", lambda _source: ())(source)
        ):
            dependency = Path(item).resolve()
            _validate_file_group(
                _path_files(dependency),
                expected_groups.get(f"dependency-{index}", ()),
                source=source,
            )
    except (FileNotFoundError, OSError, ValueError) as error:
        if isinstance(error, DatasetSourceChangedError):
            raise
        raise _source_changed(source, "selected file set changed") from error


def _validate_file_group(
    current_files: tuple[Path, ...],
    expected_states: Iterable[_SourceFileState],
    *,
    source: Path,
) -> None:
    expected = {state.path: state for state in expected_states}
    current = set(current_files)
    if current != expected.keys():
        raise DatasetSourceChangedError(
            "dataset source changed during preparation: selected file set changed",
            context={
                "source": str(source.resolve()),
                "reason": "selected files were added or removed during preparation",
                "expected_file_count": len(expected),
                "current_file_count": len(current),
            },
        )
    for path, state in expected.items():
        observed = path.stat()
        if (observed.st_size, observed.st_mtime_ns) != (state.size, state.mtime_ns):
            raise DatasetSourceChangedError(
                f"dataset source changed during preparation: {path}",
                context={
                    "source": str(source.resolve()),
                    "reason": "selected file was modified during preparation",
                },
            )


def _source_changed(
    source: Path,
    reason: str,
    *,
    expected_file_count: int | None = None,
    current_file_count: int | None = None,
) -> DatasetSourceChangedError:
    context: dict[str, object] = {
        "source": str(source.resolve()),
        "reason": reason,
    }
    if expected_file_count is not None:
        context["expected_file_count"] = expected_file_count
    if current_file_count is not None:
        context["current_file_count"] = current_file_count
    return DatasetSourceChangedError(
        f"dataset source changed during preparation: {source}; {reason}",
        context=context,
    )


def _expire_cache(work_dir: Path, ttl_hours: int) -> None:
    cutoff = time.time() - ttl_hours * 60 * 60
    for path in work_dir.glob("prepared-*.db"):
        if path.stat().st_mtime < cutoff:
            _unlink_prepared(path)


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
        _unlink_prepared(path)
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


def _unlink_prepared(path: Path) -> None:
    _unlink_sqlite(path)
    shutil.rmtree(path.with_suffix(".media"), ignore_errors=True)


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
        "builder_name": manifest.builder_name,
        "plugin_versions": dict(manifest.plugin_versions),
        "plugin_bindings": [dict(item) for item in manifest.plugin_bindings],
        "raw_count": manifest.raw_count,
        "normalized_count": manifest.normalized_count,
        "unit_count": manifest.unit_count,
        "rejected_count": manifest.rejected_count,
        "issue_counts": dict(manifest.issue_counts),
        "issue_sample": [asdict(issue) for issue in manifest.issue_sample],
        "source_provenance": dict(manifest.source_provenance),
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
    data["issue_sample"] = tuple(DatasetIssue(**item) for item in data["issue_sample"])
    data["diagnostics"] = DatasetDiagnostics(**data.get("diagnostics", {}))
    manifest = DatasetManifest(**data)
    media_path = path.with_suffix(".media")
    return PreparedDataset(
        snapshot_id,
        str(path),
        manifest,
        str(media_path) if media_path.is_dir() else None,
    )
