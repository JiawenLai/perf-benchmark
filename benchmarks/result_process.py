"""Benchmark-only result-process experiment; not a registered production Stage.

Metrics/Saver business code runs unchanged in one spawned process. A single
producer batcher feeds it; two shared record budgets include queued and in-flight
records. Per-request computed results stay inside the result process.
"""
from __future__ import annotations

import asyncio
from collections.abc import Collection
from concurrent.futures import Future
from contextlib import suppress
from dataclasses import dataclass, fields
from io import BytesIO
import os
import pickle
import resource
import sys
from threading import Lock, Thread
from time import perf_counter, perf_counter_ns, process_time_ns, thread_time_ns
from types import MappingProxyType
from typing import Any

import multiprocess
from multiprocess.process import BaseProcess

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.async_writer import AsyncBatchWriter, BatchWriterOverloaded, _Call
from perf_benchmark.pipeline.context import MetricsContext, SaverContext
from perf_benchmark.pipeline.contracts.saver import SaverBackend
from perf_benchmark.pipeline.contracts.results import RunRecord
from perf_benchmark.pipeline.contracts.results import ResultReader
from perf_benchmark.pipeline.metrics import MetricsRuntime
from perf_benchmark.pipeline.saver import SaverRuntime, _snapshot
from perf_benchmark.runtime.cancellation import CancellationToken


class ResultProcessError(RuntimeError):
    def __init__(self, stage: str, message: str):
        self.stage = stage
        super().__init__(message)


def _mapping(value):
    return MappingProxyType(value)


def _reduce_mapping(value):
    return _mapping, (dict(value),)


def _encode(value) -> bytes:
    """Local trusted pipe only; preserve frozen facts without global reducers."""
    buffer = BytesIO()
    encoder = pickle.Pickler(buffer, protocol=5)
    encoder.dispatch_table = {MappingProxyType: _reduce_mapping}
    encoder.dump(value)
    return buffer.getvalue()


def _receive(channel):
    return pickle.loads(channel.recv_bytes())


@dataclass
class _Budget:
    outstanding: Any
    capacity: int = 8192
    final_count: int = 0

    def reserve(self, count: int) -> None:
        with self.outstanding.get_lock():
            if self.outstanding.value + count > self.capacity:
                raise BatchWriterOverloaded("result process record budget is full")
            self.outstanding.value += count

    def release(self, count: int) -> None:
        with self.outstanding.get_lock():
            if self.outstanding.value < count:
                raise RuntimeError("result record budget underflow")
            self.outstanding.value -= count

    def count(self) -> int:
        return self.outstanding.value if self.outstanding is not None else self.final_count

    def close(self):
        # Child and writers have joined. Release the shared semaphore now instead
        # of leaving it in the service/port reference cycle for cyclic GC.
        self.final_count = self.count()
        self.outstanding = None


class _QueueView:
    def __init__(self, port):
        self.port = port
        self.maxsize = 8192

    def qsize(self):
        return max(0, self.port.budget.count() - self.port.processing)


class _Port:
    batch_size = 100
    observe = False

    def __init__(self, service, stage):
        self.service, self.stage = service, stage
        self.budget = service.budgets[stage]
        self.queue = _QueueView(self)
        self.closed = False
        self.rejection = None

    @property
    def error(self):
        error = self.service.error
        return error if error is not None and error.stage in (self.stage, "process") else None

    @property
    def processing(self):
        return int(self.service.samples[0 if self.stage == "metrics" else 3])

    @property
    def processed(self):
        return int(self.service.samples[1 if self.stage == "metrics" else 4])

    @property
    def batch_seconds(self):
        return self.service.samples[2 if self.stage == "metrics" else 5]

    def submit(self, value):
        self.submit_many((value,))

    def submit_many(self, values: Collection[object]):
        if self.closed:
            raise RuntimeError(f"{self.stage} port is closed")
        if self.service.error is not None:
            raise self.service.error
        try:
            self.budget.reserve(len(values))
        except BatchWriterOverloaded as exc:
            self.rejection = exc
            self.service.fail(self.stage, str(exc))
            raise
        try:
            self.service.writer.submit_many(tuple((self.stage, value) for value in values))
        except BaseException:
            self.budget.release(len(values))
            raise

    async def flush(self):
        await self.service.writer.flush()
        await self.service.call(f"{self.stage}_flush")
        if self.error is not None:
            raise self.error

    async def call(self, function, *args, after_error=False):
        return await self.service.writer.call(function, *args, after_error=after_error)

    async def close(self):
        if self.closed:
            return
        self.closed = True
        if self.stage == "metrics":
            await self.service.call("metrics_close", after_error=True)
        else:
            await self.service.close()


