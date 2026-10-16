"""Opt-in, process-isolated client measurements; no production telemetry changes."""

from __future__ import annotations

from perf_benchmark.pipeline.results.metrics import MetricsRuntime
from perf_benchmark.pipeline.results.saver import SaverRuntime


from perf_benchmark.core.profiles import Continuation

import argparse
import asyncio
from contextlib import AsyncExitStack, ExitStack, contextmanager, suppress
import cProfile
import gc
from hashlib import sha256
from dataclasses import asdict, dataclass, field, replace
from importlib.metadata import version
from itertools import count
from uuid import uuid4
import json
import multiprocessing as mp
import os
from pathlib import Path
import platform
import pstats
import resource
import select
import signal
import sqlite3
import subprocess
import sys
import tempfile
from threading import get_ident
from time import perf_counter_ns, process_time_ns, thread_time_ns
from typing import cast
from collections.abc import Mapping
from perf_benchmark.pipeline.contracts import MetricsPlugin, SaverPlugin
from perf_benchmark.runtime.http.request import HttpRequestPlugin
from perf_benchmark.pipeline.scheduling.mechanics import SchedulerBase
from perf_benchmark.pipeline.registry import StageBinding

import aiohttp
import orjson
import uvloop

from perf_benchmark.core.models import Run, Session, Trial, Turn
from perf_benchmark.core.lifecycle import (
    SCHEDULER_WORKER_STARTED,
)
from perf_benchmark.pipeline.hooks import HookContext, HookRegistry, HookSpec
from perf_benchmark.runtime.events import EventDispatcher
from perf_benchmark.pipeline.context import (
    ExecutorContext, MetricsContext, RunContext, SaverContext, SchedulerContext,
)
from perf_benchmark.pipeline.contracts.executor import (
    AttemptInput,
    AttemptPlan,
    ExecutorTrial,
)
from perf_benchmark.pipeline.contracts.facts import TrialFact, TrialSchedulingFact
from perf_benchmark.pipeline.contracts.scheduler import TrialExecution
from perf_benchmark.pipeline.execution.engine import ExecutionEngine
from perf_benchmark.pipeline.preparation.payloads import BlobStore
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmarks.raw_http import HttpTransport
from perf_benchmark.runtime.http.rust_executor import RustHttpExecutorRuntime
from perf_benchmark.runtime.attempt import AttemptSignal
from perf_benchmark.pipeline.execution.engine import emit_attempt_observations
from perf_benchmark.pipeline.scheduling.mechanics import run_workload
from perf_benchmark.plugins import create_registry
from perf_benchmark.runtime.cancellation import CancellationToken

TEXT = "\u4f60abcdefg"
EVENT_LINE = b"data: " + orjson.dumps({"choices": [{"delta": {"content": TEXT}}]})
EVENT = EVENT_LINE + b"\n\n"
EMPTY_EVENT = b'data: {"choices":[{"delta":{"role":"assistant","content":""}}]}\n\n'
SCENARIOS = ("native", "raw", "single", "multi", "full", "hook")


def percentile(values, ratio=0.99):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * ratio))]


def overlap_ns(start, end, window_start, window_end):
    return max(0, min(end, window_end) - max(start, window_start))


def resident_mib():
    # Called only before the measurement window and after resource cleanup.
    from psutil import Process
    return Process().memory_info().rss / 1024**2


class RawFramer:
    """Count the known fixture's complete records, not substrings in TCP buffers."""

    def __init__(self):
        self.tail = b""
        self.events = 0
        self.usage = None
        self.done = False

    def feed(self, data):
        if not self.tail and not self.done and data == EVENT:
            self.events += 1
            return 1
        parts = (self.tail + data).split(b"\n")
        self.tail = parts.pop()
        count = 0
        for line in parts:
            line = line.rstrip(b"\r")
            if self.done or not line or line.startswith(b":"):
                continue
            if line == EVENT_LINE:
                count += 1
                self.events += 1
            elif line == b"data: [DONE]":
                self.done = True
            elif line.startswith(b"data:"):
                value = orjson.loads(line[5:])
                if "error" in value:
                    raise RuntimeError("fixture stream error")
                if "usage" in value:
                    self.usage = value["usage"]
                elif value.get("choices") != [{"delta": {"role": "assistant", "content": ""}}]:
                    raise ValueError("unexpected fixture event")
        return count

    def finish(self, expected):
        if self.tail.strip() or not self.done or self.events != expected:
            raise ValueError("incomplete fixture stream")
        if self.usage is None or self.usage.get("completion_tokens") != expected:
            raise ValueError("incorrect fixture usage")


@dataclass
class Result:
    start: int = 0
    end: int = 0
    events: int = 0
    chars: int = 0
    reads: int = 0
    bytes: int = 0
    http_ns: int = 0
    http_requests: int = 0
    requests: int = 0
    request_starts: int = 0
    succeeded: int = 0
    failed: int = 0
    cancelled: int = 0
    accuracy_errors: int = 0
    committed: int = 0
    committed_after: int = 0
    formal_records_after: dict = field(default_factory=dict)
    last_final_turn_response_ns: int = 0
    fatal: str | None = None
    lag: list = field(default_factory=list)
    loop_lag_diagnostics: dict = field(default_factory=lambda: {
        "sample_count": 0, "max_ms": None, "max_sample": None, "last_sample": None,
    })
    scheduler_lag_phases: dict = field(default_factory=lambda: {
        phase: {"count": 0, "max_ms": None, "max_sample": None}
        for phase in ("warmup", "measurement", "drain")
    })
    ttft: list = field(default_factory=list)
    tpot: list = field(default_factory=list)
    e2e: list = field(default_factory=list)
    peaks: dict = field(default_factory=dict)
    rss_samples: list = field(default_factory=list)
    profile_samples: dict = field(
        default_factory=dict
    )
    writer_records: dict = field(default_factory=dict)
    writer_history: list = field(default_factory=list)
    capacity_history: list = field(default_factory=list)
    trial_validity: dict | None = None
    cpu_start: int = 0
    cpu_end: int = 0
    loop_cpu_start: int = 0
    loop_cpu_end: int = 0
    rss_initial: float = 0
    transport_outcomes: dict = field(
        default_factory=lambda: {"started": 0, "succeeded": 0, "failed": 0, "cancelled": 0}
    )
    body_sizes: set = field(default_factory=set)
    cleanup_errors: list = field(default_factory=list)
    request_errors: dict = field(default_factory=dict)
    first_body_sha256: str | None = None
    start_notifications: int = 0
    notification_lag_max_ns: int = 0
    notification_phases: dict = field(default_factory=lambda: {
        phase: {"count": 0, "max_lag_ns": 0} for phase in ("warmup", "measurement", "drain")
    })

    def contains(self, at):
        return self.start <= at < self.end

    def record_loop_lag(self, expected, observed):
        # The terminal wake is evidence, but its post-window delay is not part
        # of measurement lag or the existing P99 cohort.
        lag = max(0, min(observed, self.end) - expected) / 1e6
        sample = {
            "expected_ns": expected, "observed_ns": observed,
            "measurement_lag_ms": lag, "crossed_end": observed >= self.end,
            "after_end_ms": max(0, observed - self.end) / 1e6,
        }
        diagnostics = self.loop_lag_diagnostics
        diagnostics["sample_count"] += 1
        diagnostics["last_sample"] = sample
        if diagnostics["max_ms"] is None or lag > diagnostics["max_ms"]:
            diagnostics["max_ms"], diagnostics["max_sample"] = lag, sample

    def record_scheduler_lag(self, turn, result):
        request = result.request
        target, offered = request.target_ns, request.offered_ns
        if target is None or offered is None:
            return
        phase = "warmup" if offered < self.start else "measurement" if offered < self.end else "drain"
        values = self.scheduler_lag_phases[phase]
        values["count"] += 1
        # TrialValidity uses offered-target and an offered-time cohort; public
        # window metrics use admitted time, so these phases do not replace them.
        lag = (offered - target) / 1e6
        if values["max_ms"] is None or lag > values["max_ms"]:
            values["max_ms"] = lag
            values["max_sample"] = {
                "turn_id": turn.id, "attempt": result.attempt,
                "target_ns": target, "offered_ns": offered,
                "started_ns": request.started_ns,
            }

    def turn(self, turn, expected, streaming):
        self.last_final_turn_response_ns = max(self.last_final_turn_response_ns, turn.measurements.request.response_completed_ns or 0)
        if self.contains(turn.measurements.request.started_ns or 0):
            self.request_starts += 1
        status = turn.status
        if status == "succeeded":
            self.succeeded += 1
            request = turn.measurements.request
            correct = (
                request.output_chars == expected * len(TEXT)
                and turn.usage
                == {"prompt_tokens": 8, "completion_tokens": expected, "total_tokens": expected + 8}
                and request.output_event_count == (expected if streaming else 0)
            )
            self.accuracy_errors += not correct
            if self.contains(request.response_completed_ns or 0):
                self.requests += 1
            if self.contains(request.started_ns or 0):
                self.e2e.append((request.response_completed_ns - request.started_ns) / 1e6)
                if request.first_output_ns is not None:
                    self.ttft.append((request.first_output_ns - request.started_ns) / 1e6)
                    tokens = turn.usage.get("completion_tokens")
                    if (streaming and isinstance(tokens, int) and tokens > 1
                            and request.last_output_ns is not None):
                        self.tpot.append((request.last_output_ns - request.first_output_ns) / (tokens - 1) / 1e6)
        elif status == "cancelled":
            self.cancelled += 1
        else:
            self.failed += 1


