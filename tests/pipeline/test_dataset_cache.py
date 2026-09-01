import os
from pathlib import Path

from filelock import FileLock
import pyarrow as pa

from perf_benchmark.pipeline.dataset_cache import DatasetCache


def _write_part(directory: Path, values: list[int]) -> int:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "part-00000.arrow"
    batch = pa.record_batch([values], names=["value"])
    with path.open("wb") as stream:
        with pa.ipc.new_file(
            stream,
            batch.schema,
            options=pa.ipc.IpcWriteOptions(compression="zstd"),
        ) as writer:
            writer.write_batch(batch)
    os.chmod(path, 0o600)
    return path.stat().st_size


def _complete_entry(cache: DatasetCache, key: str, values: list[int]) -> int:
    entry = cache.entries / key
    size = _write_part(entry, values)
    (entry / "complete").touch(mode=0o600)
    return size + (entry / "complete").stat().st_size


def test_cache_key_changes_with_source_metadata_and_reader_rows(tmp_path) -> None:
    source = tmp_path / "source.json"
    source.write_text("first")
    cache = DatasetCache(tmp_path / "cache")

    def key(rows: int) -> str:
        return cache.key(
            source_kind="fixture",
            identity={"format": "array"},
            library_version="1",
            implementation_revision=1,
            reader_batch_rows=rows,
            files=(source,),
        )

    first = key(10)
    assert key(11) != first
    source.write_text("second-value")
    assert key(10) != first


def test_corrupt_entry_is_rebuilt(tmp_path) -> None:
    cache = DatasetCache(tmp_path / "cache")
    entry = cache.entries / "broken"
    entry.mkdir()
    (entry / "part-00000.arrow").write_bytes(b"not arrow")
    (entry / "complete").touch()

    lease = cache.acquire("broken", enabled=True, temporary_root=None)
    try:
        assert lease.hit is False
        assert lease.directory != entry
        assert not entry.exists()
    finally:
        lease.close()


def test_publish_evicts_oldest_unlocked_entry(tmp_path) -> None:
    probe = DatasetCache(tmp_path / "probe")
    old_size = _complete_entry(probe, "old", [1, 2, 3])
    incoming_size = _complete_entry(probe, "measure", [4, 5, 6])
    cache_root = tmp_path / "cache"
    cache = DatasetCache(cache_root, max_bytes=old_size + incoming_size - 1)
    _complete_entry(cache, "old", [1, 2, 3])

    lease = cache.acquire("new", enabled=True, temporary_root=None)
    try:
        _write_part(lease.directory, [4, 5, 6])
        assert lease.publish() is True
    finally:
        lease.close()

    assert not (cache.entries / "old").exists()
    assert (cache.entries / "new" / "complete").is_file()


def test_oversized_entry_is_not_persisted(tmp_path) -> None:
    cache = DatasetCache(tmp_path / "cache", max_bytes=1)
    lease = cache.acquire("large", enabled=True, temporary_root=None)
    _write_part(lease.directory, [1])

    assert lease.publish() is False
    lease.close()

    assert not lease.directory.exists()
    assert not (cache.entries / "large").exists()


def test_clear_skips_active_entry_and_cleans_incomplete_directory(tmp_path) -> None:
    cache = DatasetCache(tmp_path / "cache")
    active_size = _complete_entry(cache, "active", [1])
    incomplete = cache.entries / "incomplete"
    incomplete.mkdir()
    (incomplete / "part-00000.arrow").write_bytes(b"temporary")
    lock = FileLock(cache.locks / "active.lock")
    lock.acquire()
    try:
        result = cache.clear()
    finally:
        lock.release()

    assert result.removed_entries == 0
    assert result.removed_bytes == 0
    assert result.skipped_active_entries == 1
    assert (cache.entries / "active").exists()
    assert active_size > 0
    assert not incomplete.exists()


def test_disabled_cache_uses_and_removes_run_temporary_directory(tmp_path) -> None:
    cache = DatasetCache(tmp_path / "cache")
    temporary_root = tmp_path / "run"
    lease = cache.acquire("disabled", enabled=False, temporary_root=temporary_root)
    _write_part(lease.directory, [1])
    directory = lease.directory

    lease.close()

    assert not directory.exists()
    assert not any(cache.entries.iterdir())
