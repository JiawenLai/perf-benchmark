"""Retained, frozen-source before/after measurements of production result readers."""
from __future__ import annotations

import argparse
import cProfile
from contextlib import closing
import gzip
from hashlib import sha256
import json
from pathlib import Path
import pstats
import sqlite3
import subprocess
import sys
from time import perf_counter
from unittest.mock import patch

from benchmarks import tiered_result_storage as fixture
from perf_benchmark.plugins.saver.sqlite import SQLiteSaver
from perf_benchmark.plugins.saver.sqlite.parquet_reader import analyze


def inventory(root):
    return {str(p.relative_to(root)): fixture.archive._file_hash(p)
            for p in sorted(root.rglob('*')) if p.suffix in {'.db', '.parquet'}}


def build(root):
    root.mkdir(parents=True, exist_ok=False)
    for tag, count, variant in [('varied-100000', 100000, 'varied'),
                                ('edges-64', 64, 'edges'),
                                ('standard-1000000', 1000000, 'standard')]:
        directory = root / tag
        print('Creating ' + tag, flush=True)
        command = [sys.executable, '-m', 'benchmarks.tiered_result_storage',
                   '--directory', str(directory)]
        for phase in ('create', 'seal'):
            run = subprocess.run([*command, '--phase', phase, '--requests', str(count),
                                  '--variant', variant], text=True, capture_output=True, check=True)
            if run.stderr:
                raise RuntimeError(run.stderr)
            (root / (tag + '-' + phase + '.json')).write_text(run.stdout)
    (root / 'frozen-inventory.json').write_text(json.dumps(inventory(root), sort_keys=True))


