from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass, field
import gc
import json
import multiprocessing
from pathlib import Path
import socket
import sqlite3
import tempfile
from time import perf_counter

import aiohttp
from aiohttp import web
import uvloop

from perf_benchmark.core.models import Run, Session, Trial, Turn
from perf_benchmark.hooks.contracts import HookContext
from perf_benchmark.hooks.dispatcher import EventDispatcher
from perf_benchmark.hooks.registry import HookRegistry, HookSpec
from perf_benchmark.pipeline.context import RunContext
from perf_benchmark.pipeline.execution import ExecutionEngine
from perf_benchmark.pipeline.payloads import BlobStore
from perf_benchmark.plugins.executor.openai_chat.runtime import OpenAIChatRuntime
from perf_benchmark.plugins.metrics.standard import StandardMetrics
from perf_benchmark.plugins.saver.sqlite import SQLiteSaver
from perf_benchmark.runtime.cancellation import CancellationToken


@dataclass(slots=True)
class Result:
    requests: int = 0
    chunks: int = 0
    loop_lag_ms: list[float] = field(default_factory=list)
    queue_peaks: dict[str, int] = field(default_factory=dict)
    queue_full_samples: dict[str, int] = field(default_factory=dict)
    monitor_samples: int = 0
    in_flight_sum: int = 0
    committed_turns_during_run: int = 0


class Recorder:
    def __init__(
        self,
        result: Result,
        start_ns: int,
        end_ns: int,
        delegate=None,
    ) -> None:
        self.result = result
        self.start_ns = start_ns
        self.end_ns = end_ns
        self.delegate = delegate

    def attach_response(self, trace) -> None:
        samples = trace.samples
        if samples and self.start_ns <= int(samples[0][1]) and int(samples[-1][1]) < self.end_ns:
            self.result.chunks += len(samples)
        else:
            self.result.chunks += sum(
                self.start_ns <= int(sample[1]) < self.end_ns for sample in samples
            )
        if self.delegate is not None:
            self.delegate.attach_response(trace)

    def record_turn(self, turn) -> None:
        if self.delegate is not None:
            self.delegate.record_turn(turn)

    def record_session(self, session) -> None:
        if self.delegate is not None:
            self.delegate.record_session(session)

    def record_occupancy(self, kind, at_ns, value) -> None:
        if self.delegate is not None:
            self.delegate.record_occupancy(kind, at_ns, value)


class NoopHook:
    def __init__(self, settings) -> None:
        del settings

    async def handle(self, event, payload, ctx):
        del event, ctx
        return payload


def _free_port() -> int:
    with socket.socket() as stream:
        stream.bind(("127.0.0.1", 0))
        return int(stream.getsockname()[1])


def _server_process(
    port,
    ready,
    chunks,
    rate,
    maximum_write_ms,
    write_phase=None,
    write_phase_stats=None,
) -> None:
    async def complete(request: web.Request) -> web.StreamResponse:
        await request.read()
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        interval = 1.0 / rate
        for _ in range(chunks):
            started = perf_counter()
            await response.write(b'data: {"choices":[{"delta":{"content":"xxxxxxxx"}}]}\n\n')
            elapsed_ms = (perf_counter() - started) * 1000
            with maximum_write_ms.get_lock():
                maximum_write_ms.value = max(maximum_write_ms.value, elapsed_ms)
            if write_phase is not None and write_phase_stats is not None:
                phase = write_phase.value
                if phase in (0, 1):
                    offset = phase * 3
                    with write_phase_stats.get_lock():
                        write_phase_stats[offset] += 1
                        write_phase_stats[offset + 1] += elapsed_ms
                        write_phase_stats[offset + 2] = max(
                            write_phase_stats[offset + 2], elapsed_ms
                        )
            await asyncio.sleep(interval)
        usage = json.dumps(
            {
                "choices": [],
                "usage": {
                    "prompt_tokens": 8,
                    "completion_tokens": chunks,
                    "total_tokens": chunks + 8,
                },
            }
        ).encode()
        await response.write(b"data: " + usage + b"\n\n")
        await response.write(b"data: [DONE]\n\n")
        return response

    async def started(app: web.Application) -> None:
        del app
        ready.set()

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    app.on_startup.append(started)
    web.run_app(
        app,
        host="127.0.0.1",
        port=port,
        backlog=4096,
        handle_signals=False,
        print=None,
    )


def _percentile(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(len(ordered) * ratio))
    return ordered[index]


