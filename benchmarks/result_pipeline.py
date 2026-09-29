"""Replay deterministic body-free facts through Metrics -> Saver, without HTTP.

Admission waits for both queues, so this measures drainable throughput rather than
proving HTTP concurrency capacity. The SQLite file is temporary diagnostic data.
"""

from __future__ import annotations

from perf_benchmark.pipeline.results.metrics import MetricsRuntime
from perf_benchmark.pipeline.results.saver import SaverRuntime


import argparse
import asyncio
from collections import Counter
from contextlib import AsyncExitStack
from dataclasses import fields
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from time import perf_counter, process_time

from perf_benchmark.core.models import Run, Session, Trial
from perf_benchmark.pipeline.context import MetricsContext, SaverContext
from perf_benchmark.pipeline.results.measurement import AttemptFact, OccupancyFact, SessionFact, TurnFact
from perf_benchmark.plugins.metrics.standard import StandardMetrics
from perf_benchmark.plugins.saver.sqlite import SQLiteSaver
from perf_benchmark.runtime.cancellation import CancellationToken


def facts(count):
    """One Session/Turn/Attempt, four output events and six occupancy changes."""
    for i in range(count):
        start = 1_000_000_000 + i * 1_000_000
        end = start + 200_000
        session, turn = f"session-{i}", f"turn-{i}"
        yield OccupancyFact("trial", "active_sessions", start, 1)
        yield OccupancyFact("trial", "request_pending", start, 1)
        yield OccupancyFact("trial", "request_pending", start, 0)
        yield OccupancyFact("trial", "in_flight", start, 1)
        samples = tuple((j + 1, start + (j + 1) * 50_000, 1) for j in range(4))
        record = TurnFact(
            trial_id="trial", id=turn, session_id=session, ordinal=0, status="succeeded",
            started_at=None, finished_at=None, error=None, estimated_input_tokens=8,
            reference_output_tokens=None, requested_output_tokens=4,
            usage={"prompt_tokens": 8, "completion_tokens": 4}, metadata={},
            response_samples=samples, target_ns=start, offered_ns=start, admitted_ns=start,
            turn_started_ns=start, turn_completed_ns=end, attempts=1, response_mode="stream",
            request_ns=start, first_ns=samples[0][1], last_ns=end, response_completed_ns=end,
            http_status=200, output_event_count=4, output_chars=4, finish_reason="stop",
        )
        yield OccupancyFact("trial", "in_flight", end, 0)
        yield AttemptFact(**{field.name: getattr(record, field.name) for field in fields(TurnFact)})
        yield record
        yield OccupancyFact("trial", "active_sessions", end, 0)
        yield SessionFact(session, "trial", i, "succeeded", None, None, None, {}, 1,
                          start, start, start, start, end, 1)


async def replay(count, profile=False):
    # Build identical immutable facts before timing the consumers.
    records = tuple(facts(count))
    kinds = dict(Counter(type(item).__name__ for item in records))
    token = CancellationToken()
    run = Run(id="run", name="result-pipeline-replay")
    trial = Trial(id="trial", name="replay")
    run.register_trial(trial)
    with TemporaryDirectory(prefix="result-pipeline-replay-") as directory:
        path = Path(directory) / "results.db"
        async with AsyncExitStack() as stack:
            saver = await SaverRuntime.create(SQLiteSaver({"path": str(path)}), run,
                                               SaverContext(Path(directory), token))
            stack.push_async_callback(saver.close)
            metrics = await MetricsRuntime.create(StandardMetrics({}), MetricsContext(token, 1),
                                                  publish_results=saver.write_results, wait_for_results=saver.wait_for_headroom)
            stack.push_async_callback(metrics.close)
            await saver.write_trial(trial)
            for i in range(count):
                await saver.writer.wait_for_headroom()
                await saver.write_session(Session(id=f"session-{i}", trial_id=trial.id, turns=[]))
            await saver.writer.flush()
            diagnostics = {}
            async with AsyncExitStack() as sampling:
                if profile:
                    from benchmarks.result_diagnostics import start, stop
                    profiler = await saver.writer.call(start, saver)

                    async def capture():
                        diagnostics.update(await saver.writer.call(stop, profiler, saver, after_error=True))
                    sampling.push_async_callback(capture)
                started, cpu = perf_counter(), process_time()
                peaks = {"metrics": 0, "saver": 0}
                for offset in range(0, len(records), 100):
                    await metrics.writer.wait_for_headroom()
                    await saver.writer.wait_for_headroom()
                    metrics.writer.submit_many(records[offset:offset + 100])
                    for name, writer in (("metrics", metrics.writer), ("saver", saver.writer)):
                        peaks[name] = max(peaks[name], writer.queue.qsize())
                await metrics.writer.flush()
                await metrics.writer.call(lambda: metrics.backend._flush_pending(force=True))
                await saver.writer.flush()
                elapsed, cpu = perf_counter() - started, process_time() - cpu
            persisted = await asyncio.to_thread(read_counts, path)
            assert persisted == {name: count for name in ("turns", "attempts", "sessions")}, persisted
        return {"requests": count, "facts": len(records), "fact_types": kinds,
                "seconds": elapsed, "cpu_seconds": cpu, "requests_s": count / elapsed,
                "facts_s": len(records) / elapsed, "sampled_queue_peaks": peaks,
                "persisted": persisted, "http_capacity_claim": False, "diagnostics": diagnostics}


def read_counts(path):
    with sqlite3.connect(path) as connection:
        return {table: connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                for table in ("turns", "attempts", "sessions")}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", type=int, default=10_000)
    parser.add_argument("--profile", action="store_true")
    args = parser.parse_args()
    if args.requests <= 0:
        parser.error("requests must be positive")
    print(json.dumps(asyncio.run(replay(args.requests, args.profile)), sort_keys=True))