def measure(root, repetitions):
    fixture.setup_coordination(root, 'cross')
    frozen = json.loads((root / 'frozen-inventory.json').read_text())
    assert inventory(root) == frozen, 'frozen files changed before measurement'
    directories = sorted(p for p in root.iterdir() if (p / 'results.db').is_file())
    timings, hashes = {}, {}
    def check(name, function):
        start = perf_counter()
        value = function()
        elapsed = perf_counter() - start
        digest = fixture.fingerprint(value)
        assert hashes.setdefault(name, digest) == digest, name
        timings.setdefault(name, []).append(elapsed)
    for directory in directories:
        path, run_id = directory / 'results.db', directory.name
        with closing(sqlite3.connect(path)) as db:
            count = db.execute('SELECT count(*) FROM turns').fetchone()[0]
            identities = [db.execute('SELECT turn_id FROM turn_keys ORDER BY id LIMIT 1 OFFSET ?', (offset,)).fetchone()[0]
                          for offset in sorted({0, count // 2, count - 1})]
        reader = SQLiteSaver.open_reader(str(path))
        for _ in range(repetitions):
            check(run_id + '/open', lambda: SQLiteSaver.open_reader(str(path)).info)
            for name, function in fixture.readings(reader, run_id).items():
                check(run_id + '/summary/' + name, function)
            for label, offset in [('head', 0), ('middle', count // 2), ('last', max(0, count - 50))]:
                check(run_id + '/page/' + label, lambda: reader.request_page(
                    run_id, offset=offset, limit=50, detail=False))
            for identity in identities:
                check(run_id + '/turn_id/' + identity, lambda: reader.request_page(run_id, turn_id=identity))
            clock = reader.measurements(run_id, scope='run', scope_id=run_id)['observation']['clock']
            anchor_ms = (clock['unix_ns'] - clock['monotonic_ns']) // 1_000_000
            for scope in ('turn', 'attempt'):
                for label, params in [('status', {'status': 'succeeded'}),
                                      ('time', {'from_ms': anchor_ms, 'to_ms': anchor_ms + 10**6}),
                                      ('sampled', {'sampled_only': True})]:
                    check(run_id + '/' + scope + '/' + label, lambda: reader.request_page(
                        run_id, scope=scope, limit=50, detail=False, **params))
        check(run_id + '/complete_entities', lambda: tuple(reader.iter_turn_records(run_id))) if count < 1000 else None
    paths = [p / 'results.db' for p in directories]
    for _ in range(repetitions):
        check('cross/formal', lambda: analyze(paths, 'SELECT ' + fixture.FORMAL_COLUMNS + ' FROM metrics ORDER BY ALL'))
    diagnostics = profile(max(directories, key=lambda p: (p / 'results.db').stat().st_size))
    http = fixture.asyncio.run(fixture.http_queries(root, 3))
    assert inventory(root) == frozen, 'frozen files changed during measurement'
    import perf_benchmark.plugins.saver.sqlite as sqlite_module
    from perf_benchmark.plugins.saver.sqlite import parquet_reader
    return {'measurements': {k: fixture.prior.stats(v) for k, v in timings.items()},
            'result_hashes': hashes, 'frozen_inventory': frozen, 'http': http,
            'diagnostics': diagnostics, 'code_sha256': {str(Path(m.__file__)): sha256(Path(m.__file__).read_bytes()).hexdigest()
                                                      for m in (sqlite_module, parquet_reader)},
            'repetitions': repetitions, 'mismatches': 0}


def profile(directory):
    reader = SQLiteSaver.open_reader(str(directory / 'results.db'))
    run_id = directory.name
    plans, statements = [], []
    original = sqlite3.connect
    def connect(*args, **kwargs):
        db = original(*args, **kwargs)
        def trace(query):
            if query.startswith('SELECT count(*) FROM turns q') or query.startswith('SELECT q.id FROM turns q'):
                statements.append(query)
                plans.append([tuple(row) for row in db.execute('EXPLAIN QUERY PLAN ' + query)])
        db.set_trace_callback(trace)
        return db
    output = {}
    for name, function in [('summary', lambda: reader.metric_points(run_id, scope='run', scope_id=run_id, window='overall')),
                           ('page', lambda: reader.request_page(run_id, offset=0, limit=50, detail=False))]:
        profiler = cProfile.Profile()
        with patch.object(sqlite3, 'connect', connect):
            profiler.runcall(function)
        stats = pstats.Stats(profiler)
        output[name] = [{'function': str(key), 'calls': value[1], 'self_seconds': value[2], 'cumulative_seconds': value[3]}
                        for key, value in sorted(stats.stats.items(), key=lambda item: item[1][3], reverse=True)[:18]]
    preparation = []
    for _ in range(3):
        start = perf_counter()
        with reader._connection():
            pass
        preparation.append(perf_counter() - start)
    return {'profiles': output, 'page_statements': statements, 'page_query_plans': plans,
            'all_summary_views_preparation_seconds': preparation}


def query_components(root, before, after):
    """Isolate the saved, real SQL without altering the frozen database."""
    path = root / 'standard-1000000' / 'results.db'
    timings, results, statements = {}, {}, {}
    for kind, report in [('before', before), ('after', after)]:
        statements[kind] = report['diagnostics']['page_statements']
    for iteration in range(3):
        for kind in (['before', 'after'] if iteration % 2 == 0 else ['after', 'before']):
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
                for label, query in zip(('count', 'head_keys'), statements[kind]):
                    start = perf_counter()
                    rows = db.execute(query).fetchall()
                    timings.setdefault(kind + '/' + label, []).append(perf_counter() - start)
                    digest = fixture.fingerprint(rows)
                    assert results.setdefault(label, digest) == digest
    return {'measurements': {k: fixture.prior.stats(v) for k, v in timings.items()},
            'result_hashes': results, 'statements': statements, 'mismatches': 0}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--build', action='store_true')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--reference', type=Path)
    parser.add_argument('--repetitions', type=int, default=3)
    args = parser.parse_args()
    if args.build:
        build(args.root)
    else:
        report = measure(args.root, args.repetitions)
        if args.reference:
            previous = json.load(gzip.open(args.reference, 'rt'))
            assert previous['frozen_inventory'] == report['frozen_inventory']
            assert previous['result_hashes'] == report['result_hashes'], 'before/after results differ'
            report['before_after_ratios'] = {k: previous['measurements'][k]['median_seconds'] / value['median_seconds']
                                            for k, value in report['measurements'].items()}
        fixture.save(args.output, report)
        print(str(args.output.resolve()))
        assert report['http']['timeout_gate_pass'], report['http']['errors']