class _MetricsBackend:
    def __init__(self, service):
        self.service = service

    def finalize_trial(self, fact):
        return self.service.exchange("finalize_trial", fact)

    def release_trial(self, trial_id):
        return self.service.exchange("release_trial", trial_id)

    def finalize_run(self, run_id):
        return self.service.exchange("finalize_run", run_id)


class _SaverBackend:
    def __init__(self, service, plugin, artifact):
        self.service, self.plugin, self.artifact = service, plugin, artifact

    def finalize(self, record):
        self.service.exchange("finalize_saver", record)
        return self.plugin.open_reader(self.artifact.location)


class _ProducerBackend:
    def __init__(self, service):
        self.service = service

    def open(self):
        pass

    def write_batch(self, records):
        before = perf_counter()
        try:
            self.service.exchange("batch", records)
        except BaseException as exc:
            self.service.fail("process", f"result transport failed: {type(exc).__name__}: {exc}")
            raise
        self.service.batch_times.append(perf_counter() - before)

    def close(self):
        pass


class _RemoteMetrics(MetricsRuntime):
    # Benchmark duck-typed ports implement the Host calls used here, not the
    # child-only compute backend API. Production needs an explicit Host seam.
    backend: Any
    writer: Any

    def __init__(self, service, ctx):
        self.ctx, self.active_trial = ctx, None
        self.backend, self.writer = _MetricsBackend(service), _Port(service, "metrics")
        self.close = self.writer.close


class _RemoteSaver(SaverRuntime):
    backend: Any
    writer: Any

    def __init__(self, service, plugin, artifact, run, ctx):
        self.run, self.ctx = run, ctx
        self.artifact = artifact
        self.backend = _SaverBackend(service, plugin, artifact)
        self.writer = _Port(service, "saver")
        self.flush = self.writer.flush
        self.close = self.writer.close


