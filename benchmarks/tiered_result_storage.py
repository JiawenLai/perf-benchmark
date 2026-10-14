"""Fresh-process performance retest of the production split archive/Reader.

Same formal fixtures as sqlite_parquet_comparison. No production changes, no
metric recomputation, and no capacity claim. All outputs live in owned temp dirs.
"""
from __future__ import annotations

import argparse
import asyncio
from contextlib import closing, ExitStack
from dataclasses import replace
from datetime import datetime
import gzip
from hashlib import sha256
import json
from pathlib import Path
import platform
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

import duckdb
import pyarrow as pa

from benchmarks import sqlite_parquet_comparison as prior
from perf_benchmark.pipeline.contracts.results import MeasurementRecord
from perf_benchmark.plugins.exporter.html.render import plain
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, SQLiteSaver
from perf_benchmark.plugins.saver.sqlite import archive
from perf_benchmark.plugins.saver.sqlite.parquet_reader import SummaryReader, analyze


def setup_coordination(directory, phase):
    root = (directory if phase in {'cross', 'expired', 'http'} else directory.parent) / '_coordination'
    root.mkdir(exist_ok=True, parents=True)
    archive._sealing_root = lambda: root


def fingerprint(value):
    return prior.result_hash(plain(value))


def stream_fingerprint(records):
    digest, count = sha256(), 0
    for record in records:
        digest.update(bytes.fromhex(fingerprint(record)))
        count += 1
    return {'rows': count, 'sha256': digest.hexdigest()}


def create(directory, count, variant):
    """Same inputs/Metrics/namespace as prior; add only frozen Run metadata."""
    directory.mkdir(parents=True)
    tag = directory.name
    run, trial = prior.Run(id=tag, name=tag), prior.Trial(id=tag + ':trial', name='fixture')
    run.register_trial(trial)
    backend = SQLiteSaver({'path': str(directory / 'results.db')}).create_backend(
        prior._snapshot(prior.RunRecord, run), prior.SaverContext(directory, prior.CancellationToken()))
    diagnostics = {}
    # Exercise production deferral to separate generation from fresh-process sealing.
    barrier = archive.register_writer(directory.parent / '_generation-barrier.sqlite')
    try:
        with prior.Peak(directory) as peak:
            backend.open()
            try:
                backend.write_batch(tuple(prior._trial_records(trial, None)))
                def source(n, identity_order):
                    return prior.fixture_events(n, identity_order, variant)
                original = prior.fact_contract.TrialFact
                def trial_fact(*args, **kwargs):
                    fact = original(*args, **kwargs)
                    if variant == 'edges':
                        s, extra = fact.scheduling, count // 8
                        fact = replace(fact, scheduling=replace(s,
                            offered_attempts=s.offered_attempts + extra,
                            admitted_attempts=s.admitted_attempts + extra,
                            completed_attempts=s.completed_attempts + extra))
                    return fact
                with patch.object(prior.result_storage, 'events', source), patch.object(prior.fact_contract, 'TrialFact', trial_fact):
                    for batch in prior.result_storage.prepared_batches(count, 'prepared', 100, diagnostics):
                        backend.write_batch(tuple(prior.namespace(r, tag) for r in batch))
                terminal = next(r for r in prior._trial_records(trial, None) if isinstance(r, prior.TrialResultRecord))
                succeeded = backend.connection.execute("SELECT count(*) FROM turns WHERE status='succeeded'").fetchone()[0]
                backend.write_batch((replace(terminal, status='succeeded', session_count=count,
                    turn_count=count, succeeded_turns=succeeded, failed_or_cancelled_turns=count-succeeded),))
                # These low-frequency records do not shift the existing request/metric revisions.
                anchor = {'monotonic_ns': 1_000_000_000,
                          'unix_ns': int(datetime.fromisoformat('2026-09-29T00:00:00+00:00').timestamp()) * 1_000_000_000,
                          'uncertainty_ns': 0}
                backend.write_batch((
                    MeasurementRecord(tag, 'run', tag, 'observation_mode', {'enabled': False, 'trace_mode': 'benchmark'}),
                    MeasurementRecord(tag, 'run', tag, 'observation', {'clock': anchor,
                        'settings': {'enabled': False, 'trace_mode': 'benchmark', 'targets': {}}}),
                ))
                finished = archive.utc_now().isoformat()
                backend.finalize(replace(prior._snapshot(prior.RunRecord, run), status='succeeded',
                    finished_at=finished, counts={'sessions': count, 'turns': count}))
                start = perf_counter()
                assert backend.connection.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0] == 0
                checkpoint = perf_counter() - start
            finally:
                backend.close()
    finally:
        barrier.release()
        Path(barrier.lock_file).unlink(missing_ok=True)
    assert not archive.archive_path(directory / 'results.db').exists()
    return {'case': tag, 'requests': count, 'variant': variant, 'generation': peak.report(),
            'checkpoint_seconds': checkpoint, 'sqlite_bytes': (directory / 'results.db').stat().st_size,
            'metrics_diagnostics': diagnostics, 'source_sha256': archive._file_hash(directory / 'results.db')}


