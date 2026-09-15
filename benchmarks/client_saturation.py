"""Opt-in, process-isolated client measurements; no production telemetry changes."""

from __future__ import annotations

from perf_benchmark.core.profiles import Continuation

import argparse
import asyncio
from contextlib import AsyncExitStack, ExitStack, contextmanager, suppress
import cProfile
import gc
from hashlib import sha256
from dataclasses import dataclass, field
from importlib.metadata import version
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
from time import perf_counter_ns, process_time_ns, thread_time_ns
from unittest.mock import patch
from typing import cast
from collections.abc import Mapping
from perf_benchmark.pipeline.contracts import MetricsPlugin, SaverPlugin
from perf_benchmark.runtime.http_executor import HttpRequestPlugin
from perf_benchmark.pipeline.scheduling import SchedulerBase
from perf_benchmark.pipeline.registry import StageBinding

import aiohttp
import orjson
import uvloop

from perf_benchmark.core.models import Run, Session, Trial, Turn
from perf_benchmark.pipeline.resources import finish_task, own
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
    AttemptResult,
    ExecutorTrial,
)
from perf_benchmark.pipeline.contracts.facts import TrialFact, TrialSchedulingFact
from perf_benchmark.pipeline.contracts.scheduler import TrialExecution
from perf_benchmark.pipeline.measurement import ResponseTrace
from perf_benchmark.pipeline.execution import ExecutionEngine
from perf_benchmark.pipeline.payloads import BlobStore
from perf_benchmark.runtime import response as response_decoder
from perf_benchmark.runtime.http_executor import HttpExecutorRuntime
from perf_benchmark.runtime.go_executor import GoHttpExecutorRuntime
from perf_benchmark.runtime.attempt import AttemptSignal
from perf_benchmark.pipeline.execution import emit_attempt_observations
from perf_benchmark.pipeline.metrics import MetricsRuntime
from perf_benchmark.pipeline.saver import SaverRuntime
from perf_benchmark.pipeline.scheduling import StandardTurnStrategy, run_workload
from perf_benchmark.plugins import create_registry
from perf_benchmark.runtime.cancellation import CancellationToken

TEXT = "\u4f60abcdefg"
EVENT_LINE = b"data: " + orjson.dumps({"choices": [{"delta": {"content": TEXT}}]})
EVENT = EVENT_LINE + b"\n\n"
EMPTY_EVENT = b'data: {"choices":[{"delta":{"role":"assistant","content":""}}]}\n\n'
SCENARIOS = ("raw", "single", "multi", "full", "hook")


def percentile(values, ratio=0.99):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * ratio))]


def overlap_ns(start, end, window_start, window_end):
    return max(0, min(end, window_end) - max(start, window_start))


def resident_mib():
    # Called only before the measurement window and after resource cleanup.
    return int(subprocess.check_output(["ps", "-o", "rss=", "-p", str(os.getpid())])) / 1024


