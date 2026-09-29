"""Single-owner Metrics/Saver throughput; no queues or IPC, diagnostic only."""
import argparse
import json
import gc
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter, process_time
from types import SimpleNamespace

from benchmarks.result_pipeline import events, read_counts
from perf_benchmark.core.models import Run, Session, Trial
from perf_benchmark.pipeline.context import SaverContext
from perf_benchmark.pipeline.contracts.results import RunRecord, SessionResultRecord
from perf_benchmark.pipeline.results.metrics import _MetricProcessor
from perf_benchmark.pipeline.results.saver import SaverRuntime, _snapshot, _trial_records
from perf_benchmark.plugins.metrics.standard import StandardMetrics
from perf_benchmark.plugins.saver.sqlite import SQLiteSaver
from perf_benchmark.runtime.cancellation import CancellationToken


def measure(count, batch_size, identity_order="random"):
    source = tuple(events(count, identity_order))
    run, trial = Run(id="run", name="owner-probe"), Trial(id="trial", name="fixture")
    run.register_trial(trial)
    with TemporaryDirectory(prefix="result-owner-") as directory:
        path = Path(directory) / "results.db"
        sink = SQLiteSaver({"path": str(path)}).create_backend(
            _snapshot(RunRecord, run), SaverContext(Path(directory), CancellationToken()))
        processor = _MetricProcessor(StandardMetrics({}).create_backend(seed=1))
        runtime = SaverRuntime.__new__(SaverRuntime)
        runtime.run = run
        pending = []
        def publish(records):
            pending.extend(records)
            while len(pending) >= batch_size:
                sink.write_batch(tuple(pending[:batch_size]))
                del pending[:batch_size]
        runtime.writer = SimpleNamespace(submit_many=publish)
        sink.open()
        processor.open()
        try:
            sink.write_batch(tuple(_trial_records(trial, None)))
            batch = []
            started, cpu = perf_counter(), process_time()
            for event in source:
                if isinstance(event, Session):
                    publish((_snapshot(SessionResultRecord, event, turn_count=1),))
                else:
                    batch.append(event)
                if len(batch) == batch_size:
                    result = processor.write_batch(tuple(batch))
                    if result is not None:
                        runtime.write_results(result)
                    batch.clear()
            if batch:
                result = processor.write_batch(tuple(batch))
                if result is not None:
                    runtime.write_results(result)
            processor.backend._flush_pending(force=True)
            sink.write_batch(tuple(pending))
            elapsed, cpu = perf_counter() - started, process_time() - cpu
            counts = read_counts(path)
            assert counts == dict(turns=count, attempts=count, sessions=count)
        finally:
            processor.close()
            sink.close()
    return dict(identity_order=identity_order, requests=count, batch_size=batch_size, seconds=elapsed, cpu_seconds=cpu,
                requests_s=count / elapsed, persisted=counts, http_capacity_claim=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", type=int, default=30000)
    parser.add_argument("--batch-size", type=int, choices=(100, 256, 512, 1024), default=100)
    parser.add_argument("--identity-order", choices=("random", "random-wide", "ordered", "prepared"), default="random", help="diagnostic ID locality; ordered is not a UUID implementation")
    args = parser.parse_args()
    if args.requests < 1:
        parser.error("requests must be positive")
    gc.disable()  # Match ExecutionEngine.open; never a production policy change.
    print(json.dumps(measure(args.requests, args.batch_size, args.identity_order), sort_keys=True))
