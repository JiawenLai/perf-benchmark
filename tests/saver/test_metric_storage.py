"""Compact persistence must preserve public Reader facts and idempotence."""
import asyncio
import json
import sqlite3
from dataclasses import asdict, replace
from types import MappingProxyType
import pytest

from perf_benchmark.core.models import MetricWindowMeasurement, Run, Session, Trial, TurnMeasurements
from perf_benchmark.pipeline.contracts.results import (
    AttemptResultRecord, ComputedResultBatch, MetricPoint, MetricSeries, SessionResultRecord, TurnResultRecord,
)
from perf_benchmark.pipeline.results.saver import SaverRuntime
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, SQLiteSaver
from perf_benchmark.plugins.saver.sqlite.archive import archive_path
from perf_benchmark.plugins.saver.sqlite import archive
from perf_benchmark.plugins.saver.sqlite.parquet_reader import SummaryReader
from tests.result_records import frozen_record


@pytest.fixture(autouse=True)
def private_sealing_root(tmp_path, monkeypatch):
    root = tmp_path / 'sealing-coordination'
    root.mkdir()
    monkeypatch.setattr(archive, '_sealing_root', lambda: root)


async def test_series_statistic_filters_before_paging_in_sqlite_and_parquet(tmp_path, stage_context):
    path = tmp_path / 'timeline.db'
    run = Run(id='run', name='timeline')
    trial = Trial(id='trial', run_id=run.id)
    sink = await SaverRuntime.create(SQLiteSaver({'path': str(path)}), run, stage_context('saver', run=run))
    try:
        await sink.write_trial(trial)
        name = 'timeline:0'
        window = MetricWindowMeasurement(name, 0, 10_000_000_000, 10, 'available', None)
        point = MetricPoint('trial', trial.id, name, 'decode_throughput', 'am', 55., 'tok/s',
                            'fixture', 'available', None, 'server_usage')
        hm = replace(point, statistic='hm', value=200 / 11)
        sink.write_results(ComputedResultBatch(series=(MetricSeries(trial.id, window, (point, hm)),)))
        run.status = 'succeeded'
        await sink.finalize(run)
    finally:
        await sink.close()

    def query():
        sqlite, parquet = SQLiteResultReader(path), SummaryReader(archive_path(path))
        args = dict(trial_id=trial.id, metric='decode_throughput', start_ns=0, end_ns=10_000_000_000, limit=1)
        selected = sqlite.metric_series(run.id, **args, statistics=('hm',))
        assert selected == parquet.metric_series(run.id, **args, statistics={'hm'})
        assert selected['total'] == 1
        assert [(row['statistic'], row['value']) for row in selected['items']] == [('hm', 200 / 11)]
        for reader in (sqlite, parquet):
            assert reader.metric_series(run.id, **args)['total'] == 2
            assert reader.metric_series(run.id, **args, statistics=()) == {'items': (), 'total': 0}
            assert reader.metric_series(run.id, **args, statistics=('absent',)) == {'items': (), 'total': 0}
            after = {**args, 'start_ns': args['end_ns'], 'end_ns': 2 * args['end_ns']}
            assert reader.metric_series(run.id, **after) == {'items': (), 'total': 0}
            with pytest.raises(ValueError, match='limit'):
                reader.metric_series(run.id, **{**args, 'limit': 80_001})

    await asyncio.to_thread(query)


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
        rows = await asyncio.to_thread(lambda: tuple(reader.iter_turn_records(run.id)))
        assert rows[0]['metrics'] == metrics
        page = await asyncio.to_thread(reader.request_page, run.id)
        assert page['items'][0]['metrics'] == metrics
        attempt_rows = await asyncio.to_thread(lambda: tuple(reader.iter_attempt_records(run.id)))
        assert attempt_rows[0]['metrics'] == metrics
        assert attempt_rows[0]['scenario_passed'] == 0
        page = await asyncio.to_thread(reader.request_page, run.id, scope='attempt')
        assert page['items'][0]['metrics'] == metrics
        changes = await asyncio.to_thread(reader.read_updates)
        persisted = [c.record for c in changes.updates if isinstance(c.record, TurnResultRecord)]
        assert persisted == [turn]
        assert [c.record for c in changes.updates if isinstance(c.record, AttemptResultRecord)] == [attempt]
        sessions = [c.record for c in changes.updates if isinstance(c.record, SessionResultRecord)]
        assert sessions and all(value == final_session for value in sessions)
        reordered = replace(turn, metrics=MappingProxyType({
            name: replace(metric, statistics=dict(reversed(tuple(metric.statistics.items()))))
            for name, metric in reversed(tuple(turn.metrics.items()))
        }))
        sink.write_results(replace(batch, turns=(reordered,)))
        await sink.flush()
        assert not (await asyncio.to_thread(reader.read_updates, changes.cursor)).updates
        def stored():
            with sqlite3.connect(path) as db:
                assert db.execute('PRAGMA page_size').fetchone()[0] == 8192
                return db.execute('SELECT metrics_json FROM turns').fetchone()[0]
        encoded = await asyncio.to_thread(stored)
        assert len(encoded) < len(json.dumps(metrics, separators=(',', ':'))) * .65
        assert isinstance(json.loads(encoded), list)
    finally:
        await sink.close()