class ResultProcess:
    """One Run owns this process, its two logical record budgets and shutdown."""

    process: BaseProcess
    metrics: _RemoteMetrics
    saver: _RemoteSaver

    def __init__(self, cancellation):
        self.cancellation = cancellation
        self.loop = asyncio.get_running_loop()
        context = getattr(multiprocess, "get_context")("spawn")
        self.budgets = {name: _Budget(context.Value("q", 0)) for name in ("metrics", "saver")}
        self.samples = context.RawArray("d", 6)
        self.channel, self.child = context.Pipe()
        self.context = context
        self.pending: dict[int, Future] = {0: Future()}
        self.lock, self.sequence = Lock(), 0
        self.error: ResultProcessError | None = None
        self.exited, self.closing = False, False
        self.close_task = None
        self.reader: Thread | None = None
        self.stats = {}
        self.batch_times = []
        self.encode_cpu = []
        self.wire_bytes = 0
        # These are the same two 8192-record budgets, not a third capacity budget.
        self.writer = AsyncBatchWriter(_ProducerBackend(self), capacity=16384,
                                       on_error=cancellation.cancel)

    @classmethod
    async def create(cls, metrics_binding, saver_binding, run, ctx):
        service = cls(ctx.cancellation)
        service.process = service.context.Process(
            target=_worker,
            args=(service.child, metrics_binding.spec.factory, metrics_binding.settings,
                  saver_binding.spec.factory, saver_binding.settings, _snapshot(RunRecord, run),
                  ctx.base_dir, service.budgets, service.samples),
            name="benchmark-results",
        )
        try:
            ready = service.pending[0]
            await asyncio.to_thread(service.process.start)
            service.child.close()
            service.reader = Thread(target=service._read, name="result-replies", daemon=True)
            service.reader.start()
            artifact = await asyncio.wait_for(asyncio.wrap_future(ready), 15)
            await service.writer.start()
            service.metrics = _RemoteMetrics(service, MetricsContext(ctx.cancellation, ctx.seed))
            service.saver = _RemoteSaver(service, saver_binding.plugin, artifact, run, SaverContext(ctx.base_dir, ctx.cancellation))
            run.artifacts[artifact.kind] = artifact.location
            return service
        except BaseException:
            await service._stop_process()
            raise

    def fail(self, stage, message):
        with self.lock:
            if self.error is None:
                self.error = ResultProcessError(stage, message)
                self.loop.call_soon_threadsafe(self.cancellation.cancel, message)

    def _read(self):
        try:
            while True:
                token, stage, value = _receive(self.channel)
                if token == -1:
                    self.fail(stage, value)
                    continue
                with self.lock:
                    future = self.pending.pop(token)
                if stage != "ok":
                    self.fail(stage, value)
                if not future.done():
                    if stage == "ok":
                        future.set_result(value)
                    else:
                        future.set_exception(ResultProcessError(stage, value))
        except (EOFError, OSError) as exc:
            if not self.closing:
                self.fail("process", f"result process exited: {type(exc).__name__}")
        except BaseException as exc:
            self.fail("process", f"result reply failed: {type(exc).__name__}: {exc}")
        finally:
            with self.lock:
                self.exited = True
                pending, self.pending = self.pending, {}
            for future in pending.values():
                if not future.done():
                    future.set_exception(ResultProcessError("process", "result process exited"))

    def exchange(self, operation, *args):
        with self.lock:
            if self.exited:
                raise ResultProcessError("process", "result process exited")
            self.sequence += 1
            token, future = self.sequence, Future()
            self.pending[token] = future
        try:
            before = thread_time_ns()
            payload = _encode((token, operation, args))
            if operation == "batch":
                self.encode_cpu.append((thread_time_ns() - before) / 1e6)
                self.wire_bytes += len(payload)
            self.channel.send_bytes(payload)
        except BaseException:
            with self.lock:
                self.pending.pop(token, None)
            raise
        return future.result()

    async def call(self, operation, *args, after_error=False):
        return await self.writer.call(self.exchange, operation, *args, after_error=after_error)

    async def window(self, start_ns, end_ns):
        await self.call("window", start_ns, end_ns)

    async def collect_stats(self):
        stats = await self.call("stats", after_error=True)
        if not isinstance(stats, dict):
            raise ResultProcessError("process", "invalid worker statistics reply")
        self.stats = stats
        self.stats.update(encode_cpu_ms=self.encode_cpu, wire_bytes=self.wire_bytes,
                          transport_batches=len(self.batch_times),
                          max_batch_seconds=max(self.batch_times, default=0),
                          metrics_processed=int(self.samples[1]),
                          saver_processed=int(self.samples[4]),
                          outstanding={k: b.count() for k, b in self.budgets.items()})

    async def close(self):
        if self.close_task is None:
            self.close_task = asyncio.create_task(self._close())
        await asyncio.shield(self.close_task)

    async def _close(self):
        failure = None
        self.closing = True
        try:
            await self.call("shutdown", after_error=True)
        except BaseException as exc:
            failure = exc
        finally:
            try:
                await self.writer.close()
            except BaseException as exc:
                failure = failure or exc
            await self._stop_process()
        failure = failure or self.error
        if failure is not None:
            raise failure

    async def _stop_process(self):
        if self.process is not None and self.process.pid is not None:
            await asyncio.to_thread(self.process.join, 5)
            if self.process.is_alive():
                self.process.kill()
                await asyncio.to_thread(self.process.join)
                self.fail("process", "result process shutdown timed out")
        self.child.close()
        self.channel.close()
        if self.reader is not None:
            await asyncio.to_thread(self.reader.join, 5)
        for budget in self.budgets.values():
            budget.close()


class _CommittedBackend:
    def __init__(self, backend: SaverBackend, budget, samples):
        self.backend, self.budget, self.samples = backend, budget, samples
        self.artifact = backend.artifact

    def open(self):
        self.backend.open()

    def write_batch(self, records):
        self.samples[3] = len(records)
        started = perf_counter()
        try:
            self.backend.write_batch(records)
            self.samples[4] += len(records)
        finally:
            self.budget.release(len(records))
            self.samples[5] = perf_counter() - started
            self.samples[3] = 0

    def finalize(self, run: RunRecord) -> ResultReader:
        return self.backend.finalize(run)

    def close(self):
        self.backend.close()


