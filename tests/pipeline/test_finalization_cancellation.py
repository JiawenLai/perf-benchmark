import asyncio
from threading import Event, current_thread
from typing import cast

import pytest

from perf_benchmark.core.errors import ResultArchiveError
from perf_benchmark.pipeline.contracts.executor import ExecutorPlugin
from perf_benchmark.pipeline.registry import StageRegistry
from perf_benchmark.plugins.metrics.standard import StandardMetrics
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, SQLiteSaver
from perf_benchmark.plugins.saver.sqlite.parquet_reader import ArchiveReader
from perf_benchmark.runtime.cancellation import CancellationToken
from tests.pipeline.test_resources import pipeline_resources


@pytest.mark.usefixtures("private_sealing_root")
async def test_late_close_cancellation_preserves_cancelled_sqlite_and_archive(
    tmp_path, monkeypatch
):
    coordinator, config, closed, _ = pipeline_resources()
    executor = cast(ExecutorPlugin, coordinator.registry.bind("executor", "test", {}).plugin)
    cancellation = CancellationToken()
    attempt_started, close_started = asyncio.Event(), asyncio.Event()
    allow_close = Event()
    loop = asyncio.get_running_loop()
    owner_threads = {}
    executed, released, finalized = [], [], []
    database = tmp_path / "cancelled.sqlite"

    class SlowExecutor:
        def __init__(self, settings):
            pass

        async def create_runtime(self, trial, ctx):
            runtime = await executor.create_runtime(trial, ctx)
            release_attempt = runtime.release
            close_session = runtime.close_session

            async def execute(prepared, signal):
                executed.append(id(prepared))
                attempt_started.set()
                await asyncio.Future()
                raise AssertionError("the attempt must be cancelled")

            async def release(prepared):
                released.append(id(prepared))
                closed["release"] += 1
                await release_attempt(prepared)

            async def finish_session(session_id):
                closed["session"] += 1
                await close_session(session_id)

            monkeypatch.setattr(runtime, "execute_attempt", execute)
            monkeypatch.setattr(runtime, "release", release)
            monkeypatch.setattr(runtime, "close_session", finish_session)
            return runtime

    class CountingMetrics(StandardMetrics):
        def create_backend(self, *, seed):
            backend = super().create_backend(seed=seed)
            open_backend, close_backend = backend.open, backend.close
            release_trial = backend.release_trial

            def open_metrics():
                owner_threads["metrics"] = current_thread()
                open_backend()

            def close_metrics():
                assert current_thread() is owner_threads["metrics"]
                closed["metrics"] += 1
                close_backend()

            def finish_trial(trial_id):
                closed["collector"] += 1
                release_trial(trial_id)

            monkeypatch.setattr(backend, "open", open_metrics)
            monkeypatch.setattr(backend, "close", close_metrics)
            monkeypatch.setattr(backend, "release_trial", finish_trial)
            return backend

    class GatedSQLiteSaver(SQLiteSaver):
        def create_backend(self, run, ctx):
            backend = super().create_backend(run, ctx)
            open_backend, close_backend = backend.open, backend.close
            finalize_backend = backend.finalize

            def open_saver():
                owner_threads["saver"] = current_thread()
                open_backend()

            def finalize_saver(record):
                finalized.append(record)
                return finalize_backend(record)

            def close_saver():
                assert current_thread() is owner_threads["saver"]
                closed["saver"] += 1
                loop.call_soon_threadsafe(close_started.set)
                try:
                    assert allow_close.wait(5), "the test did not release Saver.close"
                finally:
                    close_backend()

            monkeypatch.setattr(backend, "open", open_saver)
            monkeypatch.setattr(backend, "finalize", finalize_saver)
            monkeypatch.setattr(backend, "close", close_saver)
            return backend

    for stage, factory in (
        ("executor", SlowExecutor),
        ("metrics", CountingMetrics),
        ("saver", GatedSQLiteSaver),
    ):
        coordinator.registry.register(
            stage=stage,
            name="test",
            description="finalization cancellation regression",
            settings_parser=lambda value: value,
            replace=True,
        )(factory)
    config["pipeline"]["saver"]["settings"] = {"path": str(database)}

    tasks_before = asyncio.all_tasks()
    running = asyncio.create_task(
        coordinator.execute(config, base_dir=tmp_path, cancellation=cancellation)
    )
    try:
        async with asyncio.timeout(10):
            await attempt_started.wait()
            cancellation.cancel("stop the admitted request")
            await close_started.wait()
            assert len(finalized) == 1
            assert finalized[0].status == "cancelled"
            assert finalized[0].finished_at is not None
            running.cancel()
            await asyncio.sleep(0)
            assert not running.done()
            allow_close.set()
            run = await running
    finally:
        allow_close.set()
        if not running.done():
            running.cancel()
        await asyncio.gather(running, return_exceptions=True)

    assert run.status == "cancelled"
    assert run.finished_at == finalized[0].finished_at
    assert len(finalized) == 1
    assert executed == released and len(released) == 1
    assert closed == {
        "source": 1,
        "runtime": 1,
        "collector": 1,
        "metrics": 1,
        "saver": 1,
        "release": 1,
        "session": 1,
    }
    assert run.event_counts["run.cancelled"] == 1
    assert not run.event_counts.get("run.failed", 0)
    assert not run.event_counts.get("run.completed", 0)
    for stage in StageRegistry.STAGES:
        assert sum(
            run.event_counts.get(f"{stage}.{state}", 0)
            for state in ("completed", "failed", "cancelled")
        ) == 1
    assert set(owner_threads) == {"metrics", "saver"}
    assert all(not thread.is_alive() for thread in owner_threads.values())
    assert not asyncio.all_tasks().difference(tasks_before)

    def verify_results():
        sqlite = SQLiteResultReader(database)
        archived = SQLiteSaver.open_reader(str(database))
        assert isinstance(archived, ArchiveReader)
        snapshots = []
        for reader in (sqlite, archived):
            assert reader.run_ids() == (run.id,)
            saved = reader.run_record(run.id)
            assert saved.status == "cancelled"
            assert saved.finished_at == run.finished_at
            trials = reader.trials(run.id)
            assert len(trials) == 1
            assert trials[0]["status"] == "cancelled"
            assert trials[0]["finished_at"] is not None
            attempts = tuple(reader.iter_attempt_records(run.id))
            turns = tuple(reader.iter_turn_records(run.id))
            assert len(attempts) == len(turns) == 1
            assert attempts[0]["status"] == turns[0]["status"] == "cancelled"
            snapshots.append((saved, trials, attempts, turns))
        assert snapshots[0] == snapshots[1]

    await asyncio.to_thread(verify_results)
    assert not asyncio.all_tasks().difference(tasks_before)


async def test_archive_close_failure_keeps_original_error_without_refinalizing(
    tmp_path, monkeypatch
):
    coordinator, config, closed, saved = pipeline_resources()
    saver = coordinator.registry.bind("saver", "test", {}).plugin
    create_backend = saver.create_backend
    failure = ResultArchiveError("archive delivery failed after SQLite close")

    def failing_backend(run, ctx):
        backend = create_backend(run, ctx)
        close_backend = backend.close

        def close():
            close_backend()
            raise failure

        monkeypatch.setattr(backend, "close", close)
        return backend

    monkeypatch.setattr(saver, "create_backend", failing_backend)
    coordinator.registry.register(
        stage="saver",
        name="test",
        description="archive close error regression",
        settings_parser=lambda value: value,
        replace=True,
    )(lambda settings: saver)

    with pytest.raises(ResultArchiveError) as retained:
        await coordinator.execute(config, base_dir=tmp_path)

    assert retained.value is failure
    assert saved == ["succeeded"]
    assert closed == {"source": 1, "runtime": 1, "collector": 1, "metrics": 1, "saver": 1}