def seal(directory):
    source = directory / 'results.db'
    before = archive._file_hash(source)
    timings, state = {}, {'table': 'outside_encode'}
    original_encode = archive._encode
    def encode(db, table, tier, destination):
        key = tier + '/' + table
        state['table'] = key
        start = perf_counter()
        try:
            return original_encode(db, table, tier, destination)
        finally:
            timings.setdefault(key, {})['encode_verify_sync_hash_seconds'] = perf_counter() - start
            state['table'] = 'outside_encode'
    def timed(name, original):
        def wrapped(*args, **kwargs):
            start = perf_counter()
            try:
                return original(*args, **kwargs)
            finally:
                row = timings.setdefault(state['table'], {})
                row[name] = row.get(name, 0.) + perf_counter() - start
        return wrapped
    with ExitStack() as patches:
        patches.enter_context(patch.object(archive, '_encode', encode))
        for name, function in [('typed_hash_seconds', '_digest_rows'), ('file_hash_seconds', '_file_hash'),
                               ('file_fsync_seconds', '_sync'), ('descriptor_verify_seconds', 'read_info')]:
            patches.enter_context(patch.object(archive, function, timed(name, getattr(archive, function))))
        with prior.Peak(directory) as peak:
            start = perf_counter()
            output = archive.seal(source)
            full = perf_counter() - start
    assert before == archive._file_hash(source), 'source changed during sealing'
    info = archive.read_info(output, verify=True, verify_details=True)
    files = {entry['path']: entry for entry in json.loads(info['files_json'])}
    files['summary/artifact_info.parquet'] = {'bytes': (output / 'summary/artifact_info.parquet').stat().st_size,
                                             'sha256': archive._file_hash(output / 'summary/artifact_info.parquet')}
    for name, value in files.items():
        value['bytes'] = (output / name).stat().st_size
    return {'full_seal_seconds': full, 'peak': peak.report(), 'timings_nested_do_not_sum': timings,
            'sqlite_bytes': source.stat().st_size, 'summary_bytes': prior.files_size(output / 'summary')[0],
            'details_bytes': prior.files_size(output / 'details')[0], 'files': files,
            'source_sha256': before, 'identity': {name: info[name] for name in ('database_id','revision','finished_at','detail_expires_at')},
            'includes': 'source validation, typed full readback, hashes, summary-only semantic check, fsync and atomic publication'}


def validate(directory):
    start = perf_counter()
    path = directory / 'results.db'
    output = archive.archive_path(path)
    tables = {}
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        assert db.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
        with duckdb.connect(config={'threads': 1, 'memory_limit': '512MB'}) as columnar:
            for table in prior.tables(db):
                _, keys = prior.table_schema(db, table)
                order = ','.join(map(prior.quoted, keys)) if keys else 'rowid'
                sql = prior.values_hash(db.execute(f'SELECT * FROM {prior.quoted(table)} ORDER BY {order}'))
                tier = 'details' if table in archive.DETAIL_TABLES else 'summary'
                file = output / tier / (table + '.parquet')
                columnar.from_parquet(str(file), hive_partitioning=False).create_view('checking')
                if keys:
                    cursor = columnar.execute('SELECT * FROM checking ORDER BY ' + ','.join(map(prior.quoted, keys)))
                    def rows():
                        while batch := cursor.fetchmany(8192):
                            yield from batch
                    parquet = prior.values_hash(rows())
                else:
                    parquet = prior.values_hash(prior.parquet_rows(file))
                assert sql == parquet, (table, sql, parquet)
                tables[table] = sql
    sql, permanent = SQLiteResultReader(path), SummaryReader(output)
    run_id = directory.name
    a, b = stream_fingerprint(sql.iter_summary_records(run_id)), stream_fingerprint(permanent.iter_summary_records(run_id))
    assert a == b
    assert fingerprint(sql.summary(run_id)) == fingerprint(permanent.summary(run_id))
    return {'seconds': perf_counter()-start, 'all_source_tables': tables, 'formal_records': a, 'mismatches': 0}