async def _serve(channel, metrics_factory, metrics_settings, saver_factory, saver_settings,
                 record, base_dir, budgets, samples):
    cancellation = CancellationToken()
    run = Run(id=record.id, name=record.name)
    for item in fields(record):
        setattr(run, item.name, getattr(record, item.name))
    saver_ctx = SaverContext(base_dir, cancellation)
    backend = saver_factory(saver_settings).create_backend(record, saver_ctx)
    saver = SaverRuntime(_CommittedBackend(backend, budgets["saver"], samples), run, saver_ctx)
    metrics = watcher = window_task = None
    window_stats = {}

    def reply(token, stage, value):
        channel.send_bytes(_encode((token, stage, value)))

    def publish(batch):
        count = (len(batch.turns) + len(batch.sessions) + len(batch.attempts)
                 + sum(1 + len(series.points) for series in batch.series))
        budgets["saver"].reserve(count)
        try:
            saver.write_results(batch)
        except BaseException:
            budgets["saver"].release(count)
            raise

    async def watch_failure():
        await cancellation.wait()
        stage = "saver" if saver.writer.error else "metrics"
        reply(-1, stage, cancellation.reason)

    async def measure_window(start_ns, end_ns):
        await asyncio.sleep(max(0, (start_ns - perf_counter_ns()) / 1e9))
        before = process_time_ns()
        await asyncio.sleep(max(0, (end_ns - perf_counter_ns()) / 1e9))
        window_stats.update(
            pid=os.getpid(), cpu_seconds=(process_time_ns() - before) / 1e9,
            rss_high_water_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            / (1024**2 if sys.platform == "darwin" else 1024),
        )

    try:
        await saver.writer.start()
        metrics = await MetricsRuntime.create(metrics_factory(metrics_settings),
                                              MetricsContext(cancellation), publish_results=publish)
        watcher = asyncio.create_task(watch_failure())
        reply(0, "ok", saver.backend.artifact)

        def consume(facts):
            samples[0] = len(facts)
            started = perf_counter()
            try:
                result = metrics.writer.backend.write_batch(facts)
                if result is not None:
                    publish(result)
                samples[1] += len(facts)
            except BaseException as exc:
                metrics.writer._fail(exc, f"metrics result process failed: {type(exc).__name__}: {exc}")
                raise
            finally:
                budgets["metrics"].release(len(facts))
                samples[2] = perf_counter() - started
                samples[0] = 0

        while True:
            token, operation, args = await asyncio.to_thread(_receive, channel)
            stage = "process"
            try:
                value = None
                if operation == "batch":
                    # Submit lifecycle parents first; child metric results reference them.
                    records = tuple(item for kind, item in args[0] if kind == "saver")
                    facts = tuple(item for kind, item in args[0] if kind == "metrics")
                    if records:
                        stage = "saver"
                        saver.writer.submit_many(records)
                    if facts:
                        stage = "metrics"
                        # Producer already owns the 100-record/100ms batching deadline.
                        # Enqueue an already-batched call, without another 100ms wait.
                        # Shared credit is released only after consume + publication.
                        metrics.writer.queue.put_nowait(_Call(consume, (facts,), Future()))
                elif operation == "metrics_flush":
                    stage = "metrics"
                    await metrics.writer.flush()
                elif operation == "saver_flush":
                    stage = "saver"
                    await saver.flush()
                elif operation == "finalize_saver":
                    stage = "saver"
                    await saver.writer.call(saver.backend.finalize, *args)
                elif operation in ("finalize_trial", "release_trial", "finalize_run"):
                    stage = "metrics"
                    value = await metrics.writer.call(getattr(metrics.backend, operation), *args,
                                                       after_error=operation == "release_trial")
                elif operation == "metrics_close":
                    stage = "metrics"
                    await metrics.close()
                elif operation == "window":
                    window_task = asyncio.create_task(measure_window(*args))
                elif operation == "stats":
                    if window_task is not None:
                        await window_task
                    value = dict(window_stats)
                elif operation == "shutdown":
                    break
                else:
                    raise ValueError(f"unknown result operation: {operation}")
                reply(token, "ok", value)
            except Exception as exc:
                reply(token, stage, f"{type(exc).__name__}: {exc}")
        try:
            await metrics.close()
            await saver.close()
        except Exception as exc:
            reply(token, "process", f"{type(exc).__name__}: {exc}")
        else:
            reply(token, "ok", None)
    finally:
        if watcher is not None:
            watcher.cancel()
            with suppress(asyncio.CancelledError):
                await watcher
        if metrics is not None:
            with suppress(Exception):
                await metrics.close()
        with suppress(Exception):
            await saver.close()
        if window_task is not None:
            window_task.cancel()
            with suppress(asyncio.CancelledError):
                await window_task


def _worker(channel, *args):
    try:
        asyncio.run(_serve(channel, *args))
    except EOFError:
        pass
    except BaseException as exc:
        with suppress(Exception):
            channel.send_bytes(_encode((0, "process", f"startup/worker failed: {type(exc).__name__}: {exc}")))
    finally:
        channel.close()
