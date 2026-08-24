from __future__ import annotations

import asyncio
import os
import platform
import shutil
import subprocess
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from perf_benchmark.core.plugins import PluginManifest, PluginRegistry

_MEMORY_KEYS = frozenset(("MemTotal", "MemAvailable"))
_UNDERSCORE = "_"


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
        if any(not key or not isinstance(value, (int, float)) for key, value in self.values.items()):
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


class TelemetrySampler(Protocol):
    def sample(self) -> Mapping[str, float]: ...

    def provenance(self) -> Mapping[str, object]: ...


class TelemetrySink(Protocol):
    async def publish(self, sample: TelemetrySample) -> None: ...

    async def close(self) -> None: ...


class SystemTelemetrySampler:
    """Best-effort host/process sampler; all calls happen outside the load loop."""

    def __init__(self) -> None:
        self._previous_cpu: tuple[int, int] | None = None

    def sample(self) -> Mapping[str, float]:
        values: dict[str, float] = {
            "process_rss_bytes": float(_process_rss()),
            "system_load_1m": float(os.getloadavg()[0]) if hasattr(os, "getloadavg") else 0.0,
        }
        values.update(_memory_sample())
        values.update(_network_sample())
        values.update(_gpu_sample())
        cpu, self._previous_cpu = _cpu_sample(self._previous_cpu)
        if cpu is not None:
            values["cpu_utilization_percent"] = cpu
        return values

    def provenance(self) -> Mapping[str, object]:
        gpu_tool = shutil.which("nvidia-smi")
        return {
            "sampler": "system",
            "python_version": platform.python_version(),
            "platform": platform.platform(),
            "machine": platform.machine(),
            "hardware_identity": platform.node(),
            "cpu_count": os.cpu_count(),
            "gpu_tool": gpu_tool,
            "gpu_tool_version": _gpu_tool_version(gpu_tool),
        }


class PrometheusTelemetrySink:
    """Bounded in-memory Prometheus exposition sink."""

    def __init__(self, *, max_series: int = 256) -> None:
        if max_series <= 0:
            raise ValueError("max_series must be positive")
        self._max_series = max_series
        self._latest: dict[tuple[str, str, str], float] = {}
        self._published = 0
        self._dropped = 0

    async def publish(self, sample: TelemetrySample) -> None:
        for name, value in sample.values.items():
            key = (sample.run_id, sample.trial_id, name)
            if key not in self._latest and len(self._latest) >= self._max_series:
                self._dropped += 1
                continue
            self._latest[key] = float(value)
        self._published += 1

    async def close(self) -> None:
        return None

    @property
    def dropped(self) -> int:
        return self._dropped

    def render(self) -> str:
        lines = [
            "# TYPE perf_benchmark_telemetry_samples_total counter",
            f"perf_benchmark_telemetry_samples_total {self._published}",
            "# TYPE perf_benchmark_telemetry_samples_dropped_total counter",
            f"perf_benchmark_telemetry_samples_dropped_total {self._dropped}",
        ]
        for (run_id, trial_id, name), value in sorted(self._latest.items()):
            metric = _metric_name(name)
            labels = f'run_id="{_label(run_id)}",trial_id="{_label(trial_id)}"'
            lines.append(f"perf_benchmark_telemetry_{metric}{{{labels}}} {value}")
        return "\n".join(lines) + "\n"


class TelemetryCollector:
    def __init__(
        self,
        sampler: TelemetrySampler,
        sinks: tuple[TelemetrySink, ...] = (),
        *,
        interval_s: float = 1.0,
        queue_size: int = 128,
        downsample_factor: int = 1,
    ) -> None:
        if interval_s <= 0 or queue_size <= 0 or downsample_factor <= 0:
            raise ValueError("telemetry interval, queue, and downsample limits must be positive")
        self.sampler, self.sinks = sampler, sinks
        self.interval_s, self.downsample_factor = interval_s, downsample_factor
        self._queue = asyncio.Queue[TelemetrySample](queue_size)
        self._sample_task: asyncio.Task[None] | None = None
        self._sink_task: asyncio.Task[None] | None = None
        self._window: TelemetryWindow | None = None
        self._sampled = self._downsampled = self._delivered = self._dropped = self._errors = 0

    async def start(self, *, run_id: str, trial_id: str, start_ns: int | None = None) -> TelemetryWindow:
        if self._sample_task is not None:
            raise RuntimeError("telemetry collector is already running")
        self._sampled = self._downsampled = self._delivered = self._dropped = self._errors = 0
        self._window = TelemetryWindow(run_id, trial_id, time.time_ns() if start_ns is None else start_ns)
        self._sample_task = asyncio.create_task(
            self._sample_loop(), name=f"telemetry-sampler:{run_id}:{trial_id}"
        )
        self._sink_task = asyncio.create_task(
            self._sink_loop(), name=f"telemetry-sink:{run_id}:{trial_id}"
        )
        return self._window

    async def stop(self, *, end_ns: int | None = None) -> TelemetryStats:
        if self._sample_task is None or self._sink_task is None or self._window is None:
            raise RuntimeError("telemetry collector is not running")
        self._window = TelemetryWindow(
            self._window.run_id, self._window.trial_id, self._window.start_ns,
            time.time_ns() if end_ns is None else end_ns,
        )
        self._sample_task.cancel()
        try:
            await self._sample_task
        except asyncio.CancelledError:
            pass
        await self._queue.join()
        self._sink_task.cancel()
        try:
            await self._sink_task
        except asyncio.CancelledError:
            pass
        self._sample_task = self._sink_task = None
        for sink in self.sinks:
            await sink.close()
        return self.stats

    @property
    def stats(self) -> TelemetryStats:
        sink_dropped = sum(int(getattr(sink, "dropped", 0)) for sink in self.sinks)
        return TelemetryStats(
            self._sampled, self._downsampled, self._delivered, self._dropped,
            self._errors, sink_dropped,
        )

    @property
    def provenance(self) -> Mapping[str, object]:
        return {
            "collector": "telemetry",
            "interval_s": self.interval_s,
            "queue_size": self._queue.maxsize,
            "downsample_factor": self.downsample_factor,
            **self.sampler.provenance(),
        }

    async def _sample_loop(self) -> None:
        assert self._window is not None
        while True:
            started = time.monotonic()
            try:
                values = await asyncio.to_thread(self.sampler.sample)
                self._sampled += 1
                if self._sampled % self.downsample_factor:
                    self._downsampled += 1
                    await asyncio.sleep(max(0.0, self.interval_s - (time.monotonic() - started)))
                    continue
                sample = TelemetrySample(self._window.run_id, self._window.trial_id, time.time_ns(), values, self._window.start_ns)
                try:
                    self._queue.put_nowait(sample)
                except asyncio.QueueFull:
                    self._dropped += 1
            except asyncio.CancelledError:
                raise
            except Exception:
                self._errors += 1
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
            except Exception:
                self._errors += 1
        self._delivered += 1


