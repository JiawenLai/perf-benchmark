"""Physical sharing must preserve independent facts and transactional failure."""
from dataclasses import replace
from pathlib import Path
import sqlite3

import pytest

from benchmarks.result_storage import prepare
from perf_benchmark.core.models import Run, Trial
from perf_benchmark.pipeline.context import SaverContext
from perf_benchmark.pipeline.contracts.results import (
    AttemptResultRecord, RunRecord, SessionResultRecord, TurnResultRecord,
)
from perf_benchmark.pipeline.results.saver import _snapshot, _trial_records
from perf_benchmark.plugins.saver.sqlite import SQLiteSaver, SQLiteResultReader
from perf_benchmark.runtime.cancellation import CancellationToken


@pytest.fixture
def store(tmp_path):
    run = Run(id='run', name='normalized')
    trial = Trial(id='trial')
    run.register_trial(trial)
    backend = SQLiteSaver({'path': str(tmp_path / 'results.db')}).create_backend(
        _snapshot(RunRecord, run), SaverContext(Path(tmp_path), CancellationToken()))
    backend.open()
    backend.write_batch(tuple(_trial_records(trial, None)))
    try:
        yield backend, SQLiteResultReader(backend.path)
    finally:
        backend.close()


def records():
    rows = prepare(2, 'prepared')
    return rows


def latest(reader):
    page = reader.read_updates(limit=500)
    return {(type(c.record), c.key): c.record for c in page.updates}


def test_exact_sharing_metrics_delta_and_independent_status(store):
    backend, reader = store
    rows = records()
    backend.write_batch(rows)
    db = backend.connection
    assert db.execute('SELECT count(*) FROM request_facts').fetchone()[0] == 2
    assert db.execute('SELECT count(*) FROM request_profiles').fetchone()[0] == 1
    assert db.execute('SELECT count(*) FROM attempt_plans').fetchone()[0] == 1
    assert db.execute('SELECT count(*) FROM turns WHERE fact_id=(SELECT fact_id FROM attempts WHERE id=final_attempt_id)').fetchone()[0] == 2
    found = latest(reader)
    for record in rows:
        if isinstance(record, SessionResultRecord) and record.status != 'succeeded':
            continue
        key = (record.turn_id, record.attempt) if isinstance(record, AttemptResultRecord) else (record.id,)
        assert found[type(record), key] == record
    cursor = reader.read_updates().cursor
    backend.write_batch([r for r in rows if not isinstance(r, SessionResultRecord)])
    assert not reader.read_updates(cursor).updates
    assert db.execute('SELECT count(*) FROM request_facts').fetchone()[0] == 2


def test_distinct_turn_fact_metric_removal_and_error_are_not_lost(store):
    backend, reader = store
    rows = records()
    turns = [r for r in rows if isinstance(r, TurnResultRecord)]
    changed = replace(turns[0], status='failed', error='turn differs',
        usage={**turns[0].usage, 'prompt_tokens': 123},
        metrics={k: v for k, v in turns[0].metrics.items() if k != 'ttft'})
    backend.write_batch([changed if r is turns[0] else r for r in rows])
    found = latest(reader)
    assert found[TurnResultRecord, (changed.id,)] == changed
    assert backend.connection.execute('SELECT count(*) FROM request_facts').fetchone()[0] == 3
    attempt = next(r for r in rows if isinstance(r, AttemptResultRecord))
    assert found[AttemptResultRecord, (attempt.turn_id, attempt.attempt)] == attempt


def test_attempt_before_turn_and_turn_before_attempt(store):
    backend, reader = store
    rows = records()
    sessions = [r for r in rows if isinstance(r, SessionResultRecord)]
    attempts = [r for r in rows if isinstance(r, AttemptResultRecord)]
    turns = [r for r in rows if isinstance(r, TurnResultRecord)]
    backend.write_batch(sessions)
    backend.write_batch([attempts[0], turns[1]])
    assert reader.request_page('run', scope='attempt')['total'] == 1
    assert reader.request_page('run')['total'] == 1
    backend.write_batch([turns[0], attempts[1]])
    backend.write_batch(turns)  # Previously committed metric base cannot change.
    found = latest(reader)
    for r in turns:
        assert found[TurnResultRecord, (r.id,)] == r
    assert backend.connection.execute('SELECT count(*) FROM request_facts').fetchone()[0] == 2


def test_dictionary_hash_collision_preserves_distinct_profiles(store, monkeypatch):
    from perf_benchmark.plugins.saver.sqlite import entities
    monkeypatch.setattr(entities, 'digest', lambda value: b'collision')
    backend, reader = store
    rows = records()
    changed = []
    for r in rows:
        if isinstance(r, AttemptResultRecord):
            m = dict(r.measurements)
            m['profile'] = {**m['profile'], 'model': 'different-' + r.turn_id}
            r = replace(r, measurements=m)
        changed.append(r)
    backend.write_batch(changed)
    assert backend.connection.execute('SELECT count(*) FROM request_profiles').fetchone()[0] == 3
    assert {r['measurements']['profile']['model'] for r in reader.iter_attempt_records('run')} == {
        'different-trial:turn-0-0', 'different-trial:turn-1-0'}


