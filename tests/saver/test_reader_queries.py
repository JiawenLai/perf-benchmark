"""Query work bounds and ordering over the real result schema/reader."""
from contextlib import closing
from dataclasses import fields, replace
from datetime import datetime, timezone
import sqlite3

import pytest

from benchmarks.result_storage import prepared_batches
from perf_benchmark.core.models import Run, Trial
from perf_benchmark.pipeline.context import SaverContext
from perf_benchmark.pipeline.contracts.results import AttemptResultRecord, RunRecord, SessionResultRecord, TurnResultRecord
from perf_benchmark.pipeline.results.saver import _snapshot, _trial_records
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, SQLiteSaver
from perf_benchmark.runtime.cancellation import CancellationToken


def store(path, count, trials=1, ties=False, sparse=False, uneven=False, omitted=False, declared_count=None):
    run = Run(id='run', name='query fixture')
    backend = SQLiteSaver({'path': str(path)}).create_backend(_snapshot(RunRecord, run), SaverContext(path.parent, CancellationToken()))
    backend.open()
    try:
        for i in range(trials):
            tag = 'trial-' + str(i)
            trial = Trial(id=tag, run_id=run.id, ordinal=0 if ties else i)
            backend.write_batch(tuple(_trial_records(trial, None)))
            for batch in prepared_batches(count, 'prepared'):
                records = []
                for record in batch:
                    if not isinstance(record, (SessionResultRecord, TurnResultRecord, AttemptResultRecord)):
                        continue
                    if omitted and isinstance(record, TurnResultRecord) and 'turn-17-0' in record.id:
                        continue
                    changes = {f.name: tag + ':' + getattr(record, f.name) for f in fields(record)
                               if f.name in {'id', 'session_id', 'turn_id'} and isinstance(getattr(record, f.name), str)}
                    if hasattr(record, 'trial_id'):
                        changes['trial_id'] = tag
                    if ties and isinstance(record, SessionResultRecord):
                        changes['ordinal'] = record.ordinal // 3
                    if sparse and isinstance(record, SessionResultRecord):
                        changes['ordinal'] = 1000 + 17 * record.ordinal
                    if declared_count is not None and isinstance(record, SessionResultRecord):
                        changes['turn_count'] = declared_count
                    if uneven and not isinstance(record, SessionResultRecord) and record.session_id.endswith('session-17'):
                        changes['session_id'] = tag + ':trial:session-63'
                    if ties and isinstance(record, TurnResultRecord):
                        changes['ordinal'] = int(record.id.split('turn-')[1].split('-')[0]) % 3
                    records.append(replace(record, **changes))
                backend.write_batch(tuple(records))
        backend.finalize(replace(_snapshot(RunRecord, run), status='succeeded',
                                 finished_at=datetime.now(timezone.utc).isoformat()))
    finally:
        backend.close()


def test_default_trials_query_does_not_join_trial_diagnostics(tmp_path):
    class RecordingReader(SQLiteResultReader):
        def _rows(self, query, parameters=()):
            self.queries.append(query)
            return super()._rows(query, parameters)

    path = tmp_path / 'results.db'
    store(path, 0)
    reader = RecordingReader(path)
    reader.queries = []
    assert len(reader.trials('run')) == 1
    assert len(reader.queries) == 1 and 'diagnostics' not in reader.queries[0]
    reader.queries.clear()
    assert len(reader.trials('run', include_diagnostics=True)) == 1
    assert len(reader.queries) == 1 and 'diagnostics' in reader.queries[0]


@pytest.mark.parametrize('offset,budget', [(0, 50), (1024, 100), (2000, 50), (2040, 50)])
def test_pages_do_not_join_all_skipped_sessions(tmp_path, monkeypatch, offset, budget):
    path = tmp_path / 'results.db'
    store(path, 2048)
    reader = SQLiteResultReader(path)
    class BudgetConnection(sqlite3.Connection):
        def execute(self, query, parameters=()):
            self.set_progress_handler(None, 0)
            if query.startswith('SELECT q.id '):
                remaining = budget
                def progress():
                    nonlocal remaining
                    remaining -= 1
                    return remaining <= 0
                # Budget only the LIMIT key selection; exact total is still counted.
                self.set_progress_handler(progress, 100)
            return super().execute(query, parameters)
    original = sqlite3.connect
    monkeypatch.setattr(sqlite3, 'connect', lambda *a, **kw: original(*a, factory=BudgetConnection, **kw))
    page = reader.request_page('run', offset=offset, detail=False)
    assert page['total'] == 2048
    assert len(page['items']) == min(50, 2048 - offset)
    assert page['items'][0]['turn_id'].endswith(f'turn-{offset}-0')


@pytest.mark.parametrize('trials', [1, 2])
@pytest.mark.parametrize('scope', ['turn', 'attempt'])
def test_pages_keep_tied_parent_order_counts_and_filters(tmp_path, trials, scope):
    path = tmp_path / 'results.db'
    store(path, 9, trials=trials, ties=True)
    reader = SQLiteSaver.open_reader(str(path))
    table = 'turns' if scope == 'turn' else 'attempts'
    key = 'q.id' if scope == 'turn' else 'q.turn_key'
    order = 'q.ordinal,k.turn_id' if scope == 'turn' else 'k.turn_id,q.attempt'
    for trial_id in (None, 'trial-0', 'missing'):
        with closing(sqlite3.connect(path)) as db:
            query = (f'SELECT k.turn_id FROM {table} q JOIN turn_keys k ON k.id={key} '
                     'JOIN sessions s ON s.id=k.session_key JOIN trials t ON t.trial_id=s.trial_id WHERE t.run_id=?')
            params = ['run']
            if trial_id is not None:
                query += ' AND t.trial_id=?'
                params.append(trial_id)
            expected = [r[0] for r in db.execute(query + ' ORDER BY t.ordinal,s.ordinal,' + order, params)]
        for offset in (0, 4, len(expected) - 2, 100):
            offset = max(0, offset)
            page = reader.request_page('run', scope=scope, trial_id=trial_id, offset=offset, limit=4)
            assert page['total'] == len(expected)
            assert [r['turn_id'] for r in page['items']] == expected[offset:offset+4]
    assert reader.request_page('missing', scope=scope)['total'] == 0
    assert reader.request_page('run', scope=scope, status='failed')['total'] == 0


@pytest.mark.parametrize('settings', [{}, {'sparse': True}, {'ties': True}, {'uneven': True},
                                     {'omitted': True}, {'declared_count': 999999}])
def test_middle_page_uses_actual_cardinality_and_keeps_exact_order(tmp_path, settings):
    path = tmp_path / 'results.db'
    store(path, 64, **settings)
    with closing(sqlite3.connect(path)) as db:
        expected = [row[0] for row in db.execute(
            'SELECT k.turn_id FROM turns q JOIN turn_keys k ON k.id=q.id '
            'JOIN sessions s ON s.id=k.session_key JOIN trials t ON t.trial_id=s.trial_id '
            'ORDER BY t.ordinal,s.ordinal,q.ordinal,k.turn_id')]
    reader = SQLiteSaver.open_reader(str(path))
    for status in (None, 'succeeded'):
        for offset in (16, 32, 48):
            page = reader.request_page('run', offset=offset, limit=3, status=status)
            assert page['total'] == len(expected)
            assert [row['turn_id'] for row in page['items']] == expected[offset:offset+3]