def readings(reader, run_id):
    trial = run_id + ':trial'
    return {
        'run_record': lambda: reader.run_record(run_id), 'summary_counts': lambda: reader.summary(run_id),
        'trials': lambda: reader.trials(run_id),
        'run_overall_metrics': lambda: reader.metric_points(run_id, scope='run', scope_id=run_id, window='overall'),
        'trial_overall_metrics': lambda: reader.metric_points(run_id, scope='trial', scope_id=trial, window='overall'),
        'groups': lambda: reader.grouped_metrics(run_id, trial),
        'series': lambda: reader.metric_series(run_id, trial_id=trial, metric='e2e', start_ns=0, end_ns=10**18),
        'complete_formal_stream': lambda: tuple(reader.iter_summary_records(run_id)),
    }


def queries(directory, count, repetitions):
    path, run_id = directory / 'results.db', directory.name
    with closing(sqlite3.connect(path)) as db:
        positions = sorted({min(count-1, n) for n in (0,1,31,63,65535,65536,count//3,count//2,count-2,count-1)})
        identities = [db.execute('SELECT turn_id FROM turn_keys ORDER BY id LIMIT 1 OFFSET ?', (n,)).fetchone()[0] for n in positions]
    timings, expected = {}, {}
    def check(key, value):
        digest = fingerprint(value)
        expected.setdefault(key, digest)
        assert expected[key] == digest, key
    def measure(key, function):
        start = perf_counter()
        value = function()
        timings.setdefault(key, []).append(perf_counter()-start)
        return value
    for iteration in range(repetitions):
        order = ['sqlite_public', 'production_routed'] if iteration % 2 == 0 else ['production_routed', 'sqlite_public']
        for kind in order:
            opening = perf_counter()
            reader = SQLiteResultReader(path) if kind == 'sqlite_public' else SQLiteSaver.open_reader(str(path))
            timings.setdefault(kind + '/open', []).append(perf_counter()-opening)
            value = measure(kind + '/first_turn', lambda: reader.request_page(run_id, turn_id=identities[-1]))
            timings.setdefault(kind + '/open_first_total', []).append(perf_counter()-opening)
            check('first_turn', value)
            for identity in identities:
                for scope in ('turn','attempt'):
                    value = measure(kind + '/' + scope + '_id', lambda: reader.request_page(run_id, scope=scope, turn_id=identity))
                    check((scope, identity), value)
            for label, offset in [('page_head',0),('page_middle',count//2),('page_last',max(0,count-50))]:
                value = measure(kind + '/' + label, lambda: reader.request_page(run_id, offset=offset, limit=50, detail=False))
                check(label, value)
            for label, function in readings(reader, run_id).items():
                value = measure(kind + '/summary/' + label, function)
                check('summary/'+label, value)
        # Hold the same SQLite connection and use the previous shared decoder for direct comparability.
        db = prior.QueryDB(directory, 'sqlite')
        try:
            for identity in identities:
                for table in ('turns','attempts'):
                    value = measure('sqlite_shared_decoder/' + table + '_id', lambda: prior.request_query(db, table, identity))
                    assert value
        finally:
            db.close()
    return {'measurements': {name: prior.stats(values) for name, values in timings.items()},
            'result_hashes': {str(key): value for key,value in expected.items()}, 'mismatches': 0,
            'note': 'public pages include total/count and leases; summary methods create their production connections; no HTTP or OS cache eviction'}


FORMAL_COLUMNS = 'run_id,scope,scope_id,"window",metric,statistic,value,availability,unavailable_reason,valid_sample_count,expected_sample_count,missing_sample_count,unit,formula_version,source'
RAW_QUERY = "SELECT run_id,status,count(*) AS requests,min(started_ns) AS first_ns,max(response_completed_ns) AS last_ns,sum(CAST(json_extract(usage_json,'$.completion_tokens') AS BIGINT)) AS completion_tokens FROM requests GROUP BY run_id,status ORDER BY run_id,status"


def cross(root, repetitions):
    directories = sorted(p for p in root.iterdir() if (p / 'results.db').is_file())
    paths = [directory / 'results.db' for directory in directories]
    expected, samples = {}, {}
    sqlite_statements = {
        'formal': "SELECT m.run_id,m.scope,m.scope_id,m.window,m.metric,m.statistic,m.value,m.availability,m.unavailable_reason,m.valid_sample_count,m.expected_sample_count,m.missing_sample_count,json_extract(d.payload,'$.unit'),json_extract(d.payload,'$.formula_version'),json_extract(d.payload,'$.source') FROM {n}.metric_points m JOIN {n}.metric_definitions d ON d.id=m.definition_id",
        'raw': "SELECT t.run_id,u.status,count(*) AS requests,min(f.started_ns),max(f.response_completed_ns),sum(CAST(json_extract(f.usage_json,'$.completion_tokens') AS BIGINT)) FROM {n}.turns u JOIN {n}.turn_keys k ON k.id=u.id JOIN {n}.sessions s ON s.id=k.session_key JOIN {n}.trials t ON t.trial_id=s.trial_id JOIN {n}.request_facts f ON f.id=u.fact_id GROUP BY t.run_id,u.status",
    }
    def check(label, rows):
        canonical = sorted(rows, key=lambda row: json.dumps(prior.canonical(row), sort_keys=True))
        digest = fingerprint(canonical)
        expected.setdefault(label, digest)
        assert expected[label] == digest, label
    for iteration in range(repetitions):
        for kind in (['sqlite','production'] if iteration%2 == 0 else ['production','sqlite']):
            if kind == 'sqlite':
                start = perf_counter()
                with closing(sqlite3.connect(':memory:')) as db:
                    for i,path in enumerate(paths):
                        db.execute(f'ATTACH DATABASE ? AS r{i}', (str(path),))
                    opened = perf_counter()-start
                    for label, statement in sqlite_statements.items():
                        sql = ' UNION ALL '.join(statement.format(n=f'r{i}') for i in range(len(paths)))
                        start = perf_counter()
                        rows = db.execute(sql).fetchall()
                        elapsed = perf_counter()-start
                        check(label, rows)
                        samples.setdefault('sqlite/'+label, []).append({'setup_seconds': opened,
                            'query_seconds': elapsed, 'total_seconds': opened+elapsed, 'rows': len(rows)})
            else:
                for label, query, details in [('formal','SELECT '+FORMAL_COLUMNS+' FROM metrics ORDER BY ALL',False), ('raw',RAW_QUERY,True)]:
                    start = perf_counter()
                    result = analyze(paths, query, details=details)
                    elapsed = perf_counter()-start
                    rows = [tuple(row.values()) for row in result['items']]
                    check(label, rows)
                    samples.setdefault('production/'+label, []).append({'total_seconds': elapsed, 'rows': len(rows)})
    return {'runs': [p.name for p in directories], 'samples': samples, 'hashes': expected, 'mismatches': 0,
            'note': 'production totals include permanent/detail validation, leases, views, query and mapping; SQLite reports attach and SQL separately'}


def expired(root, repetitions):
    directories = sorted(p for p in root.iterdir() if (p / 'results.db').is_file())
    expected, samples, cleaning = {}, {}, []
    before_cross = analyze([archive.archive_path(p / 'results.db') for p in directories],
                           'SELECT '+FORMAL_COLUMNS+' FROM metrics ORDER BY ALL')
    for directory in directories:
        path, run_id = directory / 'results.db', directory.name
        reader = SummaryReader(archive.archive_path(path))
        expected[run_id] = {name: fingerprint(function()) for name,function in readings(reader,run_id).items()}
        deadline = datetime.fromisoformat(reader.info['detail_expires_at'])
        start = perf_counter()
        result = archive.cleanup(reader.path, now=deadline)
        cleaning.append({'run':run_id,'seconds':perf_counter()-start,'result':result})
        assert not path.exists() and not (reader.path / 'details').exists()
        for _ in range(repetitions):
            start = perf_counter()
            reader = SQLiteSaver.open_reader(str(reader.path))
            opening = perf_counter()-start
            samples.setdefault(run_id+'/open', []).append(opening)
            for name,function in readings(reader,run_id).items():
                start = perf_counter()
                value = function()
                elapsed = perf_counter()-start
                assert fingerprint(value) == expected[run_id][name]
                samples.setdefault(run_id+'/'+name, []).append(elapsed)
    for _ in range(repetitions):
        start = perf_counter()
        result = analyze([archive.archive_path(p / 'results.db') for p in directories],
                         'SELECT '+FORMAL_COLUMNS+' FROM metrics ORDER BY ALL')
        samples.setdefault('cross_formal_total', []).append(perf_counter()-start)
        assert fingerprint(result) == fingerprint(before_cross)
    return {'cleanup': cleaning, 'readings': {key:prior.stats(values) for key,values in samples.items()},
            'remaining_bytes': {p.name:prior.files_size(p)[0] for p in directories}, 'mismatches':0,
            'proof':'SQLite and details physically deleted at the unchanged finish+7d deadline; all prior formal hashes remain equal'}



async def http_queries(root, repetitions):
    from aiohttp import ClientSession, ClientTimeout, web
    from perf_benchmark.app.results import create_app
    directories = sorted(p for p in root.iterdir() if (p / 'results.db').is_file())
    directory = max(directories, key=lambda p: (p/'results.db').stat().st_size)
    run_id = directory.name
    reader = SQLiteResultReader(directory/'results.db')
    observation = reader.measurements(run_id,scope='run',scope_id=run_id)['observation']
    clock = observation['clock']
    offset = clock['unix_ns'] - clock['monotonic_ns']
    with closing(sqlite3.connect(directory/'results.db')) as db:
        first,last = db.execute('SELECT min(start_ns),max(end_ns) FROM metric_windows').fetchone()
        identity = db.execute('SELECT turn_id FROM turn_keys ORDER BY id LIMIT 1').fetchone()[0]
        expected = db.execute('SELECT count(*) FROM turns').fetchone()[0]
    bounds = f'from={(first+offset)//1000000-1}&to={(last+offset)//1000000+1}'
    paths = ['/api/runs',f'/api/runs/{run_id}',f'/api/runs/{run_id}/trials',
             f'/api/runs/{run_id}/metrics', f'/api/runs/{run_id}/groups',
             f'/api/runs/{run_id}/requests?offset=0&page_size=50&'+bounds,
             f'/api/runs/{run_id}/turn?turn_id={identity}', f'/api/runs/{run_id}/attempts?turn_id={identity}']
    paths += [f'/api/runs/{run_id}/series?metric={name}&statistics=am,p99,value&'+bounds for name in
              ('ttft','tpot','itl','e2e','input_tokens','output_tokens','prefill_throughput',
               'decode_throughput','workload_total','actual_in_flight_concurrency',
               'output_tokens_per_event_estimate','speculative_acceptance_proxy')]
    runner = web.AppRunner(create_app(root),access_log=None)
    await runner.setup()
    site = web.TCPSite(runner,'127.0.0.1',0)
    await site.start()
    port = runner.addresses[0][1]
    times,errors,cycles = {},[],[]
    try:
        async with ClientSession(timeout=ClientTimeout(total=4)) as client:
            async def fetch(path):
                start = perf_counter()
                try:
                    async with client.get(f'http://127.0.0.1:{port}'+path) as response:
                        response.raise_for_status()
                        payload = await response.json()
                        if '/requests?' in path:
                            assert payload['total'] == expected
                        if '/series?' in path:
                            assert payload['state'] != 'clock_not_observed'
                except Exception as exc:
                    errors.append({'path':path,'type':type(exc).__name__})
                times.setdefault(path,[]).append(perf_counter()-start)
            for _ in range(repetitions):
                start = perf_counter()
                await asyncio.gather(*(fetch(path) for path in paths))
                cycles.append(perf_counter()-start)
    finally:
        await runner.cleanup()
    return {'run':run_id,'requests_per_cycle':len(paths),'cycles_seconds':cycles,'errors':errors,
            'per_path':{key:prior.stats(values) for key,values in times.items()},
            'existing_client_timeout_seconds':4,'timeout_gate_pass':not errors,
            'note':'production HTTP and bounded 4-reader pool; synthetic committed dataset only, no load-generation interference verdict'}

def child(args, phase, directory, **parameters):
    command = [sys.executable,'-m','benchmarks.tiered_result_storage','--phase',phase,'--directory',str(directory)]
    for key,value in parameters.items():
        command.extend(['--'+key.replace('_','-'),str(value)])
    result = subprocess.run(command, text=True, capture_output=True)
    if result.returncode or result.stderr:
        raise RuntimeError(f'{phase} failed: '+result.stderr[-12000:])
    return json.loads(result.stdout)


def save(path, report):
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary = path.with_name('.'+path.name)
    with gzip.open(temporary,'wt',encoding='utf-8') as stream:
        json.dump(report,stream,sort_keys=True)
    temporary.replace(path)


def main(args):
    if args.phase:
        directory = args.directory.resolve()
        setup_coordination(directory,args.phase)
        if args.phase == 'create':
            result = create(directory,args.requests,args.variant)
        elif args.phase == 'seal':
            result = seal(directory)
        elif args.phase == 'validate':
            result = validate(directory)
        elif args.phase == 'queries':
            result = queries(directory,args.requests,args.repetitions)
        elif args.phase == 'http':
            result = asyncio.run(http_queries(directory,args.repetitions))
        elif args.phase == 'cross':
            result = cross(directory,args.repetitions)
        else:
            result = expired(directory,args.repetitions)
        print(json.dumps(result,sort_keys=True))
        return
    files = [Path(__file__), Path(prior.__file__), Path(archive.__file__),
             Path('perf_benchmark/plugins/saver/sqlite/parquet_reader.py'), Path('perf_benchmark/plugins/saver/sqlite/__init__.py'),
             Path('perf_benchmark/plugins/saver/sqlite/schema.py'),Path('perf_benchmark/plugins/saver/sqlite/entities.py'),
             Path('perf_benchmark/plugins/saver/sqlite/metric_codec.py'),Path('uv.lock')]
    report = {'status':'running','cases':[], 'environment':{'platform':platform.platform(),'python':sys.version,
        'sqlite':sqlite3.sqlite_version,'duckdb':duckdb.__version__,'pyarrow':pa.__version__,
        'cpu_model':subprocess.check_output(['sysctl','-n','machdep.cpu.brand_string'],text=True).strip(),
        'memory_bytes':prior.psutil.virtual_memory().total, 'cpu_logical':prior.psutil.cpu_count(),
        'head':subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),
        'file_sha256':{str(p):sha256(p.read_bytes()).hexdigest() for p in files}},
        'limitations':['body-free synthetic formal facts computed by real Metrics; no model capacity claim',
                       'fresh processes; OS file cache not evicted; timings include production validation',
                       '20ms sampled RSS/space peaks plus endpoints; no existing gate relaxed',
                       'generation uses the real deferred sealing policy, then benchmarks the same frozen SQLite with public seal()']}
    save(args.output,report)
    with TemporaryDirectory(prefix='tiered-result-storage-') as temporary:
        root = Path(temporary)
        cases = [(f'standard-{args.requests}',args.requests,'standard'),
                 (f'varied-{args.requests}',args.requests,'varied'),('edges-64',64,'edges')]
        if args.large_requests:
            cases.append((f'standard-{args.large_requests}',args.large_requests,'standard'))
        for tag,count,variant in cases:
            directory = root/tag
            print('Creating '+tag,flush=True)
            case = child(args,'create',directory,requests=count,variant=variant)
            report['cases'].append(case)
            save(args.output,report)
            case['sealing'] = []
            for repetition in range(args.repetitions):
                if repetition:
                    shutil.rmtree(archive.archive_path(directory/'results.db'))
                print(f'Sealing {tag} #{repetition+1}',flush=True)
                result = child(args,'seal',directory)
                if case['sealing']:
                    current = {k:v for k,v in result['files'].items() if k!='summary/artifact_info.parquet'}
                    first = {k:v for k,v in case['sealing'][0]['files'].items() if k!='summary/artifact_info.parquet'}
                    assert current == first, 'data changed across identical-source seals'
                case['sealing'].append(result)
                save(args.output,report)
            print('Validating/querying '+tag,flush=True)
            case['validation'] = child(args,'validate',directory)
            case['queries'] = child(args,'queries',directory,requests=count,repetitions=args.repetitions)
            save(args.output,report)
        print('Cross Run analysis',flush=True)
        report['cross'] = child(args,'cross',root,repetitions=args.repetitions)
        save(args.output,report)
        print('Production HTTP fixed 4-second timeout gate',flush=True)
        report['http'] = child(args,'http',root,repetitions=args.repetitions)
        save(args.output,report)
        print('Permanent-only after seven-day cleanup',flush=True)
        report['expired'] = child(args,'expired',root,repetitions=args.repetitions)
    report['status'] = 'complete'
    save(args.output,report)
    print(str(args.output.resolve()),flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=Path('benchmarks/reports/tiered-result-storage-2026-10-12.json.gz'))
    parser.add_argument('--requests',type=int,default=100000)
    parser.add_argument('--large-requests',type=int,default=1000000)
    parser.add_argument('--repetitions',type=int,default=3)
    parser.add_argument('--variant',choices=('standard','varied','edges'),default='standard')
    parser.add_argument('--phase',choices=('create','seal','validate','queries','cross','expired','http'))
    parser.add_argument('--directory',type=Path)
    main(parser.parse_args())
