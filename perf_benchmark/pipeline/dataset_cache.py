from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any
from uuid import uuid4

from platformdirs import user_cache_path
import portalocker
from portalocker.exceptions import AlreadyLocked
import pyarrow as pa

MAX_CACHE_BYTES = 10 * 1024**3
CACHE_FORMAT_VERSION = 1
logger = logging.getLogger("perf_benchmark.pipeline.dataset_cache")


@dataclass(frozen=True, slots=True)
class DatasetCacheSettings:
    enabled: bool
    root: Path
    max_bytes: int


@dataclass(slots=True)
class CacheLease:
    cache: DatasetCache
    key: str
    enabled: bool
    hit: bool
    directory: Path
    lock: portalocker.Lock | None
    published: bool = False

    @property
    def parts(self) -> tuple[Path, ...]:
        return tuple(sorted(self.directory.glob("part-*.arrow")))

    def publish(self) -> bool:
        if self.hit or not self.enabled:
            return self.hit
        complete = self.directory / "complete"
        complete.touch(mode=0o600)
        os.chmod(complete, 0o600)
        size = _directory_size(self.directory)
        if size > self.cache.max_bytes:
            self._release_lock()
            return False
        removed_entries, removed_bytes = self.cache._evict_for(
            size,
            exclude=self.key,
        )
        if removed_entries:
            logger.info(
                "dataset cache LRU removed_entries=%d removed_bytes=%d",
                removed_entries,
                removed_bytes,
            )
        destination = self.cache.entries / self.key
        if destination.exists():
            shutil.rmtree(self.directory)
            self.directory = destination
        else:
            os.replace(self.directory, destination)
            self.directory = destination
        self.published = True
        self.cache.touch(self.directory)
        self._release_lock()
        return True

    def close(self) -> None:
        if not self.hit and not self.published and self.directory.exists():
            shutil.rmtree(self.directory, ignore_errors=True)
        self._release_lock()

    def _release_lock(self) -> None:
        if self.lock is not None:
            self.lock.release()
            self.lock = None


@dataclass(frozen=True, slots=True)
class CacheClearResult:
    removed_entries: int
    removed_bytes: int
    skipped_active_entries: int
    cache_directory: str

    def as_dict(self) -> dict[str, int | str]:
        return asdict(self)


