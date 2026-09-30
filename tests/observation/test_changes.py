from tests.result_records import frozen_record

from perf_benchmark.pipeline.results.saver import SaverRuntime
import asyncio
from dataclasses import FrozenInstanceError, replace
import sqlite3

import pytest

from perf_benchmark.core.models import Run, Session, Trial, TurnMeasurements
from perf_benchmark.pipeline.contracts import ResultUpdateCursor
from perf_benchmark.pipeline.contracts.results import (
    ComputedResultBatch,
    TurnResultRecord, SessionResultRecord,
    TrialResultRecord,
)
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, SQLiteSaver


async def test_open_allocates_run_revision_from_database_watermark(tmp_path, stage_context):
    from perf_benchmark.plugins.saver.sqlite.schema import ResultDatabase

    path = tmp_path / "result.db"
    ResultDatabase(path)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE result_state SET revision=7 WHERE id=1")
    run = Run(id="run", name="existing watermark")
    sink = await SaverRuntime.create(SQLiteSaver({"path": str(path)}), run, stage_context("saver", run=run))
    try:
        page = await asyncio.to_thread(SQLiteResultReader(path).read_updates)
        assert page.commit_revision == 8
        assert [update.revision for update in page.updates] == [8]
    finally:
        await sink.close()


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
        page = await asyncio.to_thread(reader.read_updates)
        records = [change.record for change in page.updates if isinstance(change.record, TrialFactRecord)]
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
    first = await asyncio.to_thread(reader.read_updates)
    with pytest.raises(ValueError, match="another database"):
        await asyncio.to_thread(reader.read_updates, ResultUpdateCursor("wrong", first.cursor.revision))
    with pytest.raises(ValueError):
        await asyncio.to_thread(reader.read_updates, replace(first.cursor, revision=100000))
    with pytest.raises(FrozenInstanceError):
        setattr(first.updates[0].record, "status", "failed")

    def rollback():
        with sqlite3.connect(path) as db:
            db.execute("UPDATE sessions SET status='running' WHERE session_id='session'")
            db.rollback()

    await asyncio.to_thread(rollback)
    assert not (await asyncio.to_thread(reader.read_updates, first.cursor)).updates
    turn = frozen_record(TurnResultRecord,
        id="turn", session_id=session.id, ordinal=0, status="succeeded", started_at=None, finished_at=None, error=None, estimated_input_tokens=None, reference_output_tokens=None, requested_output_tokens=None,
        usage={}, measurements=TurnMeasurements(), metrics={}, metadata={},
    )
    batch = ComputedResultBatch((turn,), ())
    sink.write_results(batch)
    await sink.flush()
    page = await asyncio.to_thread(reader.read_updates, first.cursor, 1)
    assert len(page.updates) == 1
    assert isinstance(page.updates[0].record, TurnResultRecord)
    assert page.updates[0].trial_id == trial.id
    assert page.updates[0].revision == page.commit_revision
    sink.write_results(batch)
    await sink.flush()
    assert not (await asyncio.to_thread(reader.read_updates, page.cursor)).updates
    sink.write_results(ComputedResultBatch((replace(turn, status="failed"),), ()))
    with pytest.raises(sqlite3.IntegrityError, match="conflicting terminal"):
        await sink.flush()
    with pytest.raises(sqlite3.IntegrityError):
        await sink.close()
    assert not (await asyncio.to_thread(reader.read_updates, page.cursor)).updates