async def cancel_when_transport_active(result, cancellation):
    terminal = ("succeeded", "failed", "cancelled")
    while result.transport_outcomes["started"] <= sum(
        result.transport_outcomes[name] for name in terminal
    ):
        if perf_counter_ns() >= result.end:
            result.fatal = result.fatal or "cancel fault observed no active transport"
            cancellation.cancel(result.fatal)
            return
        await asyncio.sleep(0)
    cancellation.cancel("benchmark cancellation")


class Recorder:
    def __init__(self, result, args, delegate=None):
        self.result, self.args, self.delegate = result, args, delegate
        self.delegate_calls = {}

    def _record(self, name, *args):
        if not self.delegate:
            return
        count = self.delegate_calls.get(name, 0) + 1
        self.delegate_calls[name] = count
        function = getattr(self.delegate, name)
        if not self.args.profile or count % 128:
            function(*args)
            return
        started = thread_time_ns()
        function(*args)
        self.result.profile_samples.setdefault("metric_" + name[7:] + "_cpu_us", []).append(
            (thread_time_ns() - started) / 1000
        )

    def record_attempt(self, turn, result):
        self.result.record_scheduler_lag(turn, result)
        self._record("record_attempt", turn, result)

    def record_turn(self, turn, trace=None):
        if trace is not None and self.args.transport == "native-rust":
            for _, at, chars in trace.samples:
                if self.result.contains(at):
                    self.result.events += 1
                    self.result.chars += chars
        self.result.turn(turn, self.args.chunks, not self.args.non_stream)
        request = turn.measurements.request
        if (
            self.args.non_stream
            and self.args.transport == "native-rust"
            and turn.status == "succeeded"
            and self.result.contains(request.response_completed_ns or 0)
        ):
            self.result.chars += request.output_chars
        self._record("record_turn", turn, trace)

    def record_session(self, session):
        self._record("record_session", session)

    def record_occupancy(self, *args):
        self._record("record_occupancy", *args)

    async def wait_for_headroom(self):
        if self.delegate is not None:
            await self.delegate.wait_for_headroom()


class ObservedRequest:
    def __init__(self, request, result):
        self.request, self.result = request, result
        self.last = None

    @property
    def request_started_ns(self):
        return self.request.request_started_ns

    async def __aenter__(self):
        self.result.transport_outcomes["started"] += 1
        try:
            await self.request.__aenter__()
        except BaseException as exc:
            self.result.transport_outcomes[
                "cancelled" if isinstance(exc, asyncio.CancelledError) else "failed"
            ] += 1
            raise
        return self

    @property
    def status(self):
        return self.request.status

    @property
    def content(self):
        return self.request.content

    async def __aexit__(self, *exc):
        outcome = (
            "cancelled"
            if isinstance(exc[1], asyncio.CancelledError)
            else "failed"
            if exc[0]
            else "succeeded"
        )
        try:
            await self.request.__aexit__(*exc)
        except BaseException:
            outcome = "failed"
            raise
        finally:
            self.result.transport_outcomes[outcome] += 1
            start = self.request_started_ns
            if start is not None:
                self.result.http_requests += 1
                self.result.http_ns += overlap_ns(
                    start, self.last or perf_counter_ns(), self.result.start, self.result.end
                )


class NoopHook:
    def __init__(self, settings):
        pass

    async def handle(self, event, payload, ctx):
        return payload


