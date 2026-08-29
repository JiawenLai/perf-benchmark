from __future__ import annotations

import asyncio
import logging
import multiprocessing
import os
import time
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from queue import Empty
from typing import Protocol

from perf_benchmark.application.observability import client_health
from perf_benchmark.application.observability.host_telemetry import (
    SystemTelemetrySampler,
    run_host_telemetry_worker,
)
from perf_benchmark.core.events import (
    ClientLagSampled,
    EventEnvelope,
    QueueSampled,
    RequestCancelled,
    RequestCompleted,
    RequestFailed,
    RequestScheduled,
    RequestStarted,
    RunPhase,
)
from perf_benchmark.engine.support.events import BestEffortSubscriber

_LOG = logging.getLogger(__name__)

_LIVE_FIELDS = (
    "process_rss_bytes",
    "process_cpu_percent",
    "fd_utilization",
    "event_loop_lag_ms",
    "dispatch_lag_ms",
    "in_flight",
    "max_in_flight",
    "feed_starvation_ms",
    "connector_utilization",
    "connection_acquisition_wait_ms",
    "client_healthy",
    "failing_checks",
)


@dataclass(frozen=True, slots=True)
class TelemetryWindow:
    run_id: str
    trial_id: str
    start_ns: int
    end_ns: int | None = None

    def __post_init__(self) -> None:
        if not self.run_id or not self.trial_id or self.start_ns < 0:
            raise ValueError("telemetry window identity and start must be valid")
        if self.end_ns is not None and self.end_ns < self.start_ns:
            raise ValueError("telemetry window end must not precede start")


@dataclass(frozen=True, slots=True)
class TelemetrySample:
    run_id: str
    trial_id: str
    timestamp_ns: int
    values: Mapping[str, float]
    window_start_ns: int
    window_end_ns: int | None = None

    def __post_init__(self) -> None:
        if not self.run_id or not self.trial_id or self.timestamp_ns < self.window_start_ns:
            raise ValueError("telemetry sample association is invalid")
        if self.window_end_ns is not None and self.timestamp_ns > self.window_end_ns:
            raise ValueError("telemetry sample falls outside its window")
        if any(
            not key or not isinstance(value, (int, float)) for key, value in self.values.items()
        ):
            raise ValueError("telemetry values must be named numbers")
        object.__setattr__(self, "values", dict(self.values))


@dataclass(frozen=True, slots=True)
class TelemetryStats:
    sampled: int
    downsampled: int
    delivered: int
    dropped: int
    errors: int
    sink_dropped: int


