"""Middle-page boundary matrix and SQL costs on the retained frozen result files."""
from __future__ import annotations

import argparse
from contextlib import closing
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from time import perf_counter
from unittest.mock import patch

from benchmarks.query_reader_optimization import inventory
from benchmarks import tiered_result_storage as fixture
from perf_benchmark.plugins.saver.sqlite import SQLiteSaver


def run(root, repetitions):
    fixture.setup_coordination(root, 'cross')
    frozen = json.loads((root / 'frozen-inventory.json').read_text())
    assert inventory(root) == frozen
    run_id = 'standard-1000000'
    path = root / run_id / 'results.db'
    trial = run_id + ':trial'
    reader = SQLiteSaver.open_reader(str(path))
    cases = [(f'offset-{offset}', {'offset': offset, 'limit': 50}) for offset in
             (249999, 250000, 400000, 500000, 666000, 666667, 700000, 749950, 750000)]
    cases += [(f'middle-limit-{limit}', {'offset': 500000, 'limit': limit}) for limit in (1, 1000)]
    cases += [('middle-trial', {'offset': 500000, 'trial_id': trial}),
              ('middle-status', {'offset': 500000, 'status': 'succeeded'}),
              ('middle-attempt', {'offset': 500000, 'scope': 'attempt'})]
    measurements, hashes = {}, {}
    for iteration in range(repetitions):
        for label, arguments in (cases if iteration % 2 == 0 else list(reversed(cases))):
            start = perf_counter()
            page = reader.request_page(run_id, detail=False, **arguments)
            measurements.setdefault(label, []).append(perf_counter() - start)
            digest = fixture.fingerprint(page)
            assert hashes.setdefault(label, digest) == digest
    diagnostics = diagnose(path, run_id)
    assert inventory(root) == frozen
    import perf_benchmark.plugins.saver.sqlite as module
    return {'measurements': {key: fixture.prior.stats(values) for key, values in measurements.items()},
            'result_hashes': hashes, 'frozen_inventory': frozen, 'diagnostics': diagnostics,
            'code_sha256': sha256(Path(module.__file__).read_bytes()).hexdigest(),
            'mismatches': 0, 'repetitions': repetitions,
            'note': 'fresh process, alternating query order; exact full Reader calls; OS cache not evicted'}


def diagnose(path, run_id):
    statements, original = [], sqlite3.connect
    class Connection(sqlite3.Connection):
        def execute(self, query, parameters=()):
            start = perf_counter()
            cursor = super().execute(query, parameters)
            elapsed = perf_counter() - start
            if (query.startswith('SELECT count(*) FROM') or query.startswith('SELECT q.id ')
                    or '(SELECT count(DISTINCT' in query):
                # Additional plan probes are outside the reported execution time.
                plans = list(map(tuple, super().execute('EXPLAIN QUERY PLAN ' + query, parameters)))
                statements.append({'sql': query, 'parameters': list(parameters),
                                   'execute_seconds': elapsed, 'plan': plans})
            return cursor
    with patch.object(sqlite3, 'connect', lambda *args, **kwargs: original(*args, factory=Connection, **kwargs)):
        reader = SQLiteSaver.open_reader(str(path))
        start = perf_counter()
        value = reader.request_page(run_id, offset=500000, detail=False)
        total = perf_counter() - start
    with closing(original(path.as_uri() + '?mode=ro', uri=True)) as db:
        assert db.execute('SELECT count(*) FROM turns').fetchone()[0] == value['total']
    return {'total_seconds': total, 'statements': statements, 'result_hash': fixture.fingerprint(value),
            'note': 'execute time only, does not include cursor iteration/fetch; diagnostic probes excluded from acceptance samples'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--reference', type=Path)
    parser.add_argument('--repetitions', type=int, default=3)
    args = parser.parse_args()
    report = run(args.root, args.repetitions)
    if args.reference:
        reference = json.load(gzip.open(args.reference, 'rt'))
        assert report['result_hashes'] == reference['result_hashes']
        assert report['frozen_inventory'] == reference['frozen_inventory']
    fixture.save(args.output, report)
    print(str(args.output.resolve()))