def stop_process(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    if process.returncode not in (0, -signal.SIGTERM):
        raise RuntimeError(f"reference fixture exited with code {process.returncode}")


@contextmanager
def fixture_servers(args):
    # The inference peer and OTLP sink must not share an event loop or GC heap.
    peers = {}
    with ExitStack() as resources:
        export = args.observation and args.trace_mode != "benchmark" and args.trace_export and args.otlp_endpoint is None
        for mode in (("inference", "otlp") if export else ("inference",)):
            process = resources.enter_context(subprocess.Popen(
                [args.correlated_fixture_binary if args.correlate_requests and mode == "inference" else args.fixture_binary,
                 "-mode", mode, "-chunks", str(args.chunks),
                 "-rate", str(args.rate), "-framing", args.framing, "-fault", args.fault,
                 *(["-correlate"] if args.correlate_requests and mode == "inference" else [])],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            ))
            resources.callback(stop_process, process)
            assert process.stdout is not None
            if not select.select([process.stdout], [], [], 15)[0]:
                raise TimeoutError(f"{mode} fixture startup")
            url = process.stdout.readline().strip()
            if not url.startswith("http://127.0.0.1:"):
                raise RuntimeError(f"{mode} fixture failed to start")
            peers[mode] = (url, process.pid)
        yield peers


def payload_bytes(size, live=False):
    base = {"role": "user", "content": ""}
    value = base if live else {"messages": [base]}
    base["content"] = "x" * max(0, size - len(orjson.dumps(value)))
    return orjson.dumps(value)


def make_session(ref, trial_id, chunks, live=False, *, session_ordinal=None):
    session = Session(
        **({"id": f"{trial_id}:session-{session_ordinal}", "ordinal": session_ordinal}
           if session_ordinal is not None else {"id": f"session-{uuid4().hex[:12]}"}),
        trial_id=trial_id,
        turns=[
            Turn(
                **({"id": f"{trial_id}:turn-{session_ordinal}-{i}"}
                   if session_ordinal is not None else {"id": f"turn-{uuid4().hex[:12]}"}),
                request_payload_ref=ref,
                requested_output_tokens=chunks,
                ordinal=i,
                context_mode="live" if live else "snapshot",
            )
            for i in range(2 if live else 1)
        ],
    )
    session.link()
    return session


def context(root, run, args, url):
    registry = HookRegistry()
    hooks = {}
    if args.scenario == "hook":
        registry.register(HookSpec("noop", NoopHook, "benchmark noop"))
        hooks = {"queue_capacity": 1024, "events": {"request.completed": [{"hook": "noop"}]}}
    events = EventDispatcher(run, registry, hooks, HookContext(run.id, run.name, root))
    registry = create_registry()
    bindings = {
        "executor": registry.bind(
            "executor",
            "openai-chat",
            {
                "base_url": url,
                "model": "benchmark",
                "connection_scope": "trial", # Match the shared-pool raw baseline.
                "stream": not args.non_stream,
            },
        ),
        "scheduler": registry.bind(
            "scheduler",
            "single-turn-open-loop" if args.request_rate is not None else "single-turn-closed-loop",
            {
                "max_concurrency": args.concurrency,
                **({"request_rate": args.request_rate, "max_pending_requests": args.concurrency}
                   if args.request_rate is not None else {}),
                "validity": {"window": "overall", "min_duration_s": args.duration,
                             "max_scheduler_lag_ms": 10, "load_tolerance_ratio": .05},
                "stop": {"duration_s": args.warmup + args.duration + 5},
                "on_exhausted": "cycle",
            },
        ),
        "metrics": registry.bind("metrics", "standard", {}),
        "saver": registry.bind(
            "saver", "sqlite", {"path": str(root / "results.db")}
        ),
    }
    return RunContext(
        bindings,
        root,
        events,
        CancellationToken(),
        BlobStore(),
    )


def observe(runtime, result, args, raw_transport):
    if args.scenario != "raw" and args.transport == "native-rust":
        execute = runtime.execute_attempt

        async def observed_execute(prepared, signal):
            if args.start_notifications:
                def started(at):
                    result.start_notifications += 1
                    lag = perf_counter_ns() - at
                    result.notification_lag_max_ns = max(result.notification_lag_max_ns, lag)
                    phase = result.notification_phases["warmup" if at < result.start else "measurement" if at < result.end else "drain"]
                    phase["count"] += 1
                    phase["max_lag_ns"] = max(phase["max_lag_ns"], lag)
                signal.started_callback = started
            result.body_sizes.add(prepared.body.content_length)
            if result.first_body_sha256 is None:
                digest = sha256()
                for segment in prepared.body.segments:
                    digest.update(segment)
                result.first_body_sha256 = digest.hexdigest()
            result.transport_outcomes["started"] += 1
            try:
                outcome = await execute(prepared, signal)
            except BaseException:
                result.transport_outcomes["failed"] += 1
                raise
            result.transport_outcomes[outcome.status] += 1
            request = outcome.request
            if result.contains(request.started_ns or 0):
                samples = outcome.trace.samples
                result.profile_samples.setdefault("output_event_gap_ms", []).extend(
                    (right[1] - left[1]) / 1e6 for left, right in zip(samples, samples[1:])
                )
            if request.started_ns is not None:
                result.http_requests += 1
                result.http_ns += overlap_ns(
                    request.started_ns, request.response_completed_ns,
                    result.start, result.end,
                )
            return outcome

        runtime.execute_attempt = observed_execute
        return
    assert raw_transport is not None
    original_post = raw_transport.request

    def observed_post(*a, **k):
        result.body_sizes.add(k["body"].content_length)
        if result.first_body_sha256 is None:
            digest = sha256()
            for segment in k["body"].segments:
                digest.update(segment)
            result.first_body_sha256 = digest.hexdigest()
        return ObservedRequest(original_post(*a, **k), result)

    raw_transport.request = observed_post


async def monitor(result, queues, probe=None):
    if probe is not None:
        now = perf_counter_ns()
        probe.loop_tick(now, now, thread_time_ns())
        expected = now + 10_000_000
        while now < result.start:
            await asyncio.sleep(max(0, (min(expected, result.start) - perf_counter_ns()) / 1e9))
            now = perf_counter_ns()
            probe.loop_tick(min(expected, result.start), now, thread_time_ns())
            expected = now + 10_000_000
    else:
        await asyncio.sleep(max(0, (result.start - perf_counter_ns()) / 1e9))
    result.cpu_start = process_time_ns()
    result.loop_cpu_start = thread_time_ns()
    if probe is not None:
        now = perf_counter_ns()
        probe.loop_tick(now, now, thread_time_ns())
    expected = perf_counter_ns() + 10_000_000
    while perf_counter_ns() < result.end:
        await asyncio.sleep(max(0, (min(expected, result.end) - perf_counter_ns()) / 1e9))
        now = perf_counter_ns()
        if probe is not None:
            probe.loop_tick(min(expected, result.end), now, thread_time_ns())
        result.record_loop_lag(min(expected, result.end), now)
        if now < result.end:
            result.lag.append(max(0, now - expected) / 1e6)
            for name, queue in queues.items():
                result.peaks[name] = max(result.peaks.get(name, 0), queue() if callable(queue) else queue.qsize())
            if len(result.lag) % 100 == 0:
                scale = 1024**2 if sys.platform == "darwin" else 1024
                result.rss_samples.append(
                    resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / scale
                )
        expected = now + 10_000_000
    result.cpu_end = process_time_ns()
    result.loop_cpu_end = thread_time_ns()


async def client(args, url, *, start_window=None, samples=None):
    result = Result()
    execution_probe = None
    process_probe = None
    observation_metrics = None
    trace_receiver_expected = None
    refresh_stats = {}
    tui_process = None
    async def close_resource(resource):
        try:
            await resource.close()
        except Exception as exc:
            error = f"cleanup {type(exc).__name__}: {exc}"
            result.cleanup_errors.append(error)
            result.fatal = result.fatal or error

    with tempfile.TemporaryDirectory(prefix="client-saturation-") as directory:
        root = Path(directory)
        async with AsyncExitStack() as resources:
            run = Run(name="client-saturation")
            run.prepare()
            run.start()
            ctx = context(root, run, args, url)
            observation = None
            if args.observation:
                from perf_benchmark.core.observation import ObservationSettings
                from perf_benchmark.runtime.observation import ObservationRuntime
                import socket

                with socket.socket() as reservation:
                    reservation.bind(("127.0.0.1", 0))
                    port = reservation.getsockname()[1]
                ctx.observation = ObservationSettings(
                    enabled=True, port=port, otlp_endpoint=(args.otlp_endpoint or "http://127.0.0.1:4318") + "/v1/traces",
                    trace_mode=args.trace_mode, trace_export=args.trace_export, sample_rate=args.trace_sample_rate,
                )
                observation = ObservationRuntime(ctx.observation)
                resources.push_async_callback(close_resource, observation)
            tui_socket = None
            if args.live_tui:
                import pty
                import socket

                tui_directory = tempfile.TemporaryDirectory(prefix="perf-bench-tui-", dir="/tmp")
                tui_socket = str(Path(tui_directory.name) / "snapshot.sock")
                master, slave = pty.openpty()
                read_fd, write_fd = os.pipe()
                try:
                    tui_process = await asyncio.create_subprocess_exec(
                        sys.executable, "-m", "perf_benchmark.app.live_tui", "--child", tui_socket,
                        "--ready-fd", str(write_fd), stdin=slave, stdout=slave, stderr=slave,
                        pass_fds=(write_fd,),
                    )
                    os.close(write_fd)
                    write_fd = -1
                    async with asyncio.timeout(5):
                        assert await asyncio.to_thread(os.read, read_fd, 1) == b"1"
                finally:
                    os.close(read_fd)
                    if write_fd != -1:
                        os.close(write_fd)
                    os.close(slave)
                os.set_blocking(master, False)

                async def drain_tui():
                    while tui_process.returncode is None:
                        with suppress(BlockingIOError, OSError):
                            os.read(master, 65536)
                        await asyncio.sleep(.05)

                drain_task = asyncio.create_task(drain_tui())

                async def close_tui():
                    if tui_process.returncode is None:
                        tui_process.terminate()
                        await tui_process.wait()
                    await drain_task
                    os.close(master)
                    tui_directory.cleanup()

                resources.push_async_callback(close_tui)
            scheduler_binding = ctx.binding("scheduler")
            assert isinstance(scheduler_binding, StageBinding)
            scheduler = scheduler_binding.plugin
            assert isinstance(scheduler, SchedulerBase)
            assert isinstance(scheduler_binding.settings, Mapping)
            plans = tuple(scheduler.trial_plans())
            if len(plans) != 1:
                raise RuntimeError("client benchmark requires exactly one Scheduler TrialPlan")
            plan = plans[0]
            trial = Trial(id="trial", name=plan.name)
            run.register_trial(trial)
            trial.start()

            def close_payloads():
                try:
                    ctx.payloads.close()
                except Exception as exc:
                    error = f"payload cleanup {type(exc).__name__}: {exc}"
                    result.cleanup_errors.append(error)
                    result.fatal = result.fatal or error

            resources.callback(close_payloads)
            resources.push_async_callback(ctx.events.close)
            ref = ctx.payloads.append(payload_bytes(args.payload_bytes, args.scenario == "multi"))
            ctx.payloads.seal()
            collector = metrics_runtime = sink = engine = None
            if args.scenario == "full":
                owner = None
                if args.result_owner == "process":
                    from benchmarks.process_results import cluster
                    owner, sink, metrics_runtime = await cluster(ctx.binding("metrics").plugin,
                        ctx.binding("saver").plugin, run, ctx, args.writer_batch_size, args.sqlite_cache_kib, args.sqlite_checkpoint_pages)
                    resources.push_async_callback(close_resource, owner)
                else:
                    sink = await SaverRuntime.create(
                        cast(SaverPlugin, ctx.binding("saver").plugin), run, SaverContext(ctx.base_dir, ctx.cancellation, observation.committed if observation else None),
                    )
                resources.push_async_callback(close_resource, sink)
                from benchmarks.writer_capacity import configure
                capacity = args.writer_capacity
                threshold = args.writer_headroom if args.writer_headroom is not None else max(1, capacity // 4)
                sources = {}
                if args.writer_diagnostics or capacity != 8192 or args.writer_headroom is not None:
                    sources["saver"] = (sink.writer.configure(capacity, threshold) if owner is not None
                                        else configure(sink.writer, capacity, threshold, diagnostics=args.writer_diagnostics))
                    sink.wait_for_headroom = sink.writer.wait_for_headroom
                if owner is None:
                    metrics_runtime = await MetricsRuntime.create(
                        cast(MetricsPlugin, ctx.binding("metrics").plugin), MetricsContext(ctx.cancellation, ctx.seed, run.id,
                            observation.sampled_output if observation and ctx.observation.trace_mode == "debug" else None),
                        publish_results=sink.write_results, wait_for_results=sink.wait_for_headroom,
                    )
                resources.push_async_callback(close_resource, metrics_runtime)
                if args.writer_diagnostics or capacity != 8192 or args.writer_headroom is not None:
                    sources["metrics"] = (metrics_runtime.writer.configure(capacity, threshold) if owner is not None
                                          else configure(metrics_runtime.writer, capacity, threshold, diagnostics=args.writer_diagnostics))
                if args.writer_diagnostics:
                    def sample_capacity():
                        result.capacity_history.append({"at_ns": perf_counter_ns(),
                            **{name: source() for name, source in sources.items()}})

                    async def sample_capacity_loop():
                        while True:
                            sample_capacity()
                            await asyncio.sleep(1)

                    capacity_task = asyncio.create_task(sample_capacity_loop())
                    async def stop_capacity_sampling():
                        capacity_task.cancel()
                        with suppress(asyncio.CancelledError):
                            await capacity_task
                        sample_capacity()
                    resources.push_async_callback(stop_capacity_sampling)
                if observation:
                    await observation.start(sink, {
                        "plugin": "sqlite", "settings": {"path": str(root / "results.db")},
                    }, run, snapshot_socket=tui_socket, prometheus_url="http://127.0.0.1:9090",
                    display_pid=tui_process.pid if tui_process else None)
                if observation:
                    observation.watch("metrics", metrics_runtime.enable_diagnostics())
                collector = await metrics_runtime.open_trial(trial)
                resources.push_async_callback(close_resource, collector)
                await sink.write_trial(trial)
            recorder = Recorder(result, args, collector)
            trial_ctx = ctx.for_trial(run, trial, recorder)
            executor = ctx.binding("executor").plugin
            assert isinstance(executor, HttpRequestPlugin)
            executor_trial = ExecutorTrial(trial.id)
            runtime = await executor.create_runtime(executor_trial, ExecutorContext(ctx.cancellation))
            assert isinstance(runtime, RustHttpExecutorRuntime)
            if args.scenario == "raw":
                from perf_benchmark.runtime.http.request import RequestRuntime
                runtime = RequestRuntime(executor, runtime.settings, ctx.cancellation)
            raw_transport = None
            if sink:
                assert metrics_runtime is not None
                strategy = scheduler.create_strategy(plan, perf_counter_ns(), seed=ctx.seed)
                engine = ExecutionEngine(
                    run,
                    runtime,
                    recorder,
                    sink,
                    trial_ctx,
                    strategy,
                    resource_concurrency=plan.load_profile.max_concurrency,
                )
                await engine.open()
                engine.open_ready_window(plan.resources.ready_capacity)
                resources.push_async_callback(close_resource, engine)
            else:
                resources.push_async_callback(close_resource, runtime)
                if args.scenario == "raw":
                    raw_transport = HttpTransport(float(runtime.settings["timeout_seconds"]))
                    resources.push_async_callback(close_resource, raw_transport)
                    await raw_transport.prepare()
                else:
                    await runtime.prepare()
            observe(runtime, result, args, raw_transport)
            correlation = None
            correlation_report = None
            if args.correlate_requests:
                from benchmarks.request_correlation import RequestCorrelation
                correlation = RequestCorrelation().install(runtime)
            execution_probe = None
            if args.profile:
                from benchmarks.execution_diagnostics import instrument
                execution_probe = instrument(runtime, result, engine)
            if args.discard_results:
                from benchmarks.execution_diagnostics import discard_consumers
                discard_consumers(metrics_runtime, sink)
                if args.discard_results == "all":
                    recorder.delegate = None
                    async def discard_session(session):
                        pass
                    sink.write_session = discard_session
            if args.transport == "native-rust" and args.scenario != "raw" and start_window is None:
                sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
                from benchmarks.process_probe import ProcessProbe

                assert isinstance(runtime, RustHttpExecutorRuntime) and runtime.native is not None
                targets = {}
                if args.result_owner == "process":
                    targets["results"] = owner.process.pid
                if observation and observation.process is not None:
                    targets["observer"] = observation.process.pid
                if tui_process is not None:
                    targets["display"] = tui_process.pid
                process_probe = ProcessProbe(targets)
                resources.push_async_callback(close_resource, process_probe)
                await process_probe.ready()
            if args.profile:
                gc_starts = {}

                def measured_gc(phase, info):
                    generation = info["generation"]
                    if phase == "start":
                        gc_starts[generation] = (perf_counter_ns(), thread_time_ns(), get_ident())
                    elif generation in gc_starts:
                        start, cpu, thread_id = gc_starts.pop(generation)
                        end = perf_counter_ns()
                        execution_probe.record_gc(generation, start, end, thread_time_ns() - cpu, thread_id)
                        result.profile_samples.setdefault(f"gc_{generation}_us", []).append(
                            (end - start) / 1000
                        )
                        if result.contains(start):
                            result.profile_samples.setdefault(f"measurement_gc_{generation}_us", []).append(
                                (end - start) / 1000
                            )

                gc.callbacks.append(measured_gc)
                resources.callback(gc.callbacks.remove, measured_gc)
            if sink:
                assert metrics_runtime is not None
                metrics_runtime.writer.batch_size = args.writer_batch_size
                sink.writer.batch_size = args.writer_batch_size
            if args.profile and sink:
                assert metrics_runtime is not None
                metric_backend = metrics_runtime.backend
                for name, owner in (("consume", metric_backend), ("flush_pending", metric_backend),
                                    ("timeline_emit", metric_backend.timeline)):
                    attribute = "_flush_pending" if name == "flush_pending" else "emit" if name == "timeline_emit" else name
                    original_stage = getattr(owner, attribute)
                    result.profile_samples["metrics_" + name + "_wall_us"] = []

                    def measured_stage(*stage_args, original_stage=original_stage, name=name, **stage_kwargs):
                        started = perf_counter_ns()
                        try:
                            return original_stage(*stage_args, **stage_kwargs)
                        finally:
                            result.profile_samples["metrics_" + name + "_wall_us"].append(
                                (perf_counter_ns() - started) / 1000)

                    setattr(owner, attribute, measured_stage)
                if metrics_runtime.writer.publish is not None:
                    original_publish = metrics_runtime.writer.publish

                    def measured_publish(batch):
                        started = perf_counter_ns()
                        try:
                            return original_publish(batch)
                        finally:
                            result.profile_samples.setdefault("metrics_publish_wall_us", []).append(
                                (perf_counter_ns() - started) / 1000)

                    metrics_runtime.writer.publish = measured_publish
                class MeasuredConnection:
                    def __init__(self, connection):
                        self.connection = connection

                    def __getattr__(self, name):
                        return getattr(self.connection, name)

                    def execute(self, *args, **kwargs):
                        started = perf_counter_ns()
                        try:
                            return self.connection.execute(*args, **kwargs)
                        finally:
                            result.profile_samples.setdefault("saver_sql_wall_us", []).append(
                                (perf_counter_ns() - started) / 1000)

                    def __enter__(self):
                        self.connection.__enter__()
                        return self

                    def __exit__(self, *args):
                        started = perf_counter_ns()
                        try:
                            return self.connection.__exit__(*args)
                        finally:
                            result.profile_samples.setdefault("saver_transaction_exit_wall_us", []).append(
                                (perf_counter_ns() - started) / 1000)

                sink.backend.connection = MeasuredConnection(sink.backend.connection)
                original_append = metric_backend._append

                def measured_append(table, rows, schema):
                    started = perf_counter_ns()
                    try:
                        return original_append(table, rows, schema)
                    finally:
                        result.profile_samples.setdefault("metrics_append_" + table + "_wall_us", []).append(
                            (perf_counter_ns() - started) / 1000)

                metric_backend._append = measured_append
                async def sample_writers():
                    started = perf_counter_ns()
                    while True:
                        result.writer_history.append({
                            "seconds": (perf_counter_ns() - started) / 1e9,
                            **{label: {**result.writer_records.get(label, {}), "queued": writer.queue.qsize()}
                               for label, writer in (("metrics", metrics_runtime.writer), ("saver", sink.writer))},
                        })
                        await asyncio.sleep(.1)

                sampling_task = asyncio.create_task(sample_writers())
                async def stop_sampling():
                    sampling_task.cancel()
                    with suppress(asyncio.CancelledError):
                        await sampling_task
                resources.push_async_callback(stop_sampling)
                for label, writer in (("metrics", metrics_runtime.writer), ("saver", sink.writer)):
                    original = writer.backend.write_batch
                    original_submit = writer.submit_many
                    counts = result.writer_records.setdefault(label, {"submitted": 0, "written": 0})
                    result.profile_samples[label + "_batch_cpu_us"] = []
                    result.profile_samples[label + "_batch_wall_us"] = []

                    def measured_submit(items, original_submit=original_submit, counts=counts):
                        original_submit(items)
                        counts["submitted"] += len(items)

                    writer.submit_many = measured_submit

                    def measured_batch(items, original=original, label=label, counts=counts):
                        before, cpu = perf_counter_ns(), thread_time_ns()
                        try:
                            value = original(items)
                            counts["written"] += len(items)
                            return value
                        finally:
                            end, cpu_delta = perf_counter_ns(), thread_time_ns() - cpu
                            result.profile_samples[label + "_batch_cpu_us"].append(
                                cpu_delta / 1000
                            )
                            result.profile_samples[label + "_batch_wall_us"].append(
                                (end - before) / 1000
                            )
                            execution_probe.record_batch(label, before, end, cpu_delta, get_ident())

                    writer.backend.write_batch = measured_batch

            session_ordinals = count()

            def next_session(live=False):
                ordinal = next(session_ordinals)
                session = make_session(ref, trial.id, args.chunks, live,
                    session_ordinal=ordinal if args.identity_mode == "prepared" else None)
                session.ordinal = ordinal
                return session

            async def sessions():
                while (
                    not result.end or perf_counter_ns() < result.end
                ) and not ctx.cancellation.is_cancelled():
                    yield next_session()

            if args.results_refresh or args.workbench_refresh:
                refresh = await asyncio.create_subprocess_exec(
                    sys.executable, str(Path(__file__).with_name("results_refresh.py")), str(root), run.id,
                    *(['workbench'] if args.workbench_refresh else []),
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                )

                async def close_refresh():
                    if refresh.returncode is None:
                        refresh.terminate()
                    output, errors = await asyncio.wait_for(refresh.communicate(), 15)
                    if refresh.returncode or not output.strip():
                        refresh_stats.update(errors=[errors.decode()[-1000:]])
                    else:
                        refresh_stats.update(json.loads(output))

                resources.push_async_callback(close_refresh)
                assert refresh.stdout is not None
                if await asyncio.wait_for(refresh.stdout.readline(), 30) != b"ready\n":
                    raise RuntimeError("results refresh process failed to start")
            raw_template = None
            if args.scenario in ("raw", "native"):
                # The independent HTTP reference sends one immutable fixture.
                # Prepare it before the load clock; production scenarios still
                # prepare and release every Attempt through their real runtime.
                session = next_session()
                session.turns[0].start()
                raw_template = await runtime.prepare_attempt(AttemptInput.capture(
                    session, session.turns[0], {}, attempt=1, payloads=ctx.payloads,
                ))
            if args.scenario == "native":
                from benchmarks.native_driver import driver
                native_worker = driver(runtime, raw_template, result, args)
            stream = sessions() if engine else None
            from benchmarks.startup_connection_probe import make_socket_factory, request_start_window
            control_sockets = []
            async with aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(socket_factory=make_socket_factory(control_sockets)),
            ) as control:
                if correlation:
                    await correlation.check_clock(control, url)
                result.rss_initial = resident_mib()
                if start_window is None:
                    window = await request_start_window(
                        control, url, warmup=args.warmup, duration=args.duration, sockets=control_sockets,
                    )
                else:
                    window = await start_window()
                result.start, result.end = window["start"], window["end"]
                if process_probe:
                    process_probe.window(result.start, result.end)
                queues = {}
                if sink:
                    assert metrics_runtime is not None
                    queues.update(metrics=lambda: metrics_runtime.writer.queue.unfinished_tasks,
                                  saver=lambda: sink.writer.queue.unfinished_tasks)
                monitor_task = asyncio.create_task(monitor(result, queues, execution_probe))

                def count_committed():
                    with sqlite3.connect(root / "results.db") as db:
                        return db.execute("SELECT count(*) FROM turns").fetchone()[0]

                def count_formal_records():
                    with sqlite3.connect(root / "results.db") as db:
                        counts = {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                                  for table in ("sessions", "turns", "attempts")}
                        counts["terminal_sessions"] = db.execute(
                            "SELECT count(*) FROM sessions WHERE status IN ('succeeded','failed','cancelled')"
                        ).fetchone()[0]
                        return counts

                async def persistence_sample():
                    await asyncio.sleep(
                        max(0, ((result.start + result.end) // 2 - perf_counter_ns()) / 1e9)
                    )
                    result.committed = await asyncio.to_thread(count_committed)

                persistence = asyncio.create_task(persistence_sample()) if sink else None

                async def cancel_during_measurement():
                    await asyncio.sleep(
                        max(0, ((result.start + result.end) // 2 - perf_counter_ns()) / 1e9)
                    )
                    if args.fault == "cancel":
                        await cancel_when_transport_active(result, ctx.cancellation)
                        return
                    try:
                        assert metrics_runtime is not None and sink is not None
                        await metrics_runtime.writer.flush()
                        await sink.flush()
                        writer = (
                            metrics_runtime.writer
                            if args.fault == "metrics-overload"
                            else sink.writer
                        )
                        # Reject a whole batch without admitting synthetic records.
                        writer.submit_many((None,) * (writer.queue.maxsize + 1))
                    except Exception as exc:
                        result.fatal = result.fatal or f"{type(exc).__name__}: {exc}"
                        ctx.cancellation.cancel(result.fatal)

                cancellation = (
                    asyncio.create_task(cancel_during_measurement())
                    if args.fault in ("cancel", "metrics-overload", "saver-overload")
                    else None
                )

                async def raw_turn(prepared):
                    framer = RawFramer()
                    first_output = None
                    body = bytearray()
                    request = cast(ObservedRequest, raw_transport.request(
                        prepared.spec.url, body=prepared.body, headers=prepared.spec.headers
                    ))
                    async with request as response:
                        if response.status != 200:
                            raise RuntimeError(f"HTTP {response.status}")
                        while data := await response.content.readany():
                            received_ns = perf_counter_ns()
                            request.last = received_ns
                            in_window = result.contains(received_ns)
                            if in_window:
                                result.reads += 1
                                result.bytes += len(data)
                            if args.non_stream:
                                body.extend(data)
                            else:
                                count = framer.feed(data)
                                if count and first_output is None:
                                    first_output = received_ns
                                if in_window:
                                    result.events += count
                                    result.chars += count * len(TEXT)
                        if args.non_stream:
                            value = orjson.loads(body)
                            if (
                                value["usage"]["completion_tokens"] != args.chunks
                                or value["choices"][0]["message"]["content"] != TEXT * args.chunks
                            ):
                                raise ValueError("incorrect JSON fixture")
                        else:
                            framer.finish(args.chunks)
                            if framer.usage != {
                                "prompt_tokens": 8,
                                "completion_tokens": args.chunks,
                                "total_tokens": args.chunks + 8,
                            }:
                                raise ValueError("incorrect fixture usage")
                    result.succeeded += 1
                    if result.contains(request.last or 0):
                        result.requests += 1
                        if args.non_stream:
                            result.chars += args.chunks * len(TEXT)
                    if result.contains(request.request_started_ns or 0):
                        assert request.request_started_ns is not None and request.last is not None
                        result.e2e.append((request.last - request.request_started_ns) / 1e6)
                        if first_output is not None:
                            result.ttft.append((first_output - request.request_started_ns) / 1e6)

                async def raw_worker():
                    assert raw_template is not None
                    while perf_counter_ns() < result.end and not ctx.cancellation.is_cancelled():
                        try:
                            await raw_turn(raw_template)
                        except Exception as exc:
                            kind = type(exc).__name__
                            result.request_errors[kind] = result.request_errors.get(kind, 0) + 1
                            result.failed += 1
                            ctx.cancellation.cancel("client benchmark request failed")
                            break

                async def worker():
                    while perf_counter_ns() < result.end and not ctx.cancellation.is_cancelled():
                        session = next_session(args.scenario == "multi")
                        history = {}
                        for turn in session.turns:
                            turn.start()
                            prepared = None
                            try:
                                prepared = await runtime.prepare_attempt(
                                    AttemptInput.capture(
                                        session,
                                        turn,
                                        history,
                                        attempt=1,
                                        payloads=ctx.payloads,
                                    )
                                )
                                value = await runtime.execute_attempt(
                                    prepared,
                                    AttemptSignal(AttemptPlan()),
                                )
                                turn.measurements.request, turn.usage = (
                                    value.request,
                                    value.usage,
                                )
                                await emit_attempt_observations(trial_ctx, session, value)
                                if value.status != "succeeded":
                                    raise RuntimeError(value.error)
                                if value.continuation_payload is not None:
                                    history[turn.id] = Continuation(value.continuation_payload, value.continuation_profile)
                                turn.succeed()
                                recorder.record_turn(turn, value.trace)
                            except Exception as exc:
                                kind = type(exc).__name__
                                result.request_errors[kind] = result.request_errors.get(kind, 0) + 1
                                turn.fail(kind)
                                recorder.record_turn(turn)
                                ctx.cancellation.cancel("client benchmark request failed")
                                break
                            finally:
                                if prepared is not None:
                                    await runtime.release(prepared)

                class Runner:
                    def __init__(self, engine: ExecutionEngine):
                        self.engine = engine

                    async def run(self, session, admission):
                        await self.engine.run(session, admission)

                    async def cancel(self, session, reason):
                        await self.engine.cancel(session, reason)

                    def record_queue(self, kind, value):
                        self.engine.record_queue(kind, value)

                    def record_scheduling(self, fact):
                        self.engine.record_scheduling(fact)

                    async def worker_started(self, index):
                        if execution_probe is not None:
                            execution_probe.worker_started(index)
                        await self.engine.worker_started(index)

                    async def worker_stopped(self, index):
                        await self.engine.worker_stopped(index)

                try:
                    if engine:
                        assert stream is not None
                        await run_workload(
                            TrialExecution(stream, Runner(engine)),
                            strategy,
                            plan,
                            SchedulerContext(ctx.cancellation, ctx.seed),
                            expected_turns=1,
                        )
                    else:
                        work = native_worker if args.scenario == "native" else raw_worker if args.scenario == "raw" else worker
                        await asyncio.gather(*(work() for _ in range(args.concurrency)))
                    if sink:
                        assert engine is not None and collector is not None and metrics_runtime is not None
                        trial.finish()
                        fact = TrialFact(
                            trial.id,
                            trial.status,
                            plan.load_profile,
                            plan.resources,
                            plan.comparison,
                            plan.repetition,
                            engine.scheduling_fact
                            or TrialSchedulingFact(
                                termination_reason="scheduler_returned_without_facts"
                            ),
                            validity_requirements=plan.validity_requirements,
                            execution_status=trial.status,
                        )
                        report = await collector.finalize(trial, fact)
                        result.trial_validity = asdict(report.validity) if report.validity is not None and not args.discard_results else None
                        fact = replace(fact, validity=report.validity)
                        await sink.write_metric_points(report.points)
                        await sink.write_metric_points(report.groups)
                        await collector.close()
                        await sink.write_trial(trial, fact)
                        run.observe_trial(trial)
                        run.finish()
                        await sink.write_metric_points(
                            await metrics_runtime.finalize(run)
                        )
                        await sink.finalize(run)
                        result.committed_after = await asyncio.to_thread(count_committed)
                except Exception as exc:
                    result.fatal = f"{type(exc).__name__}: {exc}"
                finally:
                    await monitor_task
                    if persistence:
                        await persistence
                    if cancellation:
                        await cancellation
                    if sink:
                        assert metrics_runtime is not None
                        with suppress(Exception):
                            await sink.writer.flush()
                        result.committed_after = await asyncio.to_thread(count_committed)
                if process_probe:
                    await process_probe.collect()
                async with control.get(url + "/control/stats") as response:
                    server_stats = await response.json()
                if correlation:
                    correlation_report = await correlation.finish(control, url, result)
                scheduler_workers = run.event_counts.get(SCHEDULER_WORKER_STARTED, 0)
                hook_drops = run.dropped_hook_event_count
                if observation:
                    # Diagnostic scrape after the measurement window, never on a request path.
                    try:
                        async with control.get(f"http://127.0.0.1:{observation.settings.port}/metrics") as response:
                            observation_metrics = await response.text()
                    except Exception as exc:
                        observation_metrics = f"unavailable: {type(exc).__name__}"
        if sink:
            result.formal_records_after = await asyncio.to_thread(count_formal_records)
            result.committed_after = result.formal_records_after["turns"]
            if observation and args.trace_mode != "benchmark" and args.trace_export:
                from benchmarks.trace_receiver import sqlite_sampled_requests

                trace_receiver_expected = await asyncio.to_thread(sqlite_sampled_requests, root / "results.db", run.id)
        database_bytes = sum(path.stat().st_size for path in root.glob("results.db*"))
        database_pages = None
        if args.writer_diagnostics and (root / "results.db").exists():
            from benchmarks.result_diagnostics import database_layout
            database_pages = await asyncio.to_thread(database_layout, root / "results.db")
    duration = args.duration
    cpu = max(0, result.cpu_end - result.cpu_start) / 1e9
    probe_stats = process_probe.stats if process_probe else None
    if samples is not None:
        samples.update(ttft=result.ttft, tpot=result.tpot, e2e=result.e2e, loop_lag=result.lag)
    return {
        "window_ns": {"start": result.start, "end": result.end},
        "last_final_turn_response_ns": result.last_final_turn_response_ns,
        "execution_diagnostics": execution_probe.report() if execution_probe is not None else None,
        "request_correlation": correlation_report,
        "scenario": args.scenario,
        "discard_results": args.discard_results,
        "result_owner": args.result_owner,
        "sqlite_cache_kib": args.sqlite_cache_kib,
        "sqlite_checkpoint_pages": args.sqlite_checkpoint_pages,
        "identity_mode": args.identity_mode,
        "formal_result_claim": args.scenario == "full" and not args.discard_results and args.result_owner == "threads" and not (args.profile or args.cprofile),
        "formal_records_after": result.formal_records_after,
        "trial_scheduling": asdict(engine.scheduling_fact) if engine is not None and engine.scheduling_fact is not None else None,
        "result_process_diagnostics": owner.stats if args.result_owner == "process" else None,
        "request_errors": result.request_errors,
        "request_preparation": "trial-fixture" if args.scenario in ("raw", "native") else "per-attempt",
        "observation": bool(observation),
        "start_notifications_enabled": args.start_notifications,
        "start_notifications": result.start_notifications,
        "notification_lag_max_ms": result.notification_lag_max_ns / 1e6,
        "notification_phases": {key: {"count": value["count"], "max_lag_ms": value["max_lag_ns"] / 1e6}
                                for key, value in result.notification_phases.items()},
        "trace_mode": args.trace_mode,
        "trace_export": args.trace_export,
        "trace_receiver_expected": trace_receiver_expected,
        "trace_sample_rate": (0.0 if not observation or ctx.observation.trace_mode == "benchmark"
                              else 1.0 if ctx.observation.trace_mode == "debug" else ctx.observation.sample_rate),
        "observation_degraded": observation.degraded if observation else False,
        "output_diagnostics": ({"sent": observation.outputs_sent, "dropped": observation.outputs_dropped,
                                "observer": observation.summary} if observation else None),
        "observation_metrics": observation_metrics,
        "results_refresh": refresh_stats,
        "concurrency": args.concurrency,
        "rate": args.rate,
        "chunks": args.chunks,
        "repetition": args.repetition,
        "duration": duration,
        "warmup": args.warmup,
        "payload_bytes": args.payload_bytes,
        "framing": args.framing,
        "request_body_bytes": sorted(result.body_sizes),
        "first_body_sha256": result.first_body_sha256,
        "profile": args.profile or args.cprofile,
        "transport": "python" if args.scenario == "raw" else "native-rust",
        "execution_architecture": "python" if args.scenario == "raw" else "pyo3-in-process",
        "writer_batch_size": args.writer_batch_size,
        "writer_capacity": args.writer_capacity,
        "writer_headroom": args.writer_headroom,
        "writer_diagnostics": args.writer_diagnostics,
        "capacity_history": [dict(row, since_start_s=(row["at_ns"] - result.start) / 1e9)
                             for row in result.capacity_history],
        "requests_s": result.requests / duration,
        "started_requests_s": result.request_starts / duration,
        "offered_request_rate": args.request_rate,
        "request_rate_error_percent": (abs(result.request_starts / duration - args.request_rate)
                                       / args.request_rate * 100 if args.request_rate is not None else None),
        "events_s": result.events / duration,
        "network_reads_s": None if args.transport == "native-rust" and args.scenario != "raw" else result.reads / duration,
        "bytes_s": None if args.transport == "native-rust" and args.scenario != "raw" else result.bytes / duration,
        "output_chars": result.chars,
        "target_pct": result.events / duration / (args.concurrency * args.rate),
        "average_in_flight": result.http_ns / (result.end - result.start),
        "loop_lag_p99_ms": percentile(result.lag),
        "loop_lag_diagnostics": result.loop_lag_diagnostics,
        "scheduler_lag_phases": result.scheduler_lag_phases,
        "cpu_seconds": cpu,
        "event_loop_thread_cpu_seconds": max(0, result.loop_cpu_end - result.loop_cpu_start) / 1e9,
        "cpu_cores": cpu / duration,
        "execution_process_measurement": probe_stats,
        "client_cpu_seconds": sum(probe_stats["cpu_seconds"].values()) if probe_stats is not None else None,
        "rss_high_water_mib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        / (1024**2 if sys.platform == "darwin" else 1024),
        "rss_high_water_samples_mib": result.rss_samples,
        "result_database_bytes": database_bytes,
        "result_database_layout": database_pages,
        "rss_before_mib": result.rss_initial,
        "rss_after_cleanup_mib": resident_mib(),
        "ttft_p99_ms": percentile(result.ttft),
        "tpot_p99_ms": percentile(result.tpot) if result.tpot else None,
        "tpot_availability": "measured" if result.tpot else "unknown",
        "e2e_p99_ms": percentile(result.e2e),
        "output_event_gap_p99_ms": percentile(result.profile_samples.get("output_event_gap_ms", [])),
        "queue_peaks": result.peaks,
        "writer_queue_peak_scope": "queued_and_processing_tasks_including_controls",
        "failed": result.failed,
        "cancelled": result.cancelled,
        "succeeded": result.succeeded,
        "accuracy_errors": result.accuracy_errors,
        "fatal": result.fatal,
        "transport_outcomes": {
            **result.transport_outcomes,
            "unresolved": result.transport_outcomes["started"]
            - sum(result.transport_outcomes[key] for key in ("succeeded", "failed", "cancelled")),
        },
        "committed_turns_during_run": result.committed,
        "scheduler_workers": scheduler_workers,
        "committed_turns_after_run": result.committed_after,
        "hook_drops": hook_drops,
        "server": server_stats,
        "writer_errors": {
            name: str(writer.error or writer.rejection)
            if writer.error or writer.rejection
            else None
            for name, writer in (("metrics", metrics_runtime.writer), ("saver", sink.writer))
        }
        if sink and metrics_runtime
        else {},
        "cleanup": {
            "ready_requests": 0,
            "http_open": raw_transport is not None and raw_transport._session is not None,
            "execution_open": isinstance(runtime, RustHttpExecutorRuntime) and runtime.native is not None and not runtime.native.closed,
            "execution_pending": runtime.native.active_count if isinstance(runtime, RustHttpExecutorRuntime) and runtime.native is not None else 0,
            "errors": result.cleanup_errors,
        },
        "profile_samples_p99": {k: percentile(v) for k, v in result.profile_samples.items()},
        "profile_samples_detail": {k: {"count": len(v), "first": v[0], "median": sorted(v)[len(v) // 2], "max": max(v), "max_index": v.index(max(v)), "total": sum(v)}
                                   for k, v in result.profile_samples.items() if v},
        "trial_validity": result.trial_validity,
        "writer_records": result.writer_records,
        "writer_history": result.writer_history,
    }


def _client_entry(args, url, pipe):
    profiler = cProfile.Profile() if args.cprofile else None
    try:
        if profiler:
            profiler.enable()
        record = uvloop.run(client(args, url))
        if profiler:
            profiler.disable()
            entries = getattr(pstats.Stats(profiler), "stats")
            record["profile_scope"] = "intrusive aggregate calls; not GIL-wait or per-thread attribution"
            record["profile_self_top"] = [
                dict(function=f"{key[0]}:{key[1]}:{key[2]}", calls=value[1], self_s=value[2], cumulative_s=value[3])
                for key, value in sorted(entries.items(), key=lambda item: item[1][2], reverse=True)[:40]
            ]
            record["profile_hotpaths"] = [
                {"function": f"{key[0]}:{key[1]}:{key[2]}", "calls": value[1], "self_s": value[2]}
                for key, value in entries.items() if key[2] in ("wait_for_headroom", "sleep", "_freeze", "_snapshot", "freeze_snapshot")
            ]
            record["profile_top"] = [
                {
                    "function": f"{key[0]}:{key[1]}:{key[2]}",
                    "calls": value[1],
                    "self_s": value[2],
                    "cumulative_s": value[3],
                }
                for key, value in sorted(
                    entries.items(), key=lambda item: item[1][3], reverse=True
                )[:25]
            ]
        pipe.send(record)
    except BaseException as exc:
        import traceback

        pipe.send({"fatal": f"{type(exc).__name__}: {exc}", "traceback": traceback.format_exc(),
                   "startup_connection": getattr(exc, "benchmark_startup_connection", None)})
    finally:
        pipe.close()


def run_isolated(args):
    context = mp.get_context("spawn")
    client_rx, client_tx = context.Pipe(duplex=False)
    with fixture_servers(args) as peers:
        if args.otlp_endpoint is None:
            args.otlp_endpoint = peers["otlp"][0] if "otlp" in peers else None
        worker = context.Process(target=_client_entry, args=(args, peers["inference"][0], client_tx))
        try:
            worker.start()
            client_tx.close()
            timeout = args.warmup + args.duration + 2 * args.chunks / args.rate + 60
            if not client_rx.poll(timeout):
                raise TimeoutError("client benchmark completion")
            record = client_rx.recv()
            worker.join(timeout=10)
            record.update(
                scenario=args.scenario, concurrency=args.concurrency, rate=args.rate,
                repetition=args.repetition, fixture_processes={name: peer[1] for name, peer in peers.items()},
            )
            if args.observation and args.trace_mode != "benchmark" and args.trace_export:
                from benchmarks.trace_receiver import receiver_evidence

                record["trace_receiver"] = receiver_evidence(
                    peers["otlp"][0] if "otlp" in peers else None,
                    record.get("trace_receiver_expected"),
                    (record.get("output_diagnostics") or {}).get("observer"),
                )
            return record
        finally:
            if worker.pid is not None:
                if worker.is_alive():
                    worker.terminate()
                worker.join(timeout=5)
                if worker.is_alive():
                    worker.kill()
                    worker.join()
            client_rx.close()
            client_tx.close()


def argument_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--identity-mode", choices=("random", "prepared"), default="random",
                        help="random retains the original fixture; prepared matches SessionStream trial/ordinal identities")
    parser.add_argument("--scenario", choices=("all", *SCENARIOS), default="all")
    parser.add_argument("--concurrency", type=int, nargs="+", default=[1000])
    parser.add_argument("--warmup", type=float, default=5)
    parser.add_argument("--duration", type=float, default=20)
    parser.add_argument("--chunks", type=int, default=64)
    parser.add_argument("--rate", type=float, default=20)
    parser.add_argument("--request-rate", type=float, help="offered requests per second through the production open-loop scheduler")
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--payload-bytes", type=int, default=4096)
    parser.add_argument("--framing", choices=("normal", "split", "coalesced"), default="normal")
    parser.add_argument("--non-stream", action="store_true")
    parser.add_argument("--results-refresh", action="store_true", help="query the live result service every five seconds in a separate process")
    parser.add_argument("--workbench-refresh", action="store_true", help="query the React workbench's bounded visible data flow")
    parser.add_argument("--live-tui", action="store_true", help="render observer snapshots in an isolated PTY process")
    parser.add_argument("--observation", action="store_true", help="enable production observer in full scenario")
    parser.add_argument("--start-notifications", action="store_true", help="enable reliable Rust request-start notifications in production execution scenarios")
    parser.add_argument("--trace-mode", choices=("benchmark", "observe", "debug"), default="benchmark")
    parser.add_argument("--no-trace-export", action="store_false", dest="trace_export", help="retain Trace construction without OTLP export for overhead calibration")
    parser.add_argument("--trace-sample-rate", type=float, default=.01)
    parser.add_argument("--otlp-endpoint", help="diagnostic-only real OTLP backend base URL; otherwise use the isolated Go sink")
    parser.add_argument("--correlate-requests", action="store_true", help="intrusive per-request client/server timing; not qualification")
    parser.add_argument(
        "--fault",
        choices=(
            "none",
            "http",
            "disconnect",
            "stream",
            "cancel",
            "metrics-overload",
            "saver-overload",
        ),
        default="none",
    )
    parser.add_argument("--writer-capacity", type=int, default=8192, help="benchmark-only record capacity")
    parser.add_argument("--writer-headroom", type=int, help="benchmark-only admission wait threshold; default capacity/4")
    parser.add_argument("--writer-diagnostics", action="store_true", help="instrument producer/consumer counts and waiting; diagnostic runs only")
    parser.add_argument("--sqlite-checkpoint-pages", type=int, default=0, help="diagnostic process SQLite WAL checkpoint interval")
    parser.add_argument("--sqlite-cache-kib", type=int, default=0, help="diagnostic process SQLite page cache")
    parser.add_argument("--result-owner", choices=("threads", "process"), default="threads", help="diagnostic prototype only")
    parser.add_argument("--discard-results", choices=("backends", "all"), help="diagnostic only: omit backend workloads or the entire result path")
    parser.add_argument("--profile", action="store_true")
    parser.add_argument(
        "--cprofile", action="store_true", help="also enable intrusive call profiling"
    )
    parser.add_argument(
        "--writer-batch-size", type=int, default=100, help="benchmark-only batch-size comparison"
    )
    parser.add_argument(
        "--transport",
        choices=("native-rust",),
        default="native-rust",
        help="native-rust uses the production executor",
    )
    parser.add_argument(
        "--json", action="store_true", help="machine-readable stdout; no JSON artifact"
    )
    return parser


def main():
    parser = argument_parser()
    args = parser.parse_args()
    if args.start_notifications and (args.transport != "native-rust" or args.scenario in {"raw", "native", "all"}):
        parser.error("--start-notifications requires a native-rust execution scenario")
    if args.trace_mode != "benchmark" and not args.observation:
        parser.error("--trace-mode observe/debug requires --observation")
    if args.correlate_requests and (args.scenario != "full" or args.non_stream or args.framing != "normal" or args.fault != "none"):
        parser.error("--correlate-requests requires full, normal, successful streaming requests")
    if args.otlp_endpoint and not (args.observation and args.trace_mode != "benchmark" and args.trace_export):
        parser.error("--otlp-endpoint requires --observation, observe/debug mode and Trace export")
    if args.request_rate is not None and (not 0 < args.request_rate < float("inf") or args.scenario != "full"):
        parser.error("--request-rate requires a finite positive rate and --scenario full")
    if not 0 <= args.trace_sample_rate <= 1:
        parser.error("--trace-sample-rate must be in [0,1]")
    if (args.results_refresh or args.workbench_refresh) and not args.observation:
        parser.error("--results-refresh requires --observation")
    if args.live_tui and not args.observation:
        parser.error("--live-tui requires --observation")
    if args.observation and (args.scenario != "full" or args.transport != "native-rust"):
        parser.error("--observation requires --scenario full --transport native-rust")
    if args.writer_capacity < 1 or (args.writer_headroom is not None and not 1 <= args.writer_headroom <= args.writer_capacity):
        parser.error("require 1 <= writer-headroom <= writer-capacity")
    if (args.writer_capacity != 8192 or args.writer_headroom is not None or args.writer_diagnostics) and args.scenario != "full":
        parser.error("writer capacity experiments require --scenario full")
    if args.result_owner == "process" and (args.scenario != "full" or args.profile or args.discard_results or args.observation or args.live_tui):
        parser.error("process owner is an isolated diagnostic prototype")
    if args.result_owner == "process" and (args.writer_capacity <= 2 * args.writer_batch_size or
            (args.writer_headroom is not None and args.writer_headroom > args.writer_capacity - 2 * args.writer_batch_size)):
        parser.error("process capacity must reserve two complete output batches")
    if args.discard_results and (args.scenario != "full" or args.observation or args.results_refresh or args.workbench_refresh or args.live_tui):
        parser.error("discard-results requires full without result consumers")
    if args.sqlite_cache_kib < 0 or (args.sqlite_cache_kib and args.result_owner != "process"):
        parser.error("sqlite-cache-kib requires the diagnostic process owner")
    if args.sqlite_checkpoint_pages < 0 or (args.sqlite_checkpoint_pages and args.result_owner != "process"):
        parser.error("sqlite-checkpoint-pages requires the diagnostic process owner")
    args.profile |= args.cprofile and args.result_owner != "process"
    if args.fault in ("cancel", "metrics-overload", "saver-overload") and args.scenario != "full":
        parser.error("the cancellation fixture requires --scenario full")
    if args.writer_batch_size not in (100, 256, 512, 1024):
        parser.error("writer-batch-size must be 100, 256, 512 or 1024")
    if (
        min(*args.concurrency, args.warmup, args.duration, args.chunks, args.rate, args.repetitions)
        <= 0
        or args.payload_bytes < 64
    ):
        parser.error("positive values and payload-bytes >= 64 required")
    from benchmarks.result_diagnostics import source_identity
    environment = {
        **source_identity(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "cpus": os.cpu_count(),
        "aiohttp": version("aiohttp"),
        "orjson": version("orjson"),
        "uvloop": version("uvloop"),
        "implementation_file": sys.modules["perf_benchmark"].__file__,
        "harness_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
        "fixture_sha256": sha256(Path(__file__).with_name("client_saturation_server.go").read_bytes()).hexdigest(),
    }
    scenarios = SCENARIOS if args.scenario == "all" else (args.scenario,)
    failed = False
    with tempfile.TemporaryDirectory(prefix="client-saturation-go-") as build:
        args.fixture_binary = str(Path(build) / "fixture")
        subprocess.run(
            ["go", "build", "-mod=readonly", "-trimpath", "-o", args.fixture_binary,
             str(Path(__file__).with_name("client_saturation_server.go"))],
            cwd=Path(__file__).resolve().parent, check=True,
        )
        environment["go"] = subprocess.check_output(["go", "version"], text=True).strip()
        if args.correlate_requests:
            args.correlated_fixture_binary = str(Path(build) / "correlated-fixture")
            subprocess.run(
                ["go", "test", "-c", "-mod=readonly", "-trimpath", "-o", args.correlated_fixture_binary,
                 str(Path(__file__).with_name("client_saturation_server.go")),
                 str(Path(__file__).with_name("request_correlation_server_test.go"))],
                cwd=Path(__file__).resolve().parent, check=True,
            )
        for concurrency in args.concurrency:
            for repetition in range(1, args.repetitions + 1):
                for scenario in scenarios:
                    case = argparse.Namespace(
                        **{
                            **vars(args),
                            "scenario": scenario,
                            "concurrency": concurrency,
                            "repetition": repetition,
                        }
                    )
                    record = run_isolated(case)
                    record["environment"] = environment
                    failed |= bool(
                        record.get("fatal")
                        or record.get("failed")
                        or record.get("cancelled")
                        or record.get("accuracy_errors")
                    )
                    print(
                        json.dumps(record, separators=(",", ":") if args.json else None), flush=True
                    )
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
