"""Storage failure and WAL pressure over the formal SQLite Saver path."""

import asyncio
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace

import pytest

from perf_benchmark.core.models import Run, Trial
from perf_benchmark.pipeline.contracts.results import MetricPoint
from perf_benchmark.pipeline.results.saver import SaverRuntime
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, SQLiteSaver


@pytest.fixture
async def persisted_result(tmp_path, stage_context):
    path = tmp_path / "results.db"
    run = Run(id="run", name="storage limits", status="running")
    trial = Trial(id="trial", run_id=run.id)
    context = stage_context("saver", run=run)
    saver = await SaverRuntime.create(SQLiteSaver({"path": str(path)}), run, context)
    point = MetricPoint(
        "trial", trial.id, "overall", "ttft", "p99", .125, "s",
        "fixture", "available", None, "transport",
    )
    try:
        await saver.write_trial(trial)
        await saver.write_metric_points((point,))
        yield path, run, trial, context, saver, point
    finally:
        await saver.close()


def _truncate_checkpoint(path):
    # A reader holding an old snapshot should return BUSY immediately.
    with closing(sqlite3.connect(path, timeout=0)) as connection:
        return connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()


def _open_snapshot(path):
    connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    connection.execute("BEGIN")
    return connection


def _snapshot_point(connection, run_id, trial_id):
    revision = connection.execute("SELECT revision FROM result_state WHERE id=1").fetchone()[0]
    value = connection.execute(
        "SELECT value FROM metric_points WHERE run_id=? AND scope='trial' AND scope_id=? "
        "AND window='overall' AND metric='ttft' AND statistic='p99'",
        (run_id, trial_id),
    ).fetchone()[0]
    return revision, value


async def test_long_read_pins_old_point_and_checkpoint_until_snapshot_released(persisted_result):
    path, run, trial, _, saver, point = persisted_result
    wal = path.with_name(path.name + "-wal")
    assert await asyncio.to_thread(_truncate_checkpoint, path) == (0, 0, 0)
    wal_bytes = [wal.stat().st_size]
    loop = asyncio.get_running_loop()
    with ThreadPoolExecutor(max_workers=1) as thread:
        snapshot = await loop.run_in_executor(thread, _open_snapshot, path)
        try:
            initial = await loop.run_in_executor(thread, _snapshot_point, snapshot, run.id, trial.id)
            assert initial[1] == point.value
            values = (.25, .375, .5, .625)
            for value in values:
                await saver.write_metric_points((replace(point, value=value),))
                wal_bytes.append(wal.stat().st_size)
            assert all(later > earlier for earlier, later in zip(wal_bytes, wal_bytes[1:]))

            reader = await asyncio.to_thread(SQLiteResultReader, path)
            current = await asyncio.to_thread(
                reader.metric_points, run.id, scope="trial", scope_id=trial.id, window="overall",
            )
            assert current["ttft"]["statistics"]["p99"] == values[-1]
            assert (await asyncio.to_thread(reader.read_updates)).commit_revision == initial[0] + len(values)
            assert await loop.run_in_executor(thread, _snapshot_point, snapshot, run.id, trial.id) == initial
            busy, frames, copied = await asyncio.to_thread(_truncate_checkpoint, path)
            assert busy == 1 and 0 <= copied < frames
            assert wal.stat().st_size == wal_bytes[-1]
        finally:
            await loop.run_in_executor(thread, snapshot.close)

    assert await asyncio.to_thread(_truncate_checkpoint, path) == (0, 0, 0)
    assert wal.stat().st_size == 0
    assert await asyncio.to_thread(
        reader.metric_points, run.id, scope="trial", scope_id=trial.id, window="overall",
    ) == current


async def test_sqlite_full_fails_saver_and_preserves_last_committed_result(persisted_result):
    path, run, trial, context, saver, point = persisted_result
    reader = await asyncio.to_thread(SQLiteResultReader, path)
    baseline = await asyncio.to_thread(reader.read_updates)
    committed = await asyncio.to_thread(
        reader.metric_points, run.id, scope="trial", scope_id=trial.id, window="overall",
    )
    assert committed["ttft"]["statistics"]["p99"] == point.value

    def limit_file_growth():
        # max_page_count is connection-local. Run this on the owner thread.
        connection = saver.backend.connection
        page_count = connection.execute("PRAGMA page_count").fetchone()[0]
        page_size = connection.execute("PRAGMA page_size").fetchone()[0]
        free_pages = connection.execute("PRAGMA freelist_count").fetchone()[0]
        cap = connection.execute(f"PRAGMA max_page_count={page_count}").fetchone()[0]
        assert cap == page_count
        return page_size * (free_pages + 3)

    value_bytes = await saver.writer.call(limit_file_growth)
    chunk_bytes = 2048  # Each fact string fits the normal encoding contract.
    chunks = ("x" * chunk_bytes,) * ((value_bytes + chunk_bytes - 1) // chunk_bytes)
    await saver.write_run_measurement("requires_more_pages", chunks)
    with pytest.raises(sqlite3.OperationalError) as flush_error:
        await saver.flush()
    with pytest.raises(sqlite3.OperationalError) as close_error:
        await saver.close()
    assert flush_error.value.sqlite_errorcode == close_error.value.sqlite_errorcode == sqlite3.SQLITE_FULL
    assert context.cancellation.is_cancelled()
    assert context.cancellation.reason.startswith("background writer failed")

    # Both the failed fact and its attempted revision allocation must roll back.
    assert (await asyncio.to_thread(reader.read_updates)) == baseline
    assert await asyncio.to_thread(
        reader.metric_points, run.id, scope="trial", scope_id=trial.id, window="overall",
    ) == committed
    measurements = await asyncio.to_thread(reader.measurements, run.id, scope="run", scope_id=run.id)
    assert "requires_more_pages" not in measurements
