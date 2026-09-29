"""Compact persistence must preserve public Reader facts and idempotence."""
import asyncio
import json
import sqlite3
from dataclasses import asdict, replace
from types import MappingProxyType
import pytest

from perf_benchmark.core.models import Run, Session, Trial, TurnMeasurements
from perf_benchmark.pipeline.contracts.results import (
    AttemptResultRecord, ComputedResultBatch, SessionResultRecord, TurnResultRecord,
)
from perf_benchmark.pipeline.results.saver import SaverRuntime
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, SQLiteSaver
from tests.result_records import frozen_record


@pytest.mark.parametrize('value', ['{}', '["s", "available"]', '["s", "available", null, null, {}, null, 1]'])
def test_invalid_metric_layout_is_rejected(value):
    from perf_benchmark.plugins.saver.sqlite import _decode_metrics
    with pytest.raises(ValueError, match='scalar metric layout'):
        _decode_metrics('{"e2e":' + value + '}')


async def test_compact_metrics_preserve_reader_and_incremental_facts(tmp_path, stage_context):
    path = tmp_path / 'compact.db'
    run = Run(id='run', name='compact')
    trial = Trial(id='trial', run_id=run.id)
    session = Session(id='session', trial_id=trial.id, turns=[])
    metrics = {
        'e2e': dict(unit='s', availability='available', unavailable_reason=None,
                    source='client', statistics={'value': .125, 'min': 0}, formula_version='custom-v2'),
        'itl': dict(unit='ms', availability='unavailable', unavailable_reason='non_streaming_response',
                    source=None, statistics={'value': None}, formula_version=None),
    }
    turn = frozen_record(TurnResultRecord, id='turn', session_id=session.id, ordinal=0,
        status='succeeded', started_at=None, finished_at=None, error=None,
        estimated_input_tokens=None, reference_output_tokens=None, requested_output_tokens=None,
        usage={}, measurements=asdict(TurnMeasurements()), metrics=metrics, metadata={})
    attempt = frozen_record(AttemptResultRecord, turn_id=turn.id, session_id=session.id, attempt=1,
        status='succeeded', error=None, error_origin=None, measurements={}, usage={}, metrics=metrics,
        scenario_passed=False, trigger_ns=None, decision_ns=None, applied_ns=None, plan={})
    final_session = frozen_record(SessionResultRecord, id=session.id, trial_id=trial.id, ordinal=0,
        status='succeeded', started_at=None, finished_at=None, error=None, measurements={},
        metrics=metrics, metadata={}, turn_count=1)
    batch = ComputedResultBatch((turn,), (final_session,), (attempt,))
    sink = await SaverRuntime.create(SQLiteSaver({'path': str(path)}), run, stage_context('saver', run=run))
    try:
        await sink.write_trial(trial)
        await sink.write_session(session)
        sink.write_results(batch)
        await sink.flush()
        reader = await asyncio.to_thread(SQLiteResultReader, path)
        rows = await asyncio.to_thread(reader.turn_records, run.id)
        assert rows[0]['metrics'] == metrics
        page = await asyncio.to_thread(reader.request_page, run.id)
        assert page['items'][0]['metrics'] == metrics
        attempt_rows = await asyncio.to_thread(reader.attempt_records, run.id)
        assert attempt_rows[0]['metrics'] == metrics
        assert attempt_rows[0]['scenario_passed'] == 0
        page = await asyncio.to_thread(reader.request_page, run.id, scope='attempt')
        assert page['items'][0]['metrics'] == metrics
        changes = await asyncio.to_thread(reader.read_changes)
        persisted = [c.record for c in changes.changes if isinstance(c.record, TurnResultRecord)]
        assert persisted == [turn]
        assert [c.record for c in changes.changes if isinstance(c.record, AttemptResultRecord)] == [attempt]
        sessions = [c.record for c in changes.changes if isinstance(c.record, SessionResultRecord)]
        assert sessions and all(value == final_session for value in sessions)
        reordered = replace(turn, metrics=MappingProxyType({
            name: replace(metric, statistics=dict(reversed(tuple(metric.statistics.items()))))
            for name, metric in reversed(tuple(turn.metrics.items()))
        }))
        sink.write_results(replace(batch, turns=(reordered,)))
        await sink.flush()
        assert not (await asyncio.to_thread(reader.read_changes, changes.cursor)).changes
        def stored():
            with sqlite3.connect(path) as db:
                assert db.execute('PRAGMA page_size').fetchone()[0] == 8192
                return db.execute('SELECT metrics_json FROM turns').fetchone()[0]
        encoded = await asyncio.to_thread(stored)
        assert len(encoded) < len(json.dumps(metrics, separators=(',', ':'))) * .65
        assert json.loads(encoded)['e2e'] == ['s', 'available', None, 'client', {'min': 0, 'value': .125}, 'custom-v2']
    finally:
        await sink.close()
