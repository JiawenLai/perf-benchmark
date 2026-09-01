from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import time

import pyarrow as pa
import pytest

from perf_benchmark.pipeline.dataset_cache import (
    CACHE_FORMAT_VERSION,
    DatasetCache,
    dataset_cache_settings,
)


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


_HOLD_CACHE_LEASE = """
import sys
import time
from pathlib import Path
from perf_benchmark.pipeline.dataset_cache import DatasetCache

cache = DatasetCache(Path(sys.argv[1]))
lease = cache.acquire(sys.argv[2], enabled=True, temporary_root=None)
assert lease.hit
Path(sys.argv[3]).touch()
while not Path(sys.argv[4]).exists():
    time.sleep(0.01)
lease.close()
"""

_BUILD_CACHE_ENTRY = """
import sys
import time
from pathlib import Path
import pyarrow as pa
from perf_benchmark.pipeline.dataset_cache import DatasetCache

cache = DatasetCache(Path(sys.argv[1]))
lease = cache.acquire(sys.argv[2], enabled=True, temporary_root=None)
if not lease.hit:
    with Path(sys.argv[3]).open("a") as stream:
        stream.write("build\\n")
    Path(sys.argv[4]).touch()
    while not Path(sys.argv[5]).exists():
        time.sleep(0.01)
    batch = pa.record_batch([[1]], names=["value"])
    part = lease.directory / "part-00000.arrow"
    with part.open("wb") as stream:
        with pa.ipc.new_file(stream, batch.schema) as writer:
            writer.write_batch(batch)
    assert lease.publish()
lease.close()
"""


def _wait_for_file(path: Path, process: subprocess.Popen, timeout: float = 5) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return
        if process.poll() is not None:
            raise AssertionError(process.stderr.read())
        time.sleep(0.01)
    raise AssertionError(f"timed out waiting for {path}")


def test_cache_key_changes_only_with_content_identity(tmp_path) -> None:
    source = tmp_path / "source.json"
    source.write_text("first")
    cache = DatasetCache(tmp_path / "cache")

    def key(
        rows: int,
        *,
        revision: int = 1,
        identity: dict | None = None,
    ) -> str:
        return cache.key(
            source_kind="fixture",
            identity=identity or {"format": "array"},
            implementation_revision=revision,
            reader_batch_rows=rows,
            files=(source,),
        )

    first = key(10)
    assert key(11) != first
    assert key(10, revision=2) != first
    assert key(10, identity={"format": "unstructured"}) != first
    source.write_text("second-value")
    assert key(10) != first


def test_dataset_cache_settings_defaults_and_can_be_disabled(
    tmp_path,
    monkeypatch,
) -> None:
    default = tmp_path / "default" / f"v{CACHE_FORMAT_VERSION}"
    monkeypatch.setattr(DatasetCache, "default_root", staticmethod(lambda: default))

    settings = dataset_cache_settings({}, base_dir=tmp_path)
    disabled = dataset_cache_settings(
        {"streaming": {"dataset_cache": False}},
        base_dir=tmp_path,
    )

    assert settings.enabled is True
    assert settings.root == default
    assert settings.max_bytes == 10 * 1024**3
    assert disabled.enabled is False


def test_dataset_cache_settings_resolve_directory_and_capacity(tmp_path) -> None:
    settings = dataset_cache_settings(
        {"streaming": {
            "dataset_cache_directory": "cache/datasets",
            "dataset_cache_max_bytes": "12MiB",
        }},
        base_dir=tmp_path,
    )

    assert settings.root == (
        tmp_path / "cache" / "datasets" / f"v{CACHE_FORMAT_VERSION}"
    ).resolve()
    assert settings.max_bytes == 12 * 1024**2


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("dataset_cache", "false", "must be a boolean"),
        ("dataset_cache_directory", "", "non-empty string"),
        ("dataset_cache_directory", 123, "non-empty string"),
        ("dataset_cache_max_bytes", True, "positive integer"),
        ("dataset_cache_max_bytes", 0, "must be positive"),
        ("dataset_cache_max_bytes", "10GB", "use KiB, MiB or GiB"),
    ],
)
def test_dataset_cache_settings_reject_invalid_values(
    tmp_path,
    field,
    value,
    message,
) -> None:
    with pytest.raises((TypeError, ValueError), match=message):
        dataset_cache_settings(
            {"streaming": {field: value}},
            base_dir=tmp_path,
        )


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