@dataclass(frozen=True, slots=True)
class OnlineObservation:
    run_id: str
    trial_id: str
    phase: str
    process_rss_bytes: float | None = None
    process_cpu_percent: float | None = None
    fd_utilization: float | None = None
    event_loop_lag_ms: float | None = None
    dispatch_lag_ms: float | None = None
    in_flight: int | None = None
    max_in_flight: int | None = None
    feed_starvation_ms: float | None = None
    connector_utilization: float | None = None
    connection_acquisition_wait_ms: float | None = None
    client_healthy: bool | None = None
    failing_checks: tuple[str, ...] = ()
    unavailable: Mapping[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        payload = asdict(self)
        payload["unavailable"] = dict(self.unavailable)
        payload["failing_checks"] = list(self.failing_checks)
        return payload


class TelemetrySampler(Protocol):
    def sample(self) -> Mapping[str, float]: ...

    def provenance(self) -> Mapping[str, object]: ...


class TelemetrySink(Protocol):
    async def publish(self, sample: TelemetrySample) -> None: ...

    async def close(self) -> None: ...


class TelemetryCollector:
    def __init__(
        self,
        sampler: TelemetrySampler,
        sinks: tuple[TelemetrySink, ...] = (),
        *,
        interval_s: float = 1.0,
        queue_size: int = 128,
        downsample_factor: int = 1,
        isolate: bool | None = None,
    ) -> None:
        if interval_s <= 0 or queue_size <= 0 or downsample_factor <= 0:
            raise ValueError("telemetry interval, queue, and downsample limits must be positive")
        self.sampler, self.sinks = sampler, sinks
        self.interval_s, self.downsample_factor = interval_s, downsample_factor
        self.isolate = (
            isinstance(sampler, SystemTelemetrySampler) if isolate is None else bool(isolate)
        )
        self._queue = asyncio.Queue[TelemetrySample](queue_size)
        self._sample_task: asyncio.Task[None] | None = None
        self._sink_task: asyncio.Task[None] | None = None
        self._window: TelemetryWindow | None = None
        self._latest_sample: TelemetrySample | None = None
        self._sample_ready: asyncio.Event | None = None
        self._process = self._mp_queue = self._stop_event = None
        self._sampled = self._downsampled = self._delivered = self._dropped = self._errors = 0

    async def start(
        self, *, run_id: str, trial_id: str, start_ns: int | None = None
    ) -> TelemetryWindow:
        if self._sample_task is not None:
            raise RuntimeError("telemetry collector is already running")
        self._sampled = self._downsampled = self._delivered = self._dropped = self._errors = 0
        self._latest_sample = None
        self._sample_ready = asyncio.Event()
        self._window = TelemetryWindow(
            run_id, trial_id, time.time_ns() if start_ns is None else start_ns
        )
        if self.isolate:
            self._start_process()
        loop = self._drain_loop if self.isolate else self._sample_loop
        self._sample_task = asyncio.create_task(
            loop(), name=f"telemetry-sampler:{run_id}:{trial_id}"
        )
        self._sink_task = asyncio.create_task(
            self._sink_loop(), name=f"telemetry-sink:{run_id}:{trial_id}"
        )
        if self.isolate:
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(
                    self._sample_ready.wait(), timeout=max(1.0, self.interval_s * 3)
                )
        _LOG.info(
            "telemetry_started run_id=%s trial_id=%s interval_s=%s sinks=%d isolation=%s",
            run_id,
            trial_id,
            self.interval_s,
            len(self.sinks),
            "process" if self.isolate else "inline",
        )
        return self._window

    async def stop(self, *, end_ns: int | None = None) -> TelemetryStats:
        if self._sample_task is None or self._sink_task is None or self._window is None:
            raise RuntimeError("telemetry collector is not running")
        self._window = TelemetryWindow(
            self._window.run_id,
            self._window.trial_id,
            self._window.start_ns,
            time.time_ns() if end_ns is None else end_ns,
        )
        self._sample_task.cancel()
        try:
            await self._sample_task
        except asyncio.CancelledError:
            pass
        self._stop_process()
        await self._queue.join()
        self._sink_task.cancel()
        try:
            await self._sink_task
        except asyncio.CancelledError:
            pass
        self._sample_task = self._sink_task = None
        for sink in self.sinks:
            await sink.close()
        stats = self.stats
        _LOG.info(
            "telemetry_stopped run_id=%s trial_id=%s sampled=%d delivered=%d dropped=%d errors=%d",
            self._window.run_id,
            self._window.trial_id,
            stats.sampled,
            stats.delivered,
            stats.dropped + stats.sink_dropped,
            stats.errors,
        )
        return stats

    @property
    def latest_sample(self) -> TelemetrySample | None:
        return self._latest_sample

    @property
    def stats(self) -> TelemetryStats:
        sink_dropped = sum(int(getattr(sink, "dropped", 0)) for sink in self.sinks)
        return TelemetryStats(
            self._sampled,
            self._downsampled,
            self._delivered,
            self._dropped,
            self._errors,
            sink_dropped,
        )

    @property
    def provenance(self) -> Mapping[str, object]:
        return {
            "collector": "telemetry",
            "interval_s": self.interval_s,
            "queue_size": self._queue.maxsize,
            "downsample_factor": self.downsample_factor,
            "isolation": "process" if self.isolate else "inline",
            "sidecar_pid": None if self._process is None else self._process.pid,
            **self.sampler.provenance(),
        }

    def _start_process(self) -> None:
        ctx = multiprocessing.get_context("spawn")
        self._mp_queue = ctx.Queue(self._queue.maxsize)
        self._stop_event = ctx.Event()
        self._process = ctx.Process(
            target=run_host_telemetry_worker,
            args=(os.getpid(), self.interval_s, self._mp_queue, self._stop_event),
            name=f"host-telemetry:{self._window.run_id}",
            daemon=True,
        )
        try:
            self._process.start()
        except BaseException:
            self._stop_process()
            raise
        if self._process.pid is None:
            self._stop_process()
            raise RuntimeError("host telemetry process failed to start")

    def _stop_process(self) -> None:
        event, process, mp_queue = self._stop_event, self._process, self._mp_queue
        self._stop_event = self._process = self._mp_queue = None
        if event is not None:
            event.set()
        if process is not None and process.is_alive():
            process.join(2)
            if process.is_alive():
                process.terminate()
                process.join(1)
        if mp_queue is not None:
            mp_queue.close()
            with suppress(Exception):
                mp_queue.join_thread()

    def _accept(self, values: Mapping[str, float], timestamp_ns: int | None = None) -> None:
        assert self._window is not None
        self._sampled += 1
        if self._sampled % self.downsample_factor:
            self._downsampled += 1
            return
        sample = TelemetrySample(
            self._window.run_id,
            self._window.trial_id,
            time.time_ns() if timestamp_ns is None else timestamp_ns,
            values,
            self._window.start_ns,
        )
        self._latest_sample = sample
        if self._sample_ready is not None:
            self._sample_ready.set()
        try:
            self._queue.put_nowait(sample)
        except asyncio.QueueFull:
            self._dropped += 1

    async def _drain_loop(self) -> None:
        while True:
            try:
                while True:
                    timestamp_ns, values = self._mp_queue.get_nowait()
                    self._accept(values, timestamp_ns)
            except Empty:
                pass
            except asyncio.CancelledError:
                raise
            except Exception as error:
                self._errors += 1
                if self._errors == 1:
                    _LOG.warning("telemetry_drain_failed error=%s", type(error).__name__)
            await asyncio.sleep(min(self.interval_s, 0.05))

    async def _sample_loop(self) -> None:
        assert self._window is not None
        while True:
            started = time.monotonic()
            try:
                self._accept(await asyncio.to_thread(self.sampler.sample))
            except asyncio.CancelledError:
                raise
            except Exception as error:
                self._errors += 1
                if self._errors == 1:
                    _LOG.warning("telemetry_sample_failed error=%s", type(error).__name__)
            await asyncio.sleep(max(0.0, self.interval_s - (time.monotonic() - started)))

    async def _sink_loop(self) -> None:
        while True:
            sample = await self._queue.get()
            try:
                await self._deliver(sample)
            finally:
                self._queue.task_done()

    async def _deliver(self, sample: TelemetrySample) -> None:
        for sink in self.sinks:
            try:
                await sink.publish(sample)
            except Exception as error:
                self._errors += 1
                if self._errors == 1:
                    _LOG.warning(
                        "telemetry_sink_failed sink=%s error=%s",
                        type(sink).__name__,
                        type(error).__name__,
                    )
        self._delivered += 1


class OnlineObservationTracker:
    """Best-effort live tool observation; never blocks Load Execution."""

    def __init__(
        self,
        *,
        run_id: str,
        trial_id: str,
        health_config,
        max_in_flight: int | None,
        collector: TelemetryCollector | None,
        ingestion,
        interval_s: float = 0.2,
        initial_phase: str = "measured",
        exposition=None,
    ) -> None:
        self.run_id, self.trial_id = run_id, trial_id
        self.health_config, self.max_in_flight = health_config, max_in_flight
        self.collector, self.ingestion = collector, ingestion
        self.interval_s = interval_s
        self._exposition = exposition
        self._phase = initial_phase
        self._in_flight: int | None = 0
        self._queue_sampled = False
        self._scheduled_offsets: dict[str, int] = {}
        self._dispatch_lag_ms: float | None = None
        self._feed = self._resources = self._client = None
        self._task: asyncio.Task[None] | None = None
        self._cpu_capacity: float | None = None
        self._memory_limit_bytes: int | None = None

    def subscriber(self) -> BestEffortSubscriber:
        return BestEffortSubscriber("online-observation", "1", self.offer)

    def offer(self, envelope: EventEnvelope) -> None:
        if envelope.phase is RunPhase.WARMUP:
            self._phase = "warmup"
        elif envelope.phase is RunPhase.STEADY:
            self._phase = "measured"
        payload = envelope.payload
        if isinstance(payload, RequestScheduled):
            self._scheduled_offsets[payload.request_id] = envelope.monotonic_offset_ns
        elif isinstance(payload, QueueSampled):
            self._queue_sampled = True
            self._in_flight = payload.in_flight_count
        elif isinstance(payload, RequestStarted) and not self._queue_sampled:
            self._in_flight = (self._in_flight or 0) + 1
            scheduled = self._scheduled_offsets.pop(payload.request_id, None)
            if scheduled is not None:
                self._dispatch_lag_ms = max(
                    0.0, (envelope.monotonic_offset_ns - scheduled) / 1e6
                )
        elif isinstance(payload, ClientLagSampled):
            self._dispatch_lag_ms = payload.dispatch_lag_ns / 1e6
        elif isinstance(payload, (RequestCompleted, RequestFailed, RequestCancelled)):
            if not self._queue_sampled:
                self._in_flight = max(0, (self._in_flight or 0) - 1)
            self._scheduled_offsets.pop(payload.request_id, None)
            if self._exposition is not None and payload.logical_terminal:
                self._exposition.note_finished(outcome=payload.result.outcome.value)

    def bind(
        self,
        *,
        feed=None,
        resource_observer: client_health.MeasuredResourceObserver | None = None,
        client=None,
    ) -> None:
        if feed is not None:
            self._feed = feed
        if resource_observer is not None:
            self._resources = resource_observer
        if client is not None:
            self._client = client

    async def start(self) -> None:
        if self._task is not None:
            return
        self._cpu_capacity, self._memory_limit_bytes = await asyncio.to_thread(
            client_health.cgroup_resource_limits
        )
        self._task = asyncio.create_task(
            self._publish_loop(), name=f"online-observation:{self.run_id}:{self.trial_id}"
        )

    async def stop(self) -> None:
        task = self._task
        self._task = None
        if task is None:
            return
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

    async def _publish_loop(self) -> None:
        while True:
            try:
                observation = await self.snapshot()
                await asyncio.to_thread(
                    self.ingestion.patch_running_trial_diagnostics,
                    self.trial_id,
                    {"online_observation": observation.as_dict()},
                )
                if self._exposition is not None:
                    self._exposition.update(observation)
                    if self.collector is not None:
                        self._exposition.note_telemetry_dropped(self.collector.stats.dropped)
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
            await asyncio.sleep(self.interval_s)

    async def snapshot(self) -> OnlineObservation:
        unavailable: dict[str, str] = {}
        values = (
            {}
            if self.collector is None or self.collector.latest_sample is None
            else self.collector.latest_sample.values
        )
        rss, cpu = values.get("process_rss_bytes"), values.get("process_cpu_percent")
        if rss is None or rss <= 0:
            rss = None
            unavailable["process_rss_bytes"] = "host_telemetry_unavailable"
        if cpu is None:
            unavailable["process_cpu_percent"] = "host_telemetry_unavailable"
        fd_util = None
        current = None if self._resources is None else self._resources.current
        if current is None:
            unavailable["fd_utilization"] = "fd_observer_unavailable"
        else:
            fd_util = current.fd_utilization
            if fd_util is None:
                unavailable["fd_utilization"] = self._resources.failure or "fd_limit_unavailable"
        started = time.perf_counter_ns()
        await asyncio.sleep(0)
        event_loop_lag_ms = (time.perf_counter_ns() - started) / 1e6
        dispatch, in_flight = self._dispatch_lag_ms, self._in_flight
        if dispatch is None:
            unavailable["dispatch_lag_ms"] = "not_sampled"
        if in_flight is None:
            unavailable["in_flight"] = "not_sampled"
        if self.max_in_flight is None:
            unavailable["max_in_flight"] = "unbounded"
        feed_ms = None
        if self._feed is None:
            unavailable["feed_starvation_ms"] = "feed_unbound"
        else:
            feed_ms = self._feed.diagnostics.feed_starvation_s * 1000
        connector_util = wait_ms = None
        if self._client is None:
            unavailable["connector_utilization"] = unavailable[
                "connection_acquisition_wait_ms"
            ] = "client_unbound"
        else:
            probe = getattr(self._client, "connector_diagnostics", None)
            payload = {"status": "unavailable"} if probe is None else probe()
            if payload.get("status") == "unavailable":
                unavailable["connector_utilization"] = unavailable[
                    "connection_acquisition_wait_ms"
                ] = "connector_unavailable"
            else:
                connector_util = payload.get("connector_utilization")
                wait_ms = payload.get("connection_acquisition_wait_ms")
                if connector_util is None:
                    unavailable["connector_utilization"] = "connector_unavailable"
                if wait_ms is None:
                    unavailable["connection_acquisition_wait_ms"] = "connector_unavailable"
        if self._phase != "measured":
            for name in _LIVE_FIELDS:
                if name not in {"client_healthy", "failing_checks", "max_in_flight"}:
                    unavailable.setdefault(name, "warmup_phase")
            return OnlineObservation(
                self.run_id,
                self.trial_id,
                self._phase,
                max_in_flight=self.max_in_flight,
                unavailable=unavailable,
            )
        health = client_health.evaluate(
            self.health_config,
            unavailable_reasons=(
                {"process_cpu_utilization": unavailable["process_cpu_percent"]}
                if "process_cpu_percent" in unavailable
                else {}
            )
            | (
                {"rss_utilization": "memory_limit_unavailable"}
                if rss is not None and self._memory_limit_bytes in {None, 0}
                else {}
            ),
            process_cpu_utilization=(
                None if cpu is None else float(cpu) / 100.0 / max(self._cpu_capacity or 1.0, 1e-9)
            ),
            rss_utilization=(
                None
                if rss is None or self._memory_limit_bytes in {None, 0}
                else float(rss) / self._memory_limit_bytes
            ),
        )
        return OnlineObservation(
            self.run_id,
            self.trial_id,
            self._phase,
            None if rss is None else float(rss),
            None if cpu is None else float(cpu),
            fd_util,
            event_loop_lag_ms,
            dispatch,
            in_flight,
            self.max_in_flight,
            feed_ms,
            None if connector_util is None else float(connector_util),
            None if wait_ms is None else float(wait_ms),
            bool(health["healthy"]),
            tuple(name for name, check in health["checks"].items() if not check["passed"]),
            unavailable,
        )


__all__ = [
    "OnlineObservation",
    "OnlineObservationTracker",
    "TelemetryCollector",
    "TelemetrySample",
    "TelemetrySink",
    "TelemetryStats",
    "TelemetryWindow",
    "SystemTelemetrySampler",
]
