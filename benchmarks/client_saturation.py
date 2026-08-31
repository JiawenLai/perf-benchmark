from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass, field
import json
import multiprocessing
from pathlib import Path
import socket
import tempfile
from time import perf_counter

import aiohttp
from aiohttp import web

from perf_benchmark.core.models import Run, Session, Trial, Turn
from perf_benchmark.hooks.contracts import HookContext
from perf_benchmark.hooks.dispatcher import EventDispatcher
from perf_benchmark.hooks.registry import HookRegistry, HookSpec
from perf_benchmark.pipeline.context import RunContext, StageContext
from perf_benchmark.pipeline.execution import ExecutionEngine
from perf_benchmark.pipeline.payloads import PayloadStore, bytes_chunks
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

    async def record(self, fact) -> None:
        if fact.kind == "stream.chunks":
            self.result.chunks += sum(
                self.start_ns <= int(sample[1]) < self.end_ns
                for sample in fact.data["samples"]
            )
        if self.delegate is not None:
            await self.delegate.record(fact)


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


def _server_process(port, ready, chunks, rate, maximum_write_ms) -> None:
    async def complete(request: web.Request) -> web.StreamResponse:
        await request.read()
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        interval = 1.0 / rate
        for _ in range(chunks):
            started = perf_counter()
            await response.write(
                b'data: {"choices":[{"delta":{"content":"xxxxxxxx"}}]}\n\n'
            )
            elapsed_ms = (perf_counter() - started) * 1000
            with maximum_write_ms.get_lock():
                maximum_write_ms.value = max(maximum_write_ms.value, elapsed_ms)
            await asyncio.sleep(interval)
        usage = json.dumps({
            "choices": [],
            "usage": {
                "prompt_tokens": 8,
                "completion_tokens": chunks,
                "total_tokens": chunks + 8,
            },
        }).encode()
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
    result: Result,
    queues: dict[str, asyncio.Queue],
) -> None:
    interval = 0.01
    expected = perf_counter() + interval
    while not stop.is_set():
        await asyncio.sleep(interval)
        current = perf_counter()
        if current >= sample_start:
            result.loop_lag_ms.append(max(0.0, current - expected) * 1000)
            for name, queue in queues.items():
                result.queue_peaks[name] = max(
                    result.queue_peaks.get(name, 0),
                    queue.qsize(),
                )
        expected = current + interval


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
        registry.register(HookSpec("noop", NoopHook, "1", "benchmark noop"))
        hooks = {
            "queue_capacity": 1024,
            "events": {"stream.chunk.received": [{"hook": "noop"}]},
        }
    dispatcher = EventDispatcher(
        run,
        registry,
        hooks,
        HookContext(run.id, run.name, root),
    )
    config = {
        "streaming": {
            "reader_batch_rows": 64,
            "target_batch_bytes": "1MiB",
            "max_batch_bytes": "16MiB",
            "prefetch_batches": 1,
            "memory_limit": "512MB",
        },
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
        PayloadStore(root),
        trial,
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
    monitor = asyncio.create_task(_monitor(stop, sample_start, result, {}))
    connector = aiohttp.TCPConnector(limit=0)
    async with aiohttp.ClientSession(connector=connector) as client:
        async def worker() -> None:
            while perf_counter() < deadline:
                request_started = perf_counter()
                async with client.post(url, json={"model": "benchmark"}) as response:
                    async for data in response.content.iter_any():
                        current = perf_counter()
                        if sample_start <= current < deadline:
                            result.chunks += data.count(b'"content"')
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
        ref = await ctx.payloads.append(
            bytes_chunks(_request_payload()),
            kind="chat.messages-json-seq.v1",
        )
        runtime = OpenAIChatRuntime({"base_url": base_url, "model": "benchmark"})
        await runtime.prepare(run, ctx.for_trial(run, trial))
        sample_start = perf_counter() + warmup
        deadline = sample_start + duration
        result = Result()
        start_ns = int(sample_start * 1e9)
        end_ns = int(deadline * 1e9)
        ctx.measurements = Recorder(result, start_ns, end_ns)
        stop = asyncio.Event()
        queues = {}
        if ctx.payloads._write_queue is not None:
            queues["payload"] = ctx.payloads._write_queue
        monitor = asyncio.create_task(_monitor(stop, sample_start, result, queues))

        async def worker() -> None:
            while perf_counter() < deadline:
                session = _session(ref, turns, output_tokens, trial.id)
                for turn in session.turns:
                    value = await runtime.execute_turn(
                        session,
                        turn,
                        ctx.for_trial(run, trial),
                    )
                    turn.succeed(value.response_payload_ref)
                if turns > 1:
                    await ctx.payloads.release_session(session.id)
                result.requests += sum(
                    start_ns <= int(
                        turn.measurements.request.started_ns or 0
                    )
                    and int(
                        turn.measurements.request.stream_finished_ns or 0
                    ) < end_ns
                    for turn in session.turns
                )

        try:
            await asyncio.gather(*(worker() for _ in range(concurrency)))
        finally:
            stop.set()
            await monitor
            await runtime.close()
            await ctx.events.close()
            await ctx.payloads.close()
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
        run.start()
        trial = Trial(id="trial", parameters={"concurrency": concurrency})
        run.register_trial(trial)
        trial.start()
        ctx = _context(root, run, trial, concurrency)
        database = root / "results.db"
        ctx.config["pipeline"]["saver"]["settings"] = {"path": str(database)}
        metrics_runtime = await StandardMetrics().bind(
            run,
            StageContext(ctx, "metrics", "standard", {}),
        )
        collector = await metrics_runtime.open_trial(trial)
        ctx.measurements = collector
        sink = await SQLiteSaver().open(
            run,
            StageContext(ctx, "saver", "sqlite", {"path": str(database)}),
        )
        await sink.write_trial(trial)
        ref = await ctx.payloads.append(
            bytes_chunks(_request_payload()),
            kind="chat.messages-json-seq.v1",
        )
        runtime = OpenAIChatRuntime({"base_url": base_url, "model": "benchmark"})
        engine = ExecutionEngine(
            run,
            runtime,
            collector,
            sink,
            ctx.for_trial(run, trial),
        )
        await engine.open()
        sample_start = perf_counter() + warmup
        deadline = sample_start + duration
        result = Result()
        start_ns = int(sample_start * 1e9)
        end_ns = int(deadline * 1e9)
        ctx.measurements = Recorder(result, start_ns, end_ns, collector)
        stop = asyncio.Event()
        monitor = asyncio.create_task(_monitor(
            stop,
            sample_start,
            result,
            {
                "metrics": metrics_runtime.writer.queue,
                "saver": sink.writer.queue,
            },
        ))

        async def worker() -> None:
            while perf_counter() < deadline:
                session = _session(ref, 2, output_tokens, trial.id)
                await engine.run(session)
                result.requests += sum(
                    start_ns <= int(
                        turn.measurements.request.started_ns or 0
                    )
                    and int(
                        turn.measurements.request.stream_finished_ns or 0
                    ) < end_ns
                    for turn in session.turns
                )

        try:
            await asyncio.gather(*(worker() for _ in range(concurrency)))
            await engine.close("completed")
            points = await collector.finalize(trial)
            async for batch in collector.iter_turn_results(trial.id):
                await sink.write_turn_batch(batch)
            await collector.release_trial(trial.id)
            await sink.write_trial(trial)
            await sink.write_metric_points(points)
            run.observe_trial(trial)
            run.finish()
            await sink.finalize(run)
        finally:
            stop.set()
            await monitor
            await collector.close()
            await metrics_runtime.close()
            await sink.close()
            await ctx.events.close()
            await ctx.payloads.close()
        return result


async def _run(args) -> None:
    port = _free_port()
    ready = multiprocessing.Event()
    maximum_write_ms = multiprocessing.Value("d", 0.0)
    process = multiprocessing.Process(
        target=_server_process,
        args=(port, ready, args.chunks, args.rate, maximum_write_ms),
        daemon=True,
    )
    process.start()
    if not ready.wait(timeout=10):
        process.terminate()
        raise RuntimeError("benchmark SSE server did not start")
    base_url = f"http://127.0.0.1:{port}"
    request_url = f"{base_url}/v1/chat/completions"
    scenarios = (
        ("raw", "single", "multi", "full", "hook")
        if args.scenario == "all"
        else (args.scenario,)
    )
    try:
        for concurrency in args.concurrency:
            for scenario in scenarios:
                if scenario == "hook" and concurrency != 1000:
                    continue
                with maximum_write_ms.get_lock():
                    maximum_write_ms.value = 0.0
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
                chunks_s = result.chunks / args.duration
                target = concurrency * args.rate
                queues = ",".join(
                    f"{name}:{value}"
                    for name, value in sorted(result.queue_peaks.items())
                ) or "none"
                print(
                    f"scenario={scenario} concurrency={concurrency} "
                    f"requests_s={result.requests / args.duration:.2f} "
                    f"chunks_s={chunks_s:.2f} target_pct={chunks_s / target:.3f} "
                    f"loop_lag_p99_ms={_percentile(result.loop_lag_ms, 0.99):.3f} "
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
    parser.add_argument(
        "--concurrency", type=int, nargs="+", default=[500, 1000, 2000]
    )
    parser.add_argument("--warmup", type=float, default=5.0)
    parser.add_argument("--duration", type=float, default=20.0)
    parser.add_argument("--chunks", type=int, default=64)
    parser.add_argument("--rate", type=float, default=20.0)
    args = parser.parse_args()
    if min(args.concurrency) <= 0 or min(
        args.warmup, args.duration, args.chunks, args.rate
    ) <= 0:
        parser.error("all benchmark values must be positive")
    asyncio.run(_run(args))


if __name__ == "__main__":
    main()