class RawFramer:
    """Count the known fixture's complete records, not substrings in TCP buffers."""

    def __init__(self):
        self.tail = b""
        self.events = 0
        self.usage = None
        self.done = False

    def feed(self, data):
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
    succeeded: int = 0
    failed: int = 0
    cancelled: int = 0
    accuracy_errors: int = 0
    overloads: int = 0
    committed: int = 0
    committed_after: int = 0
    fatal: str | None = None
    lag: list = field(default_factory=list)
    ttft: list = field(default_factory=list)
    e2e: list = field(default_factory=list)
    peaks: dict = field(default_factory=dict)
    rss_samples: list = field(default_factory=list)
    profile_samples: dict = field(
        default_factory=lambda: {"offer_us": [], "decode_cpu_us": [], "decode_lag_us": []}
    )
    cpu_start: int = 0
    cpu_end: int = 0
    rss_initial: float = 0
    transport_outcomes: dict = field(
        default_factory=lambda: {"started": 0, "succeeded": 0, "failed": 0, "cancelled": 0}
    )
    body_sizes: set = field(default_factory=set)
    cleanup_errors: list = field(default_factory=list)
    first_body_sha256: str | None = None
    start_notifications: int = 0
    notification_lag_max_ns: int = 0
    notification_phases: dict = field(default_factory=lambda: {
        phase: {"count": 0, "max_lag_ns": 0} for phase in ("warmup", "measurement", "drain")
    })

    def contains(self, at):
        return self.start <= at < self.end

    def turn(self, turn, expected, streaming):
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
        self._record("record_attempt", turn, result)

    def record_turn(self, turn, trace=None):
        if trace is not None and self.args.transport == "native-go":
            for _, at, chars in trace.samples:
                if self.result.contains(at):
                    self.result.events += 1
                    self.result.chars += chars
        self.result.turn(turn, self.args.chunks, not self.args.non_stream)
        request = turn.measurements.request
        if (
            self.args.non_stream
            and self.args.transport == "native-go"
            and turn.status == "succeeded"
            and self.result.contains(request.response_completed_ns or 0)
        ):
            self.result.chars += request.output_chars
        self._record("record_turn", turn, trace)

    def record_session(self, session):
        self._record("record_session", session)

    def record_occupancy(self, *args):
        self._record("record_occupancy", *args)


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
            response = await self.request.__aenter__()
        except BaseException as exc:
            self.result.transport_outcomes[
                "cancelled" if isinstance(exc, asyncio.CancelledError) else "failed"
            ] += 1
            raise
        original_chunks = response.chunks

        async def chunks():
            async for chunk in original_chunks():
                self.last = chunk.received_ns
                if self.result.contains(chunk.received_ns):
                    self.result.reads += 1
                    self.result.bytes += len(chunk.data)
                yield chunk

        response.chunks = chunks
        return response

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


