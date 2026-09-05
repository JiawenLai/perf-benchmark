from operator import setitem
from typing import cast
import asyncio
from dataclasses import replace
import sqlite3

import pytest

from perf_benchmark.core.models import Run, Session, Trial, TurnMeasurements
from perf_benchmark.pipeline.contracts import ResultCursor
from perf_benchmark.pipeline.contracts.results import ComputedResultBatch, ComputedTurnResult
from perf_benchmark.pipeline.saver import SaverRuntime
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, SQLiteSaver


async def test_incremental_commit_identity_idempotence_and_conflict(tmp_path, stage_context):
    run = Run(id="run", name="changes")
    path = tmp_path / "result.db"
    sink = await SaverRuntime.create(SQLiteSaver({"path": str(path)}), run, stage_context("saver", run=run))
    trial = Trial(id="trial", run_id=run.id)
    session = Session(id="session", trial_id=trial.id, turns=[])
    await sink.write_trial(trial)
    await sink.write_session(session)
    await sink.flush()
    reader = await asyncio.to_thread(SQLiteResultReader, path)
    first = await asyncio.to_thread(reader.read_changes)
    with pytest.raises(ValueError, match="another database"):
        await asyncio.to_thread(reader.read_changes, ResultCursor("wrong", first.cursor.sequence))
    with pytest.raises(ValueError):
        await asyncio.to_thread(reader.read_changes, replace(first.cursor, sequence=100000))
    with pytest.raises(TypeError):
        setitem(cast(dict, first.changes[0].values), "status", "failed")

    def rollback():
        with sqlite3.connect(path) as db:
            db.execute("UPDATE sessions SET status='running' WHERE session_id='session'")
            db.rollback()

    await asyncio.to_thread(rollback)
    assert not (await asyncio.to_thread(reader.read_changes, first.cursor)).changes
    turn = ComputedTurnResult(
        "turn", session.id, 0, "succeeded", None, None, None, None, None, None,
        {}, TurnMeasurements(), {}, {},
    )
    batch = ComputedResultBatch((turn,), ())
    sink.write_results(batch)
    await sink.flush()
    page = await asyncio.to_thread(reader.read_changes, first.cursor, 1)
    assert len(page.changes) == 1
    assert page.changes[0].kind == "turns"
    assert page.changes[0].values["trial_id"] == trial.id
    sink.write_results(batch)
    await sink.flush()
    assert not (await asyncio.to_thread(reader.read_changes, page.cursor)).changes
    sink.write_results(ComputedResultBatch((replace(turn, status="failed"),), ()))
    with pytest.raises(sqlite3.IntegrityError, match="conflicting terminal"):
        await sink.flush()
    with pytest.raises(sqlite3.IntegrityError):
        await sink.close()
    assert not (await asyncio.to_thread(reader.read_changes, page.cursor)).changes


async def test_short_pages_release_snapshot_and_observe_new_state(tmp_path, stage_context):
    run = Run(id="run", name="pages")
    path = tmp_path / "pages.db"
    sink = await SaverRuntime.create(SQLiteSaver({"path": str(path)}), run, stage_context("saver", run=run))
    try:
        reader = await asyncio.to_thread(SQLiteResultReader, path)
        initial = await asyncio.to_thread(reader.read_changes, None, 1)
        trial = Trial(id="trial", run_id=run.id)
        await sink.write_trial(trial)
        await sink.flush()
        trial.start()
        await sink.write_trial(trial)
        await sink.flush()
        cursor, changes = initial.cursor, []
        while True:
            page = await asyncio.to_thread(reader.read_changes, cursor, 1)
            changes.extend(page.changes)
            cursor = page.cursor
            if cursor.sequence == page.high_watermark:
                break
        assert [c.sequence for c in changes] == sorted({c.sequence for c in changes})
        assert [c for c in changes if c.kind == "trials"][-1].values["status"] == "running"
        # A long-lived Reader does not retain a snapshot between pages.
        def checkpoint():
            with sqlite3.connect(path) as db:
                return db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        assert (await asyncio.to_thread(checkpoint))[0] == 0
        assert not (await asyncio.to_thread(reader.read_changes, cursor)).changes
    finally:
        await sink.close()