TELEMETRY_COLLECTORS = PluginRegistry("telemetry-collector")
TELEMETRY_SINKS = PluginRegistry("telemetry-sink")
TELEMETRY_COLLECTORS.register(
    "system",
    lambda **_: SystemTelemetrySampler(),
    manifest=PluginManifest("system", "1", provides=("telemetry/collector/v1",)),
)
TELEMETRY_SINKS.register(
    "prometheus",
    lambda **_: PrometheusTelemetrySink(),
    manifest=PluginManifest("prometheus", "1", provides=("telemetry/sink/prometheus/v1",)),
)


def _process_rss() -> int:
    try:
        with open("/proc/self/statm", encoding="ascii") as stream:
            return int(stream.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (FileNotFoundError, OSError, IndexError, ValueError):
        return 0


def _memory_sample() -> dict[str, float]:
    values = {}
    try:
        with open("/proc/meminfo", encoding="ascii") as stream:
            for line in stream:
                key, raw = line.split(":", 1)
                if key in _MEMORY_KEYS:
                    values[f"memory_{key.lower()}_bytes"] = float(raw.split()[0]) * 1024
    except (FileNotFoundError, OSError, ValueError):
        pass
    return values


def _network_sample() -> dict[str, float]:
    received = sent = 0
    try:
        with open("/proc/net/dev", encoding="ascii") as stream:
            for line in stream.readlines()[2:]:
                fields = line.split()
                if len(fields) >= 10:
                    received += int(fields[1])
                    sent += int(fields[9])
    except (FileNotFoundError, OSError, ValueError):
        pass
    return {"network_received_bytes_total": float(received), "network_sent_bytes_total": float(sent)}


def _cpu_sample(previous: tuple[int, int] | None) -> tuple[float | None, tuple[int, int] | None]:
    try:
        with open("/proc/stat", encoding="ascii") as stream:
            fields = stream.readline().split()[1:]
        total = sum(map(int, fields))
        idle = int(fields[3]) + int(fields[4])
        if previous is None or total == previous[0]:
            return None, (total, idle)
        utilization = max(0.0, min(100.0, (1 - (idle - previous[1]) / (total - previous[0])) * 100))
        return utilization, (total, idle)
    except (FileNotFoundError, OSError, ValueError, IndexError):
        return None, previous


def _gpu_sample() -> dict[str, float]:
    tool = shutil.which("nvidia-smi")
    if not tool:
        return {}
    try:
        result = subprocess.run([tool, "--query-gpu=utilization.gpu,memory.used", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=0.25, check=True)
        rows = [row.split(",") for row in result.stdout.strip().splitlines() if row.strip()]
        if not rows:
            return {}
        return {"gpu_utilization_percent": float(rows[0][0]), "gpu_memory_used_bytes": float(rows[0][1]) * 1024 * 1024}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def _gpu_tool_version(tool: str | None) -> str | None:
    if not tool:
        return None
    try:
        return subprocess.run([tool, "--query-gpu=driver_version", "--format=csv,noheader"], capture_output=True, text=True, timeout=0.25, check=True).stdout.strip().splitlines()[0]
    except (OSError, IndexError, subprocess.SubprocessError):
        return None


def _metric_name(name: str) -> str:
    return "".join(char if char.isalnum() else _UNDERSCORE for char in name).strip(_UNDERSCORE)


def _label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


__all__ = ["TelemetryCollector", "TelemetrySample", "TelemetrySink", "TelemetryStats", "TelemetryWindow", "SystemTelemetrySampler", "PrometheusTelemetrySink", "TELEMETRY_COLLECTORS", "TELEMETRY_SINKS"]