async def test_short_pages_release_snapshot_and_observe_new_state(tmp_path, stage_context):
    run = Run(id="run", name="pages")
    path = tmp_path / "pages.db"
    sink = await SaverRuntime.create(SQLiteSaver({"path": str(path)}), run, stage_context("saver", run=run))
    try:
        reader = await asyncio.to_thread(SQLiteResultReader, path)
        initial = await asyncio.to_thread(reader.read_updates, None, 1)
        trial = Trial(id="trial", run_id=run.id)
        await sink.write_trial(trial)
        await sink.flush()
        trial.start()
        await sink.write_trial(trial)
        await sink.flush()
        cursor, changes = initial.cursor, []
        while True:
            page = await asyncio.to_thread(reader.read_updates, cursor, 1)
            changes.extend(page.updates)
            cursor = page.cursor
            if page.caught_up:
                break
        assert [(c.revision,c.entity_kind,c.internal_record_id) for c in changes] == sorted({(c.revision,c.entity_kind,c.internal_record_id) for c in changes})
        assert [c.record for c in changes if isinstance(c.record, TrialResultRecord)][-1].status == "running"
        trial_changes = [c for c in changes if isinstance(c.record, TrialResultRecord)]
        assert len(trial_changes) == 1
        assert all(c.revision == trial_changes[-1].revision for c in trial_changes)
        # A long-lived Reader does not retain a snapshot between pages.
        def checkpoint():
            with sqlite3.connect(path) as db:
                return db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        assert (await asyncio.to_thread(checkpoint))[0] == 0
        assert not (await asyncio.to_thread(reader.read_updates, cursor)).updates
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
        initial = await asyncio.to_thread(reader.read_updates)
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
        page = await asyncio.to_thread(reader.read_updates, initial.cursor, 5000)
        assert len(page.updates) == 1200
        assert [c.record.ordinal for c in page.updates if isinstance(c.record, TurnResultRecord)] == list(range(1200))
        assert all(c.trial_id == trial.id for c in page.updates)
        assert len(statements) < 20
        assert not any("PRAGMA table_info" in sql for sql in statements)
    finally:
        await sink.close()


async def test_same_commit_cross_pages_and_updated_row_moves_forward(tmp_path, stage_context):
    run = Run(id="run", name="current rows")
    path = tmp_path / "current.db"
    sink = await SaverRuntime.create(SQLiteSaver({"path": str(path)}), run, stage_context("saver", run=run))
    try:
        trial = Trial(id="trial", run_id=run.id)
        await sink.write_trial(trial)
        for i in range(99):
            await sink.write_session(Session(id=f"s{i}", trial_id=trial.id, turns=[]))
        await sink.flush()
        reader = await asyncio.to_thread(SQLiteResultReader, path)
        page = await asyncio.to_thread(reader.read_updates, None, 7)
        seen = list(page.updates)
        # Already-read mutable identity is subsequently updated. Its new revision
        # must be delivered once even while the older transaction spans pages.
        await sink.write_session(Session(id="s0", trial_id=trial.id, turns=[], status="running"))
        await sink.flush()
        while not page.caught_up:
            page = await asyncio.to_thread(reader.read_updates, page.cursor, 7)
            seen.extend(page.updates)
        session_rows = [change.record for change in seen if isinstance(change.record, SessionResultRecord)]
        assert {row.id for row in session_rows} == {f"s{i}" for i in range(99)}
        assert [row.status for row in session_rows if row.id == 's0'][-1] == 'running'
        assert len({(u.revision,u.entity_kind,u.internal_record_id) for u in seen}) == len(seen)
        assert (await asyncio.to_thread(reader.read_updates, page.cursor)).caught_up
        with sqlite3.connect(path) as db:
            assert not db.execute("SELECT name FROM sqlite_master WHERE name='result_changes'").fetchall()
    finally:
        await sink.close()


async def test_commit_notification_failure_cannot_invalidate_committed_results(tmp_path):
    from perf_benchmark.pipeline.context import SaverContext
    from perf_benchmark.runtime.cancellation import CancellationToken
    def fail(_):
        raise OSError('lost wakeup')
    run = Run(id='run', name='notification')
    path = tmp_path / 'result.db'
    cancellation = CancellationToken()
    sink = await SaverRuntime.create(SQLiteSaver({'path':str(path)}), run, SaverContext(tmp_path,cancellation,fail))
    try:
        await sink.write_trial(Trial(id='trial',run_id='run'))
        await sink.flush()
        assert not cancellation.is_cancelled()
        page = await asyncio.to_thread(SQLiteResultReader(path).read_updates)
        assert any(isinstance(update.record, TrialResultRecord) for update in page.updates)
    finally:
        await sink.close()