class DatasetCache:
    def __init__(
        self,
        root: Path | None = None,
        *,
        max_bytes: int = MAX_CACHE_BYTES,
    ) -> None:
        self.root = (root or self.default_root()).expanduser()
        self.max_bytes = max_bytes
        self.entries = self.root / "entries"
        self.locks = self.root / "locks"
        self._prepare_directory(self.root)
        self._prepare_directory(self.entries)
        self._prepare_directory(self.locks)

    @staticmethod
    def default_root() -> Path:
        return (
            user_cache_path("perf-benchmark")
            / "datasets"
            / f"v{CACHE_FORMAT_VERSION}"
        )

    def clear(self) -> CacheClearResult:
        self._cleanup_temporary_directories()
        removed_entries = 0
        removed_bytes = 0
        skipped = 0
        for entry in sorted(self.entries.iterdir()):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            lock = _file_lock(
                self.locks / f"{entry.name}.lock",
                shared=False,
                nonblocking=True,
            )
            try:
                lock.acquire()
            except AlreadyLocked:
                skipped += 1
                continue
            try:
                if not (entry / "complete").is_file():
                    shutil.rmtree(entry, ignore_errors=True)
                    continue
                size = _directory_size(entry)
                shutil.rmtree(entry)
                removed_entries += 1
                removed_bytes += size
            finally:
                lock.release()
        return CacheClearResult(
            removed_entries,
            removed_bytes,
            skipped,
            str(self.root),
        )

    def key(
        self,
        *,
        source_kind: str,
        identity: dict[str, Any],
        implementation_revision: int,
        reader_batch_rows: int,
        files: tuple[Path, ...],
    ) -> str:
        sources = []
        for path in files:
            stat = path.stat()
            sources.append({
                "path": str(path.resolve()),
                "size": stat.st_size,
                "inode": stat.st_ino,
                "mtime_ns": stat.st_mtime_ns,
                "ctime_ns": stat.st_ctime_ns,
            })
        value = {
            "source_kind": source_kind,
            "identity": identity,
            "implementation_revision": implementation_revision,
            "reader_batch_rows": reader_batch_rows,
            "sources": sources,
        }
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def acquire(
        self,
        key: str,
        *,
        enabled: bool,
        temporary_root: Path | None,
    ) -> CacheLease:
        self._cleanup_temporary_directories()
        if not enabled:
            if temporary_root is not None:
                temporary_root.mkdir(parents=True, exist_ok=True)
            directory = Path(tempfile.mkdtemp(
                prefix="perf-benchmark-dataset-",
                dir=str(temporary_root) if temporary_root is not None else None,
            ))
            return CacheLease(self, key, False, False, directory, None)
        entry = self.entries / key
        lock_path = self.locks / f"{key}.lock"
        while True:
            read_lock = _file_lock(lock_path, shared=True)
            read_lock.acquire()
            if self._valid_entry(entry):
                self.touch(entry)
                removed_entries, removed_bytes = self._evict_for(0, exclude=key)
                if removed_entries:
                    logger.info(
                        "dataset cache LRU removed_entries=%d removed_bytes=%d",
                        removed_entries,
                        removed_bytes,
                    )
                return CacheLease(self, key, True, True, entry, read_lock)
            read_lock.release()

            build_lock = _file_lock(lock_path, shared=False)
            build_lock.acquire()
            if self._valid_entry(entry):
                build_lock.release()
                continue
            if entry.exists():
                logger.info("dataset cache corruption rebuild key=%s", key)
                shutil.rmtree(entry, ignore_errors=True)
            directory = self.entries / f".{key}.{uuid4().hex}.tmp"
            directory.mkdir(mode=0o700)
            return CacheLease(self, key, True, False, directory, build_lock)

    @staticmethod
    def touch(entry: Path) -> None:
        (entry / "complete").touch()

    def _valid_entry(self, entry: Path) -> bool:
        complete = entry / "complete"
        parts = tuple(sorted(entry.glob("part-*.arrow"))) if entry.is_dir() else ()
        if not complete.is_file() or not parts:
            return False
        schema: pa.Schema | None = None
        try:
            for part in parts:
                with part.open("rb") as stream:
                    reader = pa.ipc.open_file(stream)
                    if schema is None:
                        schema = reader.schema
                    elif not reader.schema.equals(schema, check_metadata=False):
                        return False
        except (OSError, pa.ArrowException):
            return False
        return True

    def _evict_for(self, incoming: int, *, exclude: str) -> tuple[int, int]:
        entries = []
        total = 0
        removed_entries = 0
        removed_bytes = 0
        for entry in self.entries.iterdir():
            complete = entry / "complete"
            if (
                not entry.is_dir()
                or entry.name.startswith(".")
                or not complete.is_file()
            ):
                continue
            try:
                size = _directory_size(entry)
                last_used = complete.stat().st_mtime_ns
            except FileNotFoundError:
                continue
            total += size
            if entry.name != exclude:
                entries.append((last_used, entry, size))
        for _, entry, size in sorted(entries):
            if total + incoming <= self.max_bytes:
                break
            lock = _file_lock(
                self.locks / f"{entry.name}.lock",
                shared=False,
                nonblocking=True,
            )
            try:
                lock.acquire()
            except AlreadyLocked:
                continue
            try:
                if not entry.exists():
                    total -= size
                    continue
                current_size = _directory_size(entry)
                shutil.rmtree(entry)
                total -= size
                removed_entries += 1
                removed_bytes += current_size
            finally:
                lock.release()
        return removed_entries, removed_bytes

    @staticmethod
    def _prepare_directory(path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass

    def _cleanup_temporary_directories(self) -> None:
        for directory in self.entries.glob(".*.tmp"):
            if not directory.is_dir():
                continue
            pieces = directory.name.split(".")
            if len(pieces) < 4:
                continue
            key = pieces[1]
            lock = _file_lock(
                self.locks / f"{key}.lock",
                shared=False,
                nonblocking=True,
            )
            try:
                lock.acquire()
            except AlreadyLocked:
                continue
            try:
                shutil.rmtree(directory, ignore_errors=True)
            finally:
                lock.release()


def _directory_size(path: Path) -> int:
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def dataset_cache_settings(
    config: dict[str, Any],
    *,
    base_dir: Path,
) -> DatasetCacheSettings:
    value = config.get("streaming", {})
    if not isinstance(value, dict):
        raise TypeError("streaming must be an object")
    enabled = value.get("dataset_cache", True)
    if not isinstance(enabled, bool):
        raise TypeError("streaming.dataset_cache must be a boolean")
    max_bytes = _cache_byte_size(
        value.get("dataset_cache_max_bytes", "10GiB")
    )
    configured = value.get("dataset_cache_directory")
    if configured is None:
        root = DatasetCache.default_root()
    else:
        if not isinstance(configured, str) or not configured.strip():
            raise TypeError(
                "streaming.dataset_cache_directory must be a non-empty string"
            )
        directory = Path(configured).expanduser()
        if not directory.is_absolute():
            directory = base_dir / directory
        root = directory.resolve() / f"v{CACHE_FORMAT_VERSION}"
    return DatasetCacheSettings(enabled, root, max_bytes)


def _cache_byte_size(value: object) -> int:
    if isinstance(value, bool):
        raise TypeError(
            "streaming.dataset_cache_max_bytes must be a positive integer "
            "or use KiB, MiB or GiB"
        )
    if isinstance(value, int):
        size = value
    else:
        match = re.fullmatch(r"([1-9][0-9]*)(KIB|MIB|GIB)", str(value).upper())
        if match is None:
            raise ValueError(
                "streaming.dataset_cache_max_bytes must be a positive integer "
                "or use KiB, MiB or GiB"
            )
        scale = {"KIB": 1024, "MIB": 1024**2, "GIB": 1024**3}[match.group(2)]
        size = int(match.group(1)) * scale
    if size <= 0:
        raise ValueError("streaming.dataset_cache_max_bytes must be positive")
    return size


def _file_lock(
    path: Path,
    *,
    shared: bool,
    nonblocking: bool = False,
) -> portalocker.Lock:
    flags = (
        portalocker.LockFlags.SHARED
        if shared
        else portalocker.LockFlags.EXCLUSIVE
    )
    if nonblocking:
        flags |= portalocker.LockFlags.NON_BLOCKING
    return portalocker.Lock(path, mode="a", timeout=None, flags=flags)


__all__ = [
    "CACHE_FORMAT_VERSION",
    "CacheClearResult",
    "CacheLease",
    "DatasetCache",
    "DatasetCacheSettings",
    "MAX_CACHE_BYTES",
    "dataset_cache_settings",
]