async def _monitor(
    stop: asyncio.Event,
    sample_start: float,
    sample_end: float,
    result: Result,
    queues: dict[str, asyncio.Queue],
    active_requests,
) -> None:
    interval = 0.01
    expected = perf_counter() + interval
    while not stop.is_set():
        await asyncio.sleep(interval)
        current = perf_counter()
        if sample_start <= current < sample_end:
            result.monitor_samples += 1
            result.in_flight_sum += active_requests()
            result.loop_lag_ms.append(max(0.0, current - expected) * 1000)
            for name, queue in queues.items():
                result.queue_peaks[name] = max(
                    result.queue_peaks.get(name, 0),
                    queue.qsize(),
                )
                if queue.full():
                    result.queue_full_samples[name] = result.queue_full_samples.get(name, 0) + 1
        expected = current + interval


async def _write_phases(phase, warmup: float, duration: float) -> None:
    phase.value = -1
    await asyncio.sleep(warmup)
    phase.value = 0
    await asyncio.sleep(duration / 2)
    phase.value = 1
    await asyncio.sleep(duration / 2)
    phase.value = -1


def _request_payload() -> bytes:
    return json.dumps(
        {"role": "user", "content": "benchmark"},
        separators=(",", ":"),
    ).encode()


def _session(ref, turns: int, output_tokens: int, trial_id: str | None = None):
    session = Session(
        trial_id=trial_id,
        turns=[
            Turn(
                request_payload_ref=ref,
                reference_output_tokens=output_tokens,
            )
            for _ in range(turns)
        ],
    )
    session.link()
    return session


def _context(
    root: Path,
    run: Run,
    trial: Trial,
    concurrency: int,
    *,
    hook: bool = False,
) -> RunContext:
    registry = HookRegistry()
    hooks: dict = {}
    if hook:
        registry.register(HookSpec("noop", NoopHook, "benchmark noop"))
        hooks = {
            "queue_capacity": 1024,
            "events": {"request.completed": [{"hook": "noop"}]},
        }
    dispatcher = EventDispatcher(
        run,
        registry,
        hooks,
        HookContext(run.id, run.name, root),
    )
    config = {
        "pipeline": {
            "scheduler": {
                "plugin": "closed_loop",
                "settings": {"concurrency": concurrency},
            },
            "metrics": {"plugin": "standard", "settings": {}},
            "saver": {"plugin": "sqlite", "settings": {}},
        },
    }
    return RunContext(
        run.id,
        run.name,
        config,
        root,
        dispatcher,
        CancellationToken(),
        BlobStore(),
    )


async def _raw_case(
    url: str,
    concurrency: int,
    warmup: float,
    duration: float,
) -> Result:
    sample_start = perf_counter() + warmup
    deadline = sample_start + duration
    result = Result()
    stop = asyncio.Event()
    active_requests = 0
    monitor = asyncio.create_task(
        _monitor(
            stop,
            sample_start,
            deadline,
            result,
            {},
            lambda: active_requests,
        )
    )
    connector = aiohttp.TCPConnector(limit=0)
    async with aiohttp.ClientSession(connector=connector) as client:

        async def worker() -> None:
            nonlocal active_requests
            while perf_counter() < deadline:
                request_started = perf_counter()
                active_requests += 1
                try:
                    async with client.post(url, json={"model": "benchmark"}) as response:
                        async for data in response.content.iter_any():
                            current = perf_counter()
                            if sample_start <= current < deadline:
                                result.chunks += data.count(b'"content"')
                finally:
                    active_requests -= 1
                completed = perf_counter()
                if sample_start <= request_started and completed < deadline:
                    result.requests += 1

        await asyncio.gather(*(worker() for _ in range(concurrency)))
    stop.set()
    await monitor
    return result