def test_conflict_rolls_back_new_definitions_facts_and_notifications(store):
    backend, reader = store
    rows = records()
    backend.write_batch(rows)
    cursor = reader.read_updates().cursor
    before = {table: backend.connection.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
              for table in ('request_facts', 'error_definitions', 'result_state')}
    turn = next(r for r in rows if isinstance(r, TurnResultRecord))
    with pytest.raises(sqlite3.IntegrityError, match='conflicting terminal'):
        backend.write_batch([replace(turn, error='must roll back', usage={'prompt_tokens': 999})])
    assert not reader.read_updates(cursor).updates
    for table, count in before.items():
        assert backend.connection.execute(f'SELECT count(*) FROM {table}').fetchone()[0] == count
    backend.write_batch([turn])
    # An idempotent batch after rollback must not reset the fact allocator.
    additional = []
    for record in rows:
        if isinstance(record, SessionResultRecord):
            additional.append(replace(record, id='next-' + record.id))
        elif isinstance(record, TurnResultRecord):
            additional.append(replace(record, id='next-' + record.id, session_id='next-' + record.session_id))
        elif isinstance(record, AttemptResultRecord):
            additional.append(replace(record, turn_id='next-' + record.turn_id, session_id='next-' + record.session_id))
    backend.write_batch(additional)
    assert reader.request_page('run')['total'] == 4


def test_page_lookup_is_bounded_and_summary_never_reads_entities(store):
    backend, reader = store
    backend.write_batch(records())
    statements = []
    from perf_benchmark.plugins.saver.sqlite import entities
    original = entities._lookup
    with pytest.MonkeyPatch.context() as patch:
        def track(db, table, identities, columns="*"):
            statements.append((table, len(identities)))
            return original(db, table, identities, columns)
        patch.setattr(entities, '_lookup', track)
        assert reader.request_page('run', limit=1)['total'] == 2
        assert all(count <= 1 or table == 'metric_definitions' for table, count in statements)
        statements.clear()
        assert list(reader.iter_summary_records('run'))
        assert not statements


def test_same_batch_duplicate_is_idempotent_and_conflict_rolls_back(store):
    backend, reader = store
    rows = records()
    turn = next(r for r in rows if isinstance(r, TurnResultRecord))
    backend.write_batch([*rows, turn])
    assert reader.request_page('run')['total'] == 2
    before = reader.read_updates().cursor
    with pytest.raises(sqlite3.IntegrityError, match='conflicting terminal'):
        backend.write_batch([turn, replace(turn, status='failed')])
    assert not reader.read_updates(before).updates


def test_sqlite_full_rolls_back_dictionary_cache_and_partial_batch(store):
    backend, reader = store
    backend.write_batch(records())
    before = reader.read_updates().cursor
    db = backend.connection
    pages = db.execute('PRAGMA page_count').fetchone()[0]
    db.execute(f'PRAGMA max_page_count={pages}')
    r = next(r for r in records() if isinstance(r, SessionResultRecord))
    large = replace(r, id='too-large', metadata={str(i): 'x' * 4000 for i in range(100)})
    with pytest.raises(sqlite3.OperationalError, match='full'):
        backend.write_batch([large])
    assert not reader.read_updates(before).updates
    assert not backend.entities.definitions.cache
    db.execute('PRAGMA max_page_count=100000')
    backend.write_batch([replace(r, id='after-full')])
    assert reader.summary('run')['session_count'] == 3


def test_session_terminal_is_idempotent_but_cannot_be_reopened(store):
    backend, reader = store
    backend.write_batch(records())
    final = next(r for r in records() if isinstance(r, SessionResultRecord) and r.status == 'succeeded')
    cursor = reader.read_updates().cursor
    backend.write_batch([final])
    assert not reader.read_updates(cursor).updates
    with pytest.raises(sqlite3.IntegrityError, match='conflicting terminal'):
        backend.write_batch([replace(final, status='active')])
    assert not reader.read_updates(cursor).updates


def test_custom_statistics_null_absence_and_numeric_types_round_trip(store):
    from perf_benchmark.pipeline.contracts.results import ScalarMetricRecord
    backend, reader = store
    rows = records()
    attempt = next(r for r in rows if isinstance(r, AttemptResultRecord))
    turn = next(r for r in rows if isinstance(r, TurnResultRecord))
    original = ScalarMetricRecord(unit='custom', statistics={'value': 1, 'other': None},
                                  formula_version='plugin-v1', source='plugin', availability='available', unavailable_reason=None)
    changed = replace(original, statistics={'value': 1.0, 'extra': None})
    attempt = replace(attempt, metrics={'custom': original})
    turn = replace(turn, metrics={'custom': changed, 'all_null': replace(original, statistics={'x': None, 'y': None})})
    backend.write_batch([r for r in rows if isinstance(r, SessionResultRecord)] + [attempt, turn])
    found = latest(reader)
    assert found[AttemptResultRecord, (attempt.turn_id, attempt.attempt)] == attempt
    restored = found[TurnResultRecord, (turn.id,)]
    assert restored == turn
    assert type(restored.metrics['custom'].statistics['value']) is float


