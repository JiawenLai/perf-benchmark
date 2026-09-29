"""Pre-encoded full-schema SQLite capacity, including indexes and triggers.

Preparation and encoding are reported separately from the measured write phase.
This diagnostic never claims HTTP capacity or Run qualification.
"""
import argparse
from collections import defaultdict
from itertools import chain
import json
import sqlite3
from contextlib import closing
import gc
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter, process_time
from types import SimpleNamespace

from benchmarks.result_pipeline import events, read_counts
from perf_benchmark.core.models import Run, Session, Trial
from perf_benchmark.pipeline.context import SaverContext
from perf_benchmark.pipeline.contracts.results import RunRecord
from perf_benchmark.pipeline.results.metrics import _MetricProcessor
from perf_benchmark.pipeline.results.saver import SaverRuntime, _snapshot, _trial_records
from perf_benchmark.plugins.metrics.standard import StandardMetrics
from perf_benchmark.plugins.saver.sqlite import SQLiteSaver, _database_row, _encode_row
from perf_benchmark.runtime.cancellation import CancellationToken


def prepare(count, identity_order="random"):
    output = []
    runtime = SaverRuntime.__new__(SaverRuntime)
    runtime.run = Run(id="run", name="storage-capacity")
    runtime.writer = SimpleNamespace(submit_many=output.extend)
    processor = _MetricProcessor(StandardMetrics({}).create_backend(seed=1))
    processor.open()
    try:
        batch = []
        for event in events(count, identity_order):
            if isinstance(event, Session):
                from perf_benchmark.pipeline.contracts.results import SessionResultRecord
                output.append(_snapshot(SessionResultRecord, event, turn_count=1))
            else:
                batch.append(event)
            if len(batch) == 100:
                computed = processor.write_batch(tuple(batch))
                if computed is not None:
                    runtime.write_results(computed)
                batch.clear()
        if batch:
            computed = processor.write_batch(tuple(batch))
            if computed is not None:
                runtime.write_results(computed)
    finally:
        processor.close()
    return output


def measure(count, batch_size, cache_kib=0, checkpoint_pages=0, sql_mode="multi-values", change_index="production", page_size=8192, identity_order="random"):
    started = perf_counter()
    records = prepare(count, identity_order)
    prepared_s = perf_counter() - started
    started, cpu = perf_counter(), process_time()
    encoded = []
    for record in records:
        kind, row = _database_row('run', record)
        encoded.append((kind, _encode_row(row, kind)))
    encoding_s, encoding_cpu = perf_counter() - started, process_time() - cpu
    payload_bytes = sum(len(v) if isinstance(v, bytes) else len(v.encode()) if isinstance(v, str) else 8
                        for _, row in encoded for v in row if v is not None)
    run, trial = Run(id="run", name="storage-capacity"), Trial(id="trial", name="fixture")
    run.register_trial(trial)
    with TemporaryDirectory(prefix="result-storage-") as directory:
        path = Path(directory) / "results.db"
        with closing(sqlite3.connect(path)) as connection:
            connection.execute(f"PRAGMA page_size={int(page_size)}")
            connection.execute("VACUUM")  # Empty diagnostic file, before schema/WAL creation.
        backend = SQLiteSaver({"path": str(path)}).create_backend(
            _snapshot(RunRecord, run), SaverContext(Path(directory), CancellationToken()))
        backend.open()
        assert backend.connection.execute("PRAGMA page_size").fetchone()[0] == page_size
        if change_index != 'production':
            backend.connection.execute("DROP INDEX result_changes_key")
            predicate = " WHERE kind NOT IN ('turns','attempts')" if change_index == 'mutable' else ""
            backend.connection.execute("CREATE INDEX result_changes_key ON result_changes(kind,record_key,sequence)" + predicate)
        if cache_kib:
            backend.connection.execute(f"PRAGMA cache_size=-{int(cache_kib)}")
        if checkpoint_pages:
            backend.connection.execute(f"PRAGMA wal_autocheckpoint={int(checkpoint_pages)}")
        try:
            backend.write_batch(tuple(_trial_records(trial, None)))
            started, cpu = perf_counter(), process_time()
            transactions = 0
            for offset in range(0, len(encoded), batch_size):
                rows = defaultdict(list)
                for kind, row in encoded[offset:offset + batch_size]:
                    rows[kind].append(row)
                with backend.connection:
                    for kind, (prefix, placeholders, suffix) in backend.statements.items():
                        if rows[kind]:
                            if sql_mode == 'executemany':
                                backend.connection.executemany(prefix + placeholders + suffix, rows[kind])
                            else:
                                backend.connection.execute(prefix + ','.join([placeholders] * len(rows[kind])) + suffix,
                                                           tuple(chain.from_iterable(rows[kind])))
                transactions += 1
            seconds, cpu = perf_counter() - started, process_time() - cpu
            committed = read_counts(path)
            assert committed == dict(turns=count, attempts=count, sessions=count)
            checkpoint = perf_counter()
            status = backend.connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            checkpoint = perf_counter() - checkpoint
            assert status[0] == 0, status
            size = path.stat().st_size
            from benchmarks.result_diagnostics import database_layout
            layout = database_layout(path)
        finally:
            backend.close()
    return dict(page_size=page_size, database_layout=layout, identity_order=identity_order, change_index=change_index, sql_mode=sql_mode, cache_kib=cache_kib, checkpoint_pages=checkpoint_pages, requests=count, records=len(encoded), batch_size=batch_size, transactions=transactions,
                preparation_seconds=prepared_s, encoding_seconds=encoding_s, encoding_cpu_seconds=encoding_cpu,
                seconds=seconds, cpu_seconds=cpu, requests_s=count / seconds,
                records_s=len(encoded) / seconds, encoded_bytes=payload_bytes, encoded_bytes_s=payload_bytes / seconds,
                checkpoint_seconds=checkpoint, database_bytes=size, persisted=committed, http_capacity_claim=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", type=int, default=30000)
    parser.add_argument("--batch-size", type=int, choices=(100, 256, 512, 1024), default=100)
    parser.add_argument("--cache-kib", type=int, default=0, help="diagnostic bounded SQLite page cache; zero keeps SQLite default")
    parser.add_argument("--checkpoint-pages", type=int, default=0, help="diagnostic bounded automatic checkpoint; zero keeps SQLite default")
    parser.add_argument("--sql-mode", choices=("multi-values", "executemany"), default="multi-values")
    parser.add_argument("--change-index", choices=("production", "full", "mutable"), default="production", help="diagnostic partial index; not a Reader-compatible artifact")
    parser.add_argument("--page-size", type=int, choices=(4096, 8192, 16384), default=8192)
    parser.add_argument("--identity-order", choices=("random", "prepared"), default="random")
    args = parser.parse_args()
    if args.requests < 1 or args.cache_kib < 0 or args.checkpoint_pages < 0:
        parser.error("requests must be positive")
    gc.disable()  # Match ExecutionEngine.open; never a production policy change.
    print(json.dumps(measure(args.requests, args.batch_size, args.cache_kib, args.checkpoint_pages, args.sql_mode, args.change_index, args.page_size, args.identity_order), sort_keys=True))