async def _runtime_case(
    base_url: str,
    concurrency: int,
    warmup: float,
    duration: float,
    turns: int,
    output_tokens: int,
    *,
    hook: bool = False,
) -> Result:
    with tempfile.TemporaryDirectory(prefix="client-saturation-") as value:
        root = Path(value)
        run = Run(name="client-saturation")
        trial = Trial(id="trial", parameters={"concurrency": concurrency})
        run.register_trial(trial)
        ctx = _context(root, run, trial, concurrency, hook=hook)
        ref = ctx.payloads.append(_request_payload())
        ctx.payloads.seal()
        runtime = OpenAIChatRuntime(
            {"base_url": base_url, "model": "benchmark"},
            concurrency,
        )
        trial_ctx = ctx.for_trial(run, trial)
        await runtime.prepare(run, trial_ctx)
        sample_start = perf_counter() + warmup
        deadline = sample_start + duration
        result = Result()
        start_ns = int(sample_start * 1e9)
        end_ns = int(deadline * 1e9)
        trial_ctx.measurements = Recorder(result, start_ns, end_ns)
        stop = asyncio.Event()
        active_requests = 0
        monitor = asyncio.create_task(
            _monitor(
                stop,
                sample_start,
                deadline,
                result,
                {f"decoder-{index}": queue for index, queue in enumerate(runtime.decoder.queues)},
                lambda: active_requests,
            )
        )

        async def worker() -> None:
            nonlocal active_requests
            while perf_counter() < deadline:
                session = _session(ref, turns, output_tokens, trial.id)
                live_history: dict[str, bytes] = {}
                for turn in session.turns:
                    prepared = None
                    active_requests += 1
                    try:
                        prepared = await runtime.prepare_turn(
                            session,
                            turn,
                            live_history,
                            trial_ctx,
                        )
                        value = await runtime.execute_turn(
                            session,
                            turn,
                            prepared,
                            trial_ctx,
                        )
                    finally:
                        prepared = None
                        active_requests -= 1
                    if value.continuation_payload is not None:
                        live_history[turn.id] = value.continuation_payload
                    turn.succeed()
                live_history.clear()
                result.requests += sum(
                    start_ns <= int(turn.measurements.request.started_ns or 0)
                    and int(turn.measurements.request.response_completed_ns or 0) < end_ns
                    for turn in session.turns
                )

        try:
            await asyncio.gather(*(worker() for _ in range(concurrency)))
        finally:
            stop.set()
            await monitor
            await runtime.close()
            await ctx.events.close()
            ctx.payloads.close()
        return result


async def _full_case(
    base_url: str,
    concurrency: int,
    warmup: float,
    duration: float,
    output_tokens: int,
) -> Result:
    with tempfile.TemporaryDirectory(prefix="client-saturation-full-") as value:
        root = Path(value)
        run = Run(name="client-saturation-full")
        run.prepare()
        run.start()
        trial = Trial(id="trial", parameters={"concurrency": concurrency})
        run.register_trial(trial)
        trial.start()
        ctx = _context(root, run, trial, concurrency)
        database = root / "results.db"
        ctx.config["pipeline"]["saver"]["settings"] = {"path": str(database)}
        sink = await SQLiteSaver().open(
            run,
            ctx.stage("saver"),
        )
        metrics_runtime = await StandardMetrics().bind(
            run,
            ctx.stage("metrics"),
            publish_results=sink.write_results,
        )
        collector = await metrics_runtime.open_trial(trial)
        trial_ctx = ctx.for_trial(run, trial, collector)
        await sink.write_trial(trial)
        ref = ctx.payloads.append(_request_payload())
        ctx.payloads.seal()
        runtime = OpenAIChatRuntime(
            {"base_url": base_url, "model": "benchmark"},
            concurrency,
        )
        engine = ExecutionEngine(
            run,
            runtime,
            collector,
            sink,
            trial_ctx,
        )
        await engine.open()
        engine.open_ready_window(concurrency)
        sample_start = perf_counter() + warmup
        deadline = sample_start + duration
        result = Result()
        start_ns = int(sample_start * 1e9)
        end_ns = int(deadline * 1e9)
        trial_ctx.measurements = Recorder(result, start_ns, end_ns, collector)

        async def sample_committed_turns():
            await asyncio.sleep(warmup + duration / 2)

            def count():
                connection = sqlite3.connect(database)
                try:
                    return connection.execute("SELECT count(*) FROM turns").fetchone()[0]
                finally:
                    connection.close()

            result.committed_turns_during_run = await asyncio.to_thread(count)

        persistence_sample = asyncio.create_task(sample_committed_turns())
        stop = asyncio.Event()
        active_requests = 0
        monitor = asyncio.create_task(
            _monitor(
                stop,
                sample_start,
                deadline,
                result,
                {
                    "metrics": metrics_runtime.writer.queue,
                    "saver": sink.writer.queue,
                    **{
                        f"decoder-{index}": queue
                        for index, queue in enumerate(runtime.decoder.queues)
                    },
                },
                lambda: active_requests,
            )
        )

        async def worker() -> None:
            nonlocal active_requests
            while perf_counter() < deadline:
                session = _session(ref, 2, output_tokens, trial.id)
                active_requests += 1
                try:
                    await engine.prepare_session(session)
                    await engine.run(session)
                finally:
                    active_requests -= 1
                result.requests += sum(
                    start_ns <= int(turn.measurements.request.started_ns or 0)
                    and int(turn.measurements.request.response_completed_ns or 0) < end_ns
                    for turn in session.turns
                )

        try:
            await asyncio.gather(*(worker() for _ in range(concurrency)))
            await engine.close()
            trial.finish()
            points = await collector.finalize(trial)
            await sink.write_trial(trial)
            await sink.write_metric_points(points)
            run.observe_trial(trial)
            run.finish()
            await sink.finalize(run)
        finally:
            await persistence_sample
            stop.set()
            await monitor
            await collector.close()
            await metrics_runtime.close()
            await sink.close()
            await ctx.events.close()
            ctx.payloads.close()
        return result