def test_invalid_persisted_statistics_structure_is_rejected(store):
    backend, reader = store
    backend.write_batch(records())
    # Corrupt payload content without changing the schema: incompatible values
    # must not be silently truncated by zip in the Reader.
    backend.connection.execute("UPDATE metric_definitions SET payload=json_set(payload,'$[0][4]',json('[\"one\",\"two\"]'))")
    backend.connection.commit()
    with pytest.raises(ValueError, match='invalid metric statistics layout'):
        reader.request_page('run')


def test_dictionary_cache_is_bounded_and_evicted_contents_remain_shared(store):
    backend, _ = store
    definitions = backend.entities.definitions
    payloads = ['{"tag":"' + str(i) + 'x' * 4000 + '"}' for i in range(1100)]
    first = definitions.resolve('request_profiles', payloads)[payloads[0]]
    assert len(definitions.cache) <= 4096
    assert definitions.bytes <= 4 * 1024 * 1024
    assert ('request_profiles', payloads[0]) not in definitions.cache
    assert definitions.resolve('request_profiles', [payloads[0]])[payloads[0]] == first
    assert backend.connection.execute('SELECT count(*) FROM request_profiles').fetchone()[0] == 1100


@pytest.mark.parametrize('value', [True, 1.25, '100'])
def test_fixed_nanosecond_columns_reject_coercion(store, value):
    backend, reader = store
    rows = records()
    attempt = next(r for r in rows if isinstance(r, AttemptResultRecord))
    backend.write_batch([r for r in rows if isinstance(r, SessionResultRecord)])
    before = reader.read_updates().cursor
    with pytest.raises(TypeError, match='invalid scalar type'):
        backend.write_batch([replace(attempt, measurements={**attempt.measurements, 'started_ns': value})])
    assert not reader.read_updates(before).updates


def test_metric_patch_preserves_negative_zero(store):
    import math
    from perf_benchmark.pipeline.contracts.results import ScalarMetricRecord
    backend, reader = store
    rows = records()
    attempt = next(r for r in rows if isinstance(r, AttemptResultRecord))
    turn = next(r for r in rows if isinstance(r, TurnResultRecord))
    metric = ScalarMetricRecord('s', 'available', None, 'plugin', {'value': 0.0}, 'v1')
    attempt = replace(attempt, metrics={'signed': metric})
    turn = replace(turn, metrics={'signed': replace(metric, statistics={'value': -0.0})})
    backend.write_batch([r for r in rows if isinstance(r, SessionResultRecord)] + [attempt, turn])
    restored = latest(reader)[TurnResultRecord, (turn.id,)]
    assert math.copysign(1, restored.metrics['signed'].statistics['value']) == -1


def test_missing_dictionary_reference_does_not_become_unknown(store):
    backend, reader = store
    backend.write_batch(records())
    db = backend.connection
    db.execute('PRAGMA foreign_keys=OFF')
    db.execute('DELETE FROM request_profiles')
    db.commit()
    with pytest.raises(KeyError):
        reader.request_page('run')


def test_returning_order_cannot_change_request_fact_associations(store, monkeypatch):
    from perf_benchmark.plugins.saver.sqlite import entities
    original = entities._insert
    def reverse_returning(*args, **kwargs):
        return list(reversed(original(*args, **kwargs)))
    monkeypatch.setattr(entities, '_insert', reverse_returning)
    backend, reader = store
    rows = records()
    backend.write_batch(rows)
    found = latest(reader)
    for record in rows:
        if isinstance(record, SessionResultRecord) and record.status != 'succeeded':
            continue
        key = (record.turn_id, record.attempt) if isinstance(record, AttemptResultRecord) else (record.id,)
        assert found[type(record), key] == record


def test_list_projection_preserves_scalars_without_loading_extensions(store):
    backend, reader = store
    rows = records()
    changed = []
    for row in rows:
        if isinstance(row, TurnResultRecord):
            changed.append(replace(row, metadata={**row.metadata,'plugin_private':'not a list field'},
                measurements={**row.measurements,'plugin_extra':{'value':123}}))
        else:
            changed.append(row)
    backend.write_batch(changed)
    narrow = reader.request_page('run', detail=False)['items']
    full = reader.request_page('run')['items']
    for row, complete in zip(narrow, full):
        assert row['status'] == complete['status'] and row['usage'] == complete['usage']
        assert row['measurements']['lifecycle'] == complete['measurements']['lifecycle']
        assert 'profile' not in row['measurements']['request']
        assert 'metadata' not in row and 'plugin_extra' not in row['measurements']
        assert complete['measurements']['plugin_extra'] == {'value':123}
        assert row['metrics'] == {name:value for name,value in complete['metrics'].items()
                                  if name in {'ttft','tpot','e2e'}}
    attempts = reader.request_page('run', scope='attempt',detail=False)['items']
    assert all('plan' not in row for row in attempts)
