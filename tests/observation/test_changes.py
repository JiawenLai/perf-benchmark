from tests.result_records import frozen_record

from perf_benchmark.pipeline.results.saver import SaverRuntime
import asyncio
from dataclasses import FrozenInstanceError, replace
import sqlite3

import pytest

from perf_benchmark.core.models import Run, Session, Trial, TurnMeasurements
from perf_benchmark.pipeline.contracts import ResultCursor
from perf_benchmark.pipeline.contracts.results import (
    ComputedResultBatch,
    TurnResultRecord,
    TrialResultRecord,
)
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, SQLiteSaver


async def test_incremental_reader_preserves_absent_trial_comparison(tmp_path, stage_context):
    from perf_benchmark.pipeline.contracts.facts import (
        LoadProfile, RepetitionPlan, ResourceLimits, TrialFact, TrialSchedulingFact,
    )
    from perf_benchmark.pipeline.contracts.results import TrialFactRecord

    run = Run(id="run", name="no-comparison")
    path = tmp_path / "result.db"
    sink = await SaverRuntime.create(SQLiteSaver({"path": str(path)}), run, stage_context("saver", run=run))
    try:
        trial = Trial(id="trial", run_id=run.id)
        trial.start()
        trial.finish()
        fact = TrialFact(trial.id, trial.status, LoadProfile("single-turn-closed-loop"),
                         ResourceLimits(1, 1, 1), None, RepetitionPlan(), TrialSchedulingFact())
        await sink.write_trial(trial, fact)
        await sink.flush()
        reader = await asyncio.to_thread(SQLiteResultReader, path)
        page = await asyncio.to_thread(reader.read_changes)
        records = [change.record for change in page.changes if isinstance(change.record, TrialFactRecord)]
        assert records == [TrialFactRecord(fact)]
    finally:
        await sink.close()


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
    with pytest.raises(FrozenInstanceError):
        setattr(first.changes[0].record, "status", "failed")

    def rollback():
        with sqlite3.connect(path) as db:
            db.execute("UPDATE sessions SET status='running' WHERE session_id='session'")
            db.rollback()

    await asyncio.to_thread(rollback)
    assert not (await asyncio.to_thread(reader.read_changes, first.cursor)).changes
    turn = frozen_record(TurnResultRecord,
        id="turn", session_id=session.id, ordinal=0, status="succeeded", started_at=None, finished_at=None, error=None, estimated_input_tokens=None, reference_output_tokens=None, requested_output_tokens=None,
        usage={}, measurements=TurnMeasurements(), metrics={}, metadata={},
    )
    batch = ComputedResultBatch((turn,), ())
    sink.write_results(batch)
    await sink.flush()
    page = await asyncio.to_thread(reader.read_changes, first.cursor, 1)
    assert len(page.changes) == 1
    assert isinstance(page.changes[0].record, TurnResultRecord)
    assert page.changes[0].trial_id == trial.id
    assert page.changes[0].version == page.changes[0].sequence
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
        assert [c.record for c in changes if isinstance(c.record, TrialResultRecord)][-1].status == "running"
        trial_changes = [c for c in changes if isinstance(c.record, TrialResultRecord)]
        assert len(trial_changes) == 2
        assert all(c.version == trial_changes[-1].sequence for c in trial_changes)
        # A long-lived Reader does not retain a snapshot between pages.
        def checkpoint():
            with sqlite3.connect(path) as db:
                return db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        assert (await asyncio.to_thread(checkpoint))[0] == 0
        assert not (await asyncio.to_thread(reader.read_changes, cursor)).changes
    finally:
        await sink.close()


async def test_large_pages_batch_keys_with_limited_sql_parameters(tmp_path, stage_context, monkeypatch):
    run = Run(id="run", name="batch-reader")
    path = tmp_path / "batch.db"
    sink = await SaverRuntime.create(SQLiteSaver({"path": str(path)}), run, stage_context("saver", run=run))
    try:
        trial = Trial(id="trial", run_id=run.id)
        session = Session(id="session", trial_id=trial.id, turns=[])
        await sink.write_trial(trial)
        await sink.write_session(session)
        await sink.flush()
        reader = await asyncio.to_thread(SQLiteResultReader, path)
        initial = await asyncio.to_thread(reader.read_changes)
        for offset in range(0, 1200, 100):
            turns = tuple(frozen_record(TurnResultRecord,
                id=f"turn-{i}", session_id=session.id, ordinal=i, status="succeeded", started_at=None, finished_at=None, error=None, estimated_input_tokens=None, reference_output_tokens=None, requested_output_tokens=None,
                usage={}, measurements=TurnMeasurements(), metrics={}, metadata={},
            ) for i in range(offset, offset + 100))
            sink.write_results(ComputedResultBatch(turns, ()))
        await sink.flush()
        statements = []
        connect = sqlite3.connect

        def limited(*args, **kwargs):
            db = connect(*args, **kwargs)
            db.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 999)
            db.set_trace_callback(statements.append)
            return db

        monkeypatch.setattr(sqlite3, "connect", limited)
        page = await asyncio.to_thread(reader.read_changes, initial.cursor, 5000)
        assert len(page.changes) == 1200
        assert [c.record.ordinal for c in page.changes if isinstance(c.record, TurnResultRecord)] == list(range(1200))
        assert all(c.trial_id == trial.id for c in page.changes)
        assert len(statements) < 20
        assert not any("PRAGMA table_info" in sql for sql in statements)
    finally:
        await sink.close()