async def _run(args) -> None:
    port = _free_port()
    ready = multiprocessing.Event()
    maximum_write_ms = multiprocessing.Value("d", 0.0)
    write_phase = multiprocessing.Value("i", -1)
    write_phase_stats = multiprocessing.Array("d", 6)
    process = multiprocessing.Process(
        target=_server_process,
        args=(
            port,
            ready,
            args.chunks,
            args.rate,
            maximum_write_ms,
            write_phase,
            write_phase_stats,
        ),
        daemon=True,
    )
    process.start()
    if not ready.wait(timeout=10):
        process.terminate()
        raise RuntimeError("benchmark SSE server did not start")
    base_url = f"http://127.0.0.1:{port}"
    request_url = f"{base_url}/v1/chat/completions"
    scenarios = (
        ("raw", "single", "multi", "full", "hook") if args.scenario == "all" else (args.scenario,)
    )
    try:
        for concurrency in args.concurrency:
            for scenario in scenarios:
                gc.collect()
                with maximum_write_ms.get_lock():
                    maximum_write_ms.value = 0.0
                with write_phase_stats.get_lock():
                    for index in range(len(write_phase_stats)):
                        write_phase_stats[index] = 0.0
                phase_task = asyncio.create_task(
                    _write_phases(write_phase, args.warmup, args.duration)
                )
                try:
                    if scenario == "raw":
                        result = await _raw_case(
                            request_url, concurrency, args.warmup, args.duration
                        )
                    elif scenario in {"single", "multi", "hook"}:
                        result = await _runtime_case(
                            base_url,
                            concurrency,
                            args.warmup,
                            args.duration,
                            2 if scenario == "multi" else 1,
                            args.chunks,
                            hook=scenario == "hook",
                        )
                    else:
                        result = await _full_case(
                            base_url,
                            concurrency,
                            args.warmup,
                            args.duration,
                            args.chunks,
                        )
                finally:
                    await phase_task
                chunks_s = result.chunks / args.duration
                target = concurrency * args.rate
                queues = (
                    ",".join(
                        f"{name}:{value}/full={result.queue_full_samples.get(name, 0)}"
                        for name, value in sorted(result.queue_peaks.items())
                    )
                    or "none"
                )
                average_in_flight = (
                    result.in_flight_sum / result.monitor_samples if result.monitor_samples else 0.0
                )
                early_count, early_total, _ = write_phase_stats[:3]
                late_count, late_total, _ = write_phase_stats[3:]
                record = {
                    "scenario": scenario,
                    "concurrency": concurrency,
                    "requests_s": result.requests / args.duration,
                    "chunks_s": chunks_s,
                    "target_pct": chunks_s / target,
                    "loop_lag_p99_ms": _percentile(result.loop_lag_ms, 0.99),
                    "average_in_flight": average_in_flight,
                    "server_write_max_ms": maximum_write_ms.value,
                    "server_write_early_average_ms": (
                        early_total / early_count if early_count else None
                    ),
                    "server_write_late_average_ms": (
                        late_total / late_count if late_count else None
                    ),
                    "queue_peaks": dict(result.queue_peaks),
                    "committed_turns_during_run": result.committed_turns_during_run,
                    "queue_full_ratios": {
                        name: count / result.monitor_samples
                        for name, count in result.queue_full_samples.items()
                    },
                }
                if args.json:
                    print(json.dumps(record, separators=(",", ":")))
                else:
                    print(
                        f"scenario={scenario} concurrency={concurrency} "
                        f"requests_s={record['requests_s']:.2f} "
                        f"chunks_s={chunks_s:.2f} target_pct={chunks_s / target:.3f} "
                        f"loop_lag_p99_ms={record['loop_lag_p99_ms']:.3f} "
                        f"average_in_flight={average_in_flight:.3f} "
                        f"server_write_max_ms={maximum_write_ms.value:.3f} "
                        f"queue_peaks={queues}"
                    )
    finally:
        process.terminate()
        process.join(timeout=5)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--scenario",
        choices=("all", "raw", "single", "multi", "full", "hook"),
        default="all",
    )
    parser.add_argument("--concurrency", type=int, nargs="+", default=[500, 1000, 2000])
    parser.add_argument("--warmup", type=float, default=5.0)
    parser.add_argument("--duration", type=float, default=20.0)
    parser.add_argument("--chunks", type=int, default=64)
    parser.add_argument("--rate", type=float, default=20.0)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if min(args.concurrency) <= 0 or min(args.warmup, args.duration, args.chunks, args.rate) <= 0:
        parser.error("all benchmark values must be positive")
    uvloop.run(_run(args))


if __name__ == "__main__":
    main()