def test_publish_releases_builder_before_lease_close(tmp_path) -> None:
    cache = DatasetCache(tmp_path / "cache")
    builder = cache.acquire("shared", enabled=True, temporary_root=None)
    _write_part(builder.directory, [1])
    assert builder.publish() is True

    with ThreadPoolExecutor(max_workers=1) as executor:
        reader = executor.submit(
            cache.acquire,
            "shared",
            enabled=True,
            temporary_root=None,
        ).result(timeout=1)
    try:
        assert reader.hit is True
    finally:
        reader.close()
        builder.close()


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
    active = cache.acquire("active", enabled=True, temporary_root=None)
    try:
        result = cache.clear()
    finally:
        active.close()

    assert result.removed_entries == 0
    assert result.removed_bytes == 0
    assert result.skipped_active_entries == 1
    assert (cache.entries / "active").exists()
    assert active_size > 0
    assert not incomplete.exists()


def test_hit_readers_share_one_entry_in_threads(tmp_path) -> None:
    cache = DatasetCache(tmp_path / "cache")
    _complete_entry(cache, "shared", [1])
    first = cache.acquire("shared", enabled=True, temporary_root=None)
    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            second = executor.submit(
                cache.acquire,
                "shared",
                enabled=True,
                temporary_root=None,
            ).result(timeout=1)
        try:
            assert second.hit is True
        finally:
            second.close()
    finally:
        first.close()


def test_hit_readers_share_one_entry_across_processes(tmp_path) -> None:
    cache_root = tmp_path / "cache"
    cache = DatasetCache(cache_root)
    _complete_entry(cache, "shared", [1])
    first_ready = tmp_path / "first-ready"
    second_ready = tmp_path / "second-ready"
    release = tmp_path / "release"
    first = subprocess.Popen(
        [
            sys.executable,
            "-c",
            _HOLD_CACHE_LEASE,
            str(cache_root),
            "shared",
            str(first_ready),
            str(release),
        ],
        text=True,
        stderr=subprocess.PIPE,
    )
    _wait_for_file(first_ready, first)
    clear_result = cache.clear()
    assert clear_result.skipped_active_entries == 1
    assert (cache.entries / "shared").is_dir()
    second = subprocess.Popen(
        [
            sys.executable,
            "-c",
            _HOLD_CACHE_LEASE,
            str(cache_root),
            "shared",
            str(second_ready),
            str(release),
        ],
        text=True,
        stderr=subprocess.PIPE,
    )
    try:
        _wait_for_file(second_ready, second)
    finally:
        release.touch()
    assert first.wait(timeout=5) == 0
    assert second.wait(timeout=5) == 0


def test_concurrent_processes_build_one_entry(tmp_path) -> None:
    cache_root = tmp_path / "cache"
    DatasetCache(cache_root)
    builders = tmp_path / "builders"
    builder_ready = tmp_path / "builder-ready"
    release = tmp_path / "release-builder"

    def start() -> subprocess.Popen:
        return subprocess.Popen(
            [
                sys.executable,
                "-c",
                _BUILD_CACHE_ENTRY,
                str(cache_root),
                "shared",
                str(builders),
                str(builder_ready),
                str(release),
            ],
            text=True,
            stderr=subprocess.PIPE,
        )

    first = start()
    _wait_for_file(builder_ready, first)
    second = start()
    try:
        time.sleep(0.2)
        assert second.poll() is None
    finally:
        release.touch()
    assert first.wait(timeout=5) == 0
    assert second.wait(timeout=5) == 0
    assert builders.read_text().splitlines() == ["build"]
    assert (cache_root / "entries" / "shared" / "complete").is_file()


def test_disabled_cache_uses_and_removes_run_temporary_directory(tmp_path) -> None:
    cache = DatasetCache(tmp_path / "cache")
    temporary_root = tmp_path / "run"
    lease = cache.acquire("disabled", enabled=False, temporary_root=temporary_root)
    _write_part(lease.directory, [1])
    directory = lease.directory

    lease.close()

    assert not directory.exists()
    assert not any(cache.entries.iterdir())