class GoDriver:
    """Private comparison adapter; request preparation and admission stay in Python."""

    process: asyncio.subprocess.Process | None
    reader: asyncio.Task[None] | None

    def __init__(self, binary, result):
        self.binary, self.result = binary, result
        self.process = self.reader = None
        self.pending = {}
        self.requests = {}
        self.error = None
        self._close_task = None
        self.sequence = 0
        self.anchor_ns = 0
        self.uncertainty_ns = 0
        self.handoff_ms = []
        self.stats = {}

    async def open(self):
        self.process = await asyncio.create_subprocess_exec(
            self.binary,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            limit=4 * 1024 * 1024,
        )
        self.reader = asyncio.create_task(self._read())
        candidates = []
        for _ in range(5):
            before = perf_counter_ns()
            value = await self.call("hello")
            after = perf_counter_ns()
            # Map a Go elapsed duration to a Python-local anchor. Never subtract
            # clocks from different runtimes to derive TTFT/ITL/E2E.
            candidates.append((after - before, (before + after) // 2 - value["elapsed_ns"]))
        roundtrip, self.anchor_ns = min(candidates)
        self.uncertainty_ns = roundtrip // 2

    async def _read(self):
        assert self.process is not None and self.process.stdout is not None
        try:
            while line := await self.process.stdout.readline():
                value = orjson.loads(line)
                self._resolve(value["id"], value=value)
            if self.pending:
                raise RuntimeError("Go worker exited with requests pending")
        except BaseException as exc:
            self.error = exc
            for token in tuple(self.pending):
                self._resolve(token, error=exc)

    def _resolve(self, token, *, value=None, error=None):
        future = self.pending.pop(token)
        before = self.requests.pop(token, None)
        if before is not None:
            assert value is not None or error is not None
            outcome = (
                "failed"
                if error is not None
                else "cancelled"
                if value is not None and value["cancelled"]
                else "failed"
                if value is not None and value["error"]
                else "succeeded"
            )
            self.result.transport_outcomes[outcome] += 1
            if value is not None:
                self.handoff_ms.append(
                    max(0, perf_counter_ns() - before - value["duration_ns"]) / 1e6
                )
                self.result.http_ns += value["http_ns"]
                self.result.reads += value["reads"]
                self.result.bytes += value["bytes"]
                self.result.events += value["window_events"]
                self.result.chars += value["window_chars"]
        if not future.done():
            if error is None:
                future.set_result(value)
            else:
                future.set_exception(error)
                # Its caller may already have been cancelled; close also raises it.
                future.exception()

    def send(self, kind, *, before=None, **fields):
        if self.error is not None:
            raise self.error
        self.sequence += 1
        token = self.sequence
        encoded = orjson.dumps({"id": token, "kind": kind, **fields}) + b"\n"
        future = asyncio.get_running_loop().create_future()
        self.pending[token] = future
        if kind == "request":
            self.requests[token] = before if before is not None else perf_counter_ns()
            self.result.transport_outcomes["started"] += 1
        try:
            assert self.process is not None and self.process.stdin is not None
            self.process.stdin.write(encoded)
        except BaseException as exc:
            self._resolve(token, error=exc)
            raise
        return token, future

    async def call(self, kind, **fields):
        assert self.process is not None and self.process.stdin is not None
        _, future = self.send(kind, **fields)
        await self.process.stdin.drain()
        return await future

    async def execute(self, prepared, streaming, retain):
        assert self.process is not None and self.process.stdin is not None
        before = perf_counter_ns()
        try:
            body = b"".join(prepared.body.segments)
            self.result.body_sizes.add(len(body))
            if self.result.first_body_sha256 is None:
                self.result.first_body_sha256 = sha256(body).hexdigest()
            token, future = self.send(
                "request",
                before=before,
                url=prepared.spec.url,
                headers=prepared.spec.headers,
                body=orjson.Fragment(body),
                stream=streaming,
                retain=retain,
            )
        finally:
            prepared.body.release()
        try:
            await self.process.stdin.drain()
            return await asyncio.shield(future)
        except asyncio.CancelledError:
            if not future.done():
                self.process.stdin.write(orjson.dumps({"kind": "cancel", "target": token}) + b"\n")
            settlement = asyncio.create_task(asyncio.wait_for(asyncio.shield(future), 5))
            try:
                value = await finish_task(settlement)
            except asyncio.CancelledError:
                value = settlement.result()
            return {**value, "cancel_requested": True}

    async def close(self):
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._close())
        await finish_task(self._close_task)

    async def _close(self):
        if self.process is None:
            return
        assert self.process.stdin is not None and self.reader is not None
        self.process.stdin.close()
        with suppress(BrokenPipeError, ConnectionResetError):
            await self.process.stdin.wait_closed()
        try:
            await asyncio.wait_for(self.process.wait(), 10)
        except TimeoutError:
            self.process.kill()
            await self.process.wait()
            await self.reader
            raise
        await self.reader
        if self.error is not None:
            raise self.error
        if self.process.returncode != 0:
            raise RuntimeError(f"Go worker exited with {self.process.returncode}")


class GoRuntime(HttpExecutorRuntime):
    def __init__(self, plugin, settings, cancellation, driver):
        super().__init__(plugin, settings, cancellation)
        self.driver = driver

    async def prepare(self):
        await self.driver.open()

    def _create_response_decoder(self, spec):
        return None

    async def execute_attempt(self, prepared, signal):
        value = prepared.input
        retain = value.turn.context_mode == "live" and not value.is_final_turn
        task = asyncio.current_task()
        assert task is not None
        signal.bind(task.cancel)
        try:
            value = await self.driver.execute(prepared, prepared.spec.streaming, retain)
        finally:
            await self.release(prepared)
        outcome = AttemptResult(
            prepared.input.turn.id,
            prepared.input.attempt,
            request_facts=prepared.request_facts,
        )
        request = outcome.request
        request.attempts = prepared.input.attempt
        request.response_mode = "stream" if prepared.spec.streaming else "non_stream"
        request.started_ns = self.driver.anchor_ns + value["start_ns"]
        request.response_completed_ns = request.started_ns + value["duration_ns"]
        request.http_status = value["status"]
        samples = tuple(
            (index, request.started_ns + delta, chars) for index, delta, chars in value["samples"]
        )
        request.output_event_count, request.output_chars = len(samples), value["chars"]
        if samples:
            request.first_output_ns, request.last_output_ns = samples[0][1], samples[-1][1]
        outcome.usage = value["usage"] or {}
        outcome.trace = ResponseTrace(
            prepared.input.turn.id, samples, prepared.input.attempt
        )
        if value.get("cancelled") or value.get("cancel_requested"):
            outcome.status, outcome.error = "cancelled", "benchmark cancelled"
        elif value["error"]:
            outcome.status, outcome.error = "failed", value["error"]
        elif retain:
            outcome.continuation_payload = orjson.dumps(
                {"role": "assistant", "content": value["content"]}
            )
        return outcome

    async def _close(self):
        async with AsyncExitStack() as resources:
            own(resources, super()._close)
            await self.driver.close()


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
        for mode in (("inference", "otlp") if args.observation else ("inference",)):
            process = resources.enter_context(subprocess.Popen(
                [args.fixture_binary, "-mode", mode, "-chunks", str(args.chunks),
                 "-rate", str(args.rate), "-framing", args.framing, "-fault", args.fault],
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


def make_session(ref, trial_id, chunks, live=False):
    session = Session(
        trial_id=trial_id,
        turns=[
            Turn(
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
            "single-turn-closed-loop",
            {
                "max_concurrency": args.concurrency,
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


def observe(runtime, result, args, stack):
    if args.scenario != "raw" and args.transport == "native-go":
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
            if request.started_ns is not None:
                result.http_requests += 1
                result.http_ns += overlap_ns(
                    request.started_ns, request.response_completed_ns,
                    result.start, result.end,
                )
            return outcome

        runtime.execute_attempt = observed_execute
        return
    original_post = runtime.transport.request

    def observed_post(*a, **k):
        result.body_sizes.add(k["body"].content_length)
        if result.first_body_sha256 is None:
            digest = sha256()
            for segment in k["body"].segments:
                digest.update(segment)
            result.first_body_sha256 = digest.hexdigest()
        return ObservedRequest(original_post(*a, **k), result)

    runtime.transport.request = observed_post
    if runtime.decoder is None:
        return
    offer = runtime.decoder._offer

    def observed_offer(*values):
        sampled = args.profile and result.reads % 128 == 0
        before = perf_counter_ns() if sampled else 0
        try:
            return offer(*values)
        except response_decoder.StreamDecoderOverloaded:
            result.overloads += 1
            raise
        finally:
            if sampled:
                result.profile_samples["offer_us"].append((perf_counter_ns() - before) / 1000)

    runtime.decoder._offer = observed_offer
    if args.profile:
        feed = response_decoder._DecodeState.feed

        def measured_feed(state, chunk):
            sampled = len(state.samples) % 128 == 0
            cpu = thread_time_ns() if sampled else 0
            if sampled:
                result.profile_samples["decode_lag_us"].append(
                    (perf_counter_ns() - chunk.received_ns) / 1000
                )
            try:
                return feed(state, chunk)
            finally:
                if sampled:
                    result.profile_samples["decode_cpu_us"].append((thread_time_ns() - cpu) / 1000)

        stack.enter_context(patch.object(response_decoder._DecodeState, "feed", measured_feed))


async def monitor(result, queues):
    await asyncio.sleep(max(0, (result.start - perf_counter_ns()) / 1e9))
    result.cpu_start = process_time_ns()
    expected = perf_counter_ns() + 10_000_000
    while perf_counter_ns() < result.end:
        await asyncio.sleep(max(0, (min(expected, result.end) - perf_counter_ns()) / 1e9))
        now = perf_counter_ns()
        if now < result.end:
            result.lag.append(max(0, now - expected) / 1e6)
            for name, queue in queues.items():
                result.peaks[name] = max(result.peaks.get(name, 0), queue.qsize())
            if len(result.lag) % 100 == 0:
                scale = 1024**2 if sys.platform == "darwin" else 1024
                result.rss_samples.append(
                    resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / scale
                )
        expected = now + 10_000_000
    result.cpu_end = process_time_ns()


async def client(args, url):
    result = Result()
    process_probe = None
    observation_metrics = None
    refresh_stats = {}
    driver = (
        GoDriver(args.go_binary, result)
        if args.transport == "go" and args.scenario != "raw"
        else None
    )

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
                    enabled=True, port=port, otlp_endpoint=args.otlp_endpoint + "/v1/traces",
                    trace_enabled=args.trace, sample_rate=args.trace_sample_rate,
                )
                observation = ObservationRuntime(ctx.observation)
                resources.push_async_callback(close_resource, observation)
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
            collector = metrics_runtime = sink = engine = result_process = None
            if args.scenario == "full":
                if args.result_process:
                    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
                    from benchmarks.result_process import ResultProcess
                    result_process = await ResultProcess.create(
                        ctx.binding("metrics"), ctx.binding("saver"), run, ctx,
                    )
                    sink, metrics_runtime = result_process.saver, result_process.metrics
                    resources.push_async_callback(close_resource, sink)
                else:
                    sink = await SaverRuntime.create(
                        cast(SaverPlugin, ctx.binding("saver").plugin), run, SaverContext(ctx.base_dir, ctx.cancellation),
                    )
                    resources.push_async_callback(close_resource, sink)
                    metrics_runtime = await MetricsRuntime.create(
                        cast(MetricsPlugin, ctx.binding("metrics").plugin), MetricsContext(ctx.cancellation, ctx.seed),
                        publish_results=sink.write_results,
                    )
                resources.push_async_callback(close_resource, metrics_runtime)
                if observation:
                    await observation.start(sink, {
                        "plugin": "sqlite", "settings": {"path": str(root / "results.db")},
                    }, run)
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
            runtime = (
                GoRuntime(
                    executor,
                    executor.settings_for_trial(executor_trial),
                    ctx.cancellation,
                    driver,
                )
                if driver
                else await executor.create_runtime(executor_trial, ExecutorContext(ctx.cancellation))
            )
            assert isinstance(runtime, HttpExecutorRuntime)
            if args.decoder_workers == "one" and args.scenario != "raw" and not driver:
                resources.enter_context(
                    patch.object(response_decoder.os, "cpu_count", return_value=1)
                )
            if sink:
                assert metrics_runtime is not None
                strategy = StandardTurnStrategy(
                    scheduler_binding.settings,
                    plan,
                    perf_counter_ns(), seed=ctx.seed, reuse_session_arrival=False,
                )
                engine = ExecutionEngine(
                    run,
                    runtime,
                    recorder,
                    sink,
                    trial_ctx,
                    strategy,
                )
                await engine.open()
                engine.open_ready_window(plan.resources.ready_capacity)
                resources.push_async_callback(close_resource, engine)
            else:
                resources.push_async_callback(close_resource, runtime)
                if args.scenario == "raw":
                    await runtime.transport.prepare()
                else:
                    await runtime.prepare()
            if not driver:
                observe(runtime, result, args, resources)
            decoder_worker_count = runtime.decoder.worker_count if runtime.decoder else 0
            if args.transport == "native-go" and args.scenario != "raw":
                sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
                from benchmarks.process_probe import ProcessProbe

                assert isinstance(runtime, GoHttpExecutorRuntime) and runtime.worker.process is not None
                process_probe = ProcessProbe(runtime.worker.process.pid)
                resources.push_async_callback(close_resource, process_probe)
                await process_probe.ready()
            if args.profile:
                gc_starts = {}

                def measured_gc(phase, info):
                    generation = info["generation"]
                    if phase == "start":
                        gc_starts[generation] = perf_counter_ns()
                    elif generation in gc_starts:
                        result.profile_samples.setdefault(f"gc_{generation}_us", []).append(
                            (perf_counter_ns() - gc_starts.pop(generation)) / 1000
                        )

                gc.callbacks.append(measured_gc)
                resources.callback(gc.callbacks.remove, measured_gc)
            if sink:
                assert metrics_runtime is not None
                metrics_runtime.writer.batch_size = args.writer_batch_size
                sink.writer.batch_size = args.writer_batch_size
            if args.profile and sink and not result_process:
                assert metrics_runtime is not None
                for label, writer in (("metrics", metrics_runtime.writer), ("saver", sink.writer)):
                    original = writer.backend.write_batch
                    result.profile_samples[label + "_batch_cpu_us"] = []
                    result.profile_samples[label + "_batch_wall_us"] = []

                    def measured_batch(items, original=original, label=label):
                        before, cpu = perf_counter_ns(), thread_time_ns()
                        try:
                            return original(items)
                        finally:
                            result.profile_samples[label + "_batch_cpu_us"].append(
                                (thread_time_ns() - cpu) / 1000
                            )
                            result.profile_samples[label + "_batch_wall_us"].append(
                                (perf_counter_ns() - before) / 1000
                            )

                    writer.backend.write_batch = measured_batch

            async def sessions():
                while (
                    not result.end or perf_counter_ns() < result.end
                ) and not ctx.cancellation.is_cancelled():
                    yield make_session(ref, trial.id, args.chunks)

            if args.results_refresh:
                refresh = await asyncio.create_subprocess_exec(
                    sys.executable, str(Path(__file__).with_name("results_refresh.py")), str(root), run.id,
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
            stream = sessions() if engine else None
            async with aiohttp.ClientSession() as control:
                result.rss_initial = resident_mib()
                async with control.post(
                    url + "/control/start", json={"warmup": args.warmup, "duration": args.duration}
                ) as response:
                    window = await response.json()
                result.start, result.end = window["start"], window["end"]
                if process_probe:
                    process_probe.window(result.start, result.end)
                if result_process:
                    await result_process.window(result.start, result.end)
                if driver:
                    await driver.call(
                        "window",
                        start=result.start - driver.anchor_ns,
                        end=result.end - driver.anchor_ns,
                        concurrency=args.concurrency,
                    )
                queues = {}
                if runtime.decoder:
                    queues.update({f"decoder-{i}": q for i, q in enumerate(runtime.decoder.queues)})
                if sink:
                    assert metrics_runtime is not None
                    queues.update(metrics=metrics_runtime.writer.queue, saver=sink.writer.queue)
                monitor_task = asyncio.create_task(monitor(result, queues))

                def count_committed():
                    with sqlite3.connect(root / "results.db") as db:
                        return db.execute("SELECT count(*) FROM turns").fetchone()[0]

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

                async def raw_turn(session, turn, prepared):
                    framer = RawFramer()
                    first_output = None
                    body = bytearray()
                    request = cast(ObservedRequest, runtime.transport.request(
                        prepared.spec.url, body=prepared.body, headers=prepared.spec.headers
                    ))
                    async with request as response:
                        if response.status != 200:
                            raise RuntimeError(f"HTTP {response.status}")
                        async for chunk in response.chunks():
                            if args.non_stream:
                                body.extend(chunk.data)
                            else:
                                count = framer.feed(chunk.data)
                                if count and first_output is None:
                                    first_output = chunk.received_ns
                                if result.contains(chunk.received_ns):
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

                async def worker():
                    while perf_counter_ns() < result.end and not ctx.cancellation.is_cancelled():
                        session = make_session(ref, trial.id, args.chunks, args.scenario == "multi")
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
                                if args.scenario == "raw":
                                    await raw_turn(session, turn, prepared)
                                else:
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
                                turn.fail(type(exc).__name__)
                                if args.scenario == "raw":
                                    result.failed += 1
                                else:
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
                        if perf_counter_ns() < result.end:
                            await self.engine.run(session, admission)

                    async def cancel(self, session, reason):
                        await self.engine.cancel(session, reason)

                    def record_queue(self, kind, value):
                        self.engine.record_queue(kind, value)

                    def record_scheduling(self, fact):
                        self.engine.record_scheduling(fact)

                    async def worker_started(self, index):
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
                        await asyncio.gather(*(worker() for _ in range(args.concurrency)))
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
                        )
                        report = await collector.finalize(trial, fact)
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
                if result_process:
                    await result_process.collect_stats()
                if process_probe:
                    await process_probe.collect()
                if driver:
                    driver.stats = await driver.call("stats")
                async with control.get(url + "/control/stats") as response:
                    server_stats = await response.json()
                scheduler_workers = run.event_counts.get(SCHEDULER_WORKER_STARTED, 0)
                hook_drops = run.dropped_hook_event_count
                if observation:
                    # Diagnostic scrape after the measurement window, never on a request path.
                    try:
                        async with control.get(f"http://127.0.0.1:{observation.settings.port}/metrics") as response:
                            observation_metrics = await response.text()
                    except Exception as exc:
                        observation_metrics = f"unavailable: {type(exc).__name__}"
        database_bytes = sum(path.stat().st_size for path in root.glob("results.db*"))
    duration = args.duration
    cpu = max(0, result.cpu_end - result.cpu_start) / 1e9
    probe_stats = process_probe.stats if process_probe else None
    return {
        "scenario": args.scenario,
        "observation": bool(observation),
        "start_notifications_enabled": args.start_notifications,
        "start_notifications": result.start_notifications,
        "notification_lag_max_ms": result.notification_lag_max_ns / 1e6,
        "notification_phases": {key: {"count": value["count"], "max_lag_ms": value["max_lag_ns"] / 1e6}
                                for key, value in result.notification_phases.items()},
        "trace_enabled": args.trace,
        "trace_sample_rate": args.trace_sample_rate,
        "observation_degraded": observation.degraded if observation else False,
        "observation_metrics": observation_metrics,
        "results_refresh": refresh_stats,
        "concurrency": args.concurrency,
        "rate": args.rate,
        "repetition": args.repetition,
        "duration": duration,
        "warmup": args.warmup,
        "payload_bytes": args.payload_bytes,
        "framing": args.framing,
        "request_body_bytes": sorted(result.body_sizes),
        "first_body_sha256": result.first_body_sha256,
        "decoder_workers": args.decoder_workers,
        "profile": args.profile,
        "transport": "go-prototype" if driver else "python" if args.scenario == "raw" else "native-go",
        "writer_batch_size": args.writer_batch_size,
        "decoder_worker_count": decoder_worker_count,
        "requests_s": result.requests / duration,
        "events_s": result.events / duration,
        "network_reads_s": None if args.transport == "native-go" and args.scenario != "raw" else result.reads / duration,
        "bytes_s": None if args.transport == "native-go" and args.scenario != "raw" else result.bytes / duration,
        "output_chars": result.chars,
        "target_pct": result.events / duration / (args.concurrency * args.rate),
        "average_in_flight": result.http_ns / (result.end - result.start),
        "loop_lag_p99_ms": percentile(result.lag),
        "result_process": {**result_process.stats, "exit_code": result_process.process.exitcode}
        if result_process else None,
        "request_host_and_result_cpu_seconds": cpu + (result_process.stats.get("cpu_seconds", 0) if result_process else 0),
        "cpu_seconds": cpu,
        "cpu_cores": cpu / duration,
        "execution_process_measurement": probe_stats,
        "host_and_executor_cpu_seconds": sum(probe_stats["cpu_seconds"].values()) if probe_stats is not None else None,
        "rss_high_water_mib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        / (1024**2 if sys.platform == "darwin" else 1024),
        "rss_high_water_samples_mib": result.rss_samples,
        "result_database_bytes": database_bytes,
        "rss_before_mib": result.rss_initial,
        "rss_after_cleanup_mib": resident_mib(),
        "ttft_p99_ms": percentile(result.ttft),
        "e2e_p99_ms": percentile(result.e2e),
        "queue_peaks": result.peaks,
        "decoder_overloads": result.overloads,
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
        "go": {
            "cpu_seconds": driver.stats["cpu_seconds"],
            "cpu_cores": driver.stats["cpu_seconds"] / duration,
            "rss_high_water_mib": driver.stats["rss_high_water_mib"],
            "loop_lag_p99_ms": driver.stats["loop_lag_p99_ms"],
            "clock_uncertainty_ms": driver.uncertainty_ns / 1e6,
            "http_to_lifecycle_gap_p99_ms": percentile(driver.handoff_ms),
            "pending_after_cleanup": len(driver.pending),
            "exit_code": driver.process.returncode if driver.process is not None else None,
        }
        if driver
        else None,
        "cleanup": {
            "ready_requests": 0,
            "http_open": runtime.transport._session is not None,
            "decoder_open": runtime.decoder is not None and not runtime.decoder.closed,
            "execution_open": hasattr(runtime, "worker") and runtime.worker.process is not None and runtime.worker.process.returncode is None,
            "execution_pending": len(runtime.worker.pending) if hasattr(runtime, "worker") else 0,
            "errors": result.cleanup_errors,
        },
        "profile_samples_p99": {k: percentile(v) for k, v in result.profile_samples.items()},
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

        pipe.send({"fatal": f"{type(exc).__name__}: {exc}", "traceback": traceback.format_exc()})
    finally:
        pipe.close()


def run_isolated(args):
    context = mp.get_context("spawn")
    client_rx, client_tx = context.Pipe(duplex=False)
    with fixture_servers(args) as peers:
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=("all", *SCENARIOS), default="all")
    parser.add_argument("--concurrency", type=int, nargs="+", default=[1000])
    parser.add_argument("--warmup", type=float, default=5)
    parser.add_argument("--duration", type=float, default=20)
    parser.add_argument("--chunks", type=int, default=64)
    parser.add_argument("--rate", type=float, default=20)
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--payload-bytes", type=int, default=4096)
    parser.add_argument("--framing", choices=("normal", "split", "coalesced"), default="normal")
    parser.add_argument("--decoder-workers", choices=("current", "one"), default="current")
    parser.add_argument("--non-stream", action="store_true")
    parser.add_argument("--results-refresh", action="store_true", help="query the live result service every five seconds in a separate process")
    parser.add_argument("--observation", action="store_true", help="enable production observer in full scenario")
    parser.add_argument("--start-notifications", action="store_true", help="enable reliable Go request-start notifications in production execution scenarios")
    parser.add_argument("--trace", action="store_true", help="enable sampled production Trace diagnostics")
    parser.add_argument("--trace-sample-rate", type=float, default=.01)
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
    parser.add_argument("--result-process", action="store_true", help="benchmark-only Metrics/Saver isolation")
    parser.add_argument("--profile", action="store_true")
    parser.add_argument(
        "--cprofile", action="store_true", help="also enable intrusive call profiling"
    )
    parser.add_argument(
        "--writer-batch-size", type=int, default=100, help="benchmark-only batch-size comparison"
    )
    parser.add_argument(
        "--transport",
        choices=("native-go", "go"),
        default="native-go",
        help="native-go uses the production executor; go retains the historical prototype comparison",
    )
    parser.add_argument(
        "--json", action="store_true", help="machine-readable stdout; no JSON artifact"
    )
    args = parser.parse_args()
    if args.start_notifications and (args.transport != "native-go" or args.scenario in {"raw", "all"}):
        parser.error("--start-notifications requires a native-go execution scenario")
    if args.trace and not args.observation:
        parser.error("--trace requires --observation")
    if not 0 <= args.trace_sample_rate <= 1:
        parser.error("--trace-sample-rate must be in [0,1]")
    if args.results_refresh and not args.observation:
        parser.error("--results-refresh requires --observation")
    if args.observation and (args.scenario != "full" or args.transport != "native-go"):
        parser.error("--observation requires --scenario full --transport native-go")
    args.profile |= args.cprofile
    if args.result_process and (args.scenario != "full" or args.writer_batch_size != 100):
        parser.error("--result-process requires full scenario and batch size 100")
    if args.fault in ("cancel", "metrics-overload", "saver-overload") and args.scenario != "full":
        parser.error("the cancellation fixture requires --scenario full")
    if not 1 <= args.writer_batch_size <= 100:
        parser.error("writer-batch-size must be in [1, 100]")
    if (
        min(*args.concurrency, args.warmup, args.duration, args.chunks, args.rate, args.repetitions)
        <= 0
        or args.payload_bytes < 64
    ):
        parser.error("positive values and payload-bytes >= 64 required")
    environment = {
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
            cwd=Path(__file__).resolve().parents[1] / "perf_benchmark", check=True,
        )
        environment["go"] = subprocess.check_output(["go", "version"], text=True).strip()
        args.go_binary = str(Path(build) / "worker")
        if args.transport == "go":
            environment["go"] = subprocess.check_output(["go", "version"], text=True).strip()
            subprocess.run(
                [
                    "go",
                    "build",
                    "-o",
                    args.go_binary,
                    str(Path(__file__).with_name("client_saturation_go.go")),
                ],
                check=True,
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
                        or record.get("decoder_overloads")
                    )
                    print(
                        json.dumps(record, separators=(",", ":") if args.json else None), flush=True
                    )
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
