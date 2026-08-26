from __future__ import annotations

import asyncio
import os
import resource
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path


_CGROUP_UNLIMITED = "max"
_FD_UNAVAILABLE_REASONS = ("fd_count_unavailable", "fd_limit_unavailable")
_HEALTH_THRESHOLDS = {
    "max_event_loop_lag_ms": "max_event_loop_lag_ms",
    "max_dispatch_lag_ms": "max_dispatch_lag_ms",
    "process_cpu_utilization": "max_cpu_utilization",
    "rss_utilization": "max_rss_utilization",
    "result_queue_utilization": "max_result_queue_utilization",
    "fd_utilization": "max_fd_utilization",
    "connector_utilization": "max_connector_utilization",
    "connection_acquisition_wait_ms": "max_connection_acquisition_wait_ms",
    "feed_starvation_ms": "max_feed_starvation_ms",
}


def evaluate(
    config, *, unavailable_reasons: dict[str, str] | None = None,
    **observed: float | None,
) -> dict[str, object]:
    thresholds = {name: getattr(config, field) for name, field in _HEALTH_THRESHOLDS.items()}
    checks = {
        name: {
            "observed": observed.get(name),
            "threshold": threshold,
            "passed": threshold is None
            or (observed.get(name) is not None and observed[name] <= threshold),
            "unavailable_reason": (unavailable_reasons or {}).get(name)
            if observed.get(name) is None else None,
        }
        for name, threshold in thresholds.items()
    }
    return {
        "policy": "client_health_v1",
        "healthy": all(item["passed"] for item in checks.values()),
        "observed": dict(observed),
        "checks": checks,
    }


@dataclass(frozen=True, slots=True)
class ProcessResourceSnapshot:
    fd_count: int | None
    fd_limit: int | None

    @property
    def fd_utilization(self) -> float | None:
        if self.fd_count is None or self.fd_limit in {None, 0}:
            return None
        return self.fd_count / self.fd_limit


class MeasuredResourceObserver:
    def __init__(self, capture=None, interval_s: float = 0.1) -> None:
        if interval_s <= 0:
            raise ValueError("resource observer interval must be positive")
        self.capture, self.interval_s = capture or capture_process_resources, interval_s
        self.baseline = self.final = self.peak = self.current = self.task = self.failure = None

    async def start(self) -> None:
        if self.task is not None:
            raise RuntimeError("resource observer already started")
        self.baseline = self.peak = self.current = await asyncio.to_thread(self.capture)
        self.task = asyncio.create_task(self._sample())

    async def _sample(self) -> None:
        try:
            while True:
                await asyncio.sleep(self.interval_s)
                self._observe(await asyncio.to_thread(self.capture))
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self.failure = type(error).__name__

    def _observe(self, sample: ProcessResourceSnapshot) -> None:
        self.current = sample
        if self.peak is None or (sample.fd_count or -1) > (self.peak.fd_count or -1):
            self.peak = sample

    async def stop(self) -> dict[str, object]:
        if self.task is None:
            raise RuntimeError("resource observer is not started")
        self.task.cancel()
        with suppress(asyncio.CancelledError):
            await self.task
        try:
            self.final = await asyncio.to_thread(self.capture)
        except Exception as error:
            self.failure = self.failure or type(error).__name__
            self.final = self.peak or self.baseline
        self._observe(self.final)
        peak = self.peak or self.final
        reason = self.failure or next(
            (reason for missing, reason in zip(
                (peak.fd_count is None, peak.fd_utilization is None), _FD_UNAVAILABLE_REASONS
            ) if missing),
            None,
        )
        return {
            "fd_baseline_count": self.baseline.fd_count,
            "fd_final_count": self.final.fd_count,
            "fd_peak_count": peak.fd_count,
            "fd_limit": peak.fd_limit,
            "fd_peak_utilization": peak.fd_utilization,
            "fd_unavailable_reason": reason,
        }


def capture_process_resources() -> ProcessResourceSnapshot:
    def first_fd_count() -> int | None:
        for directory in (Path("/proc/self/fd"), Path("/dev/fd")):
            try:
                return sum(1 for _ in directory.iterdir())
            except OSError:
                pass
        return None

    try:
        soft = resource.getrlimit(resource.RLIMIT_NOFILE)[0]
        fd_limit = None if soft in {resource.RLIM_INFINITY, -1} else int(soft)
    except (OSError, ValueError):
        fd_limit = None
    return ProcessResourceSnapshot(first_fd_count(), fd_limit)


def cgroup_resource_limits() -> tuple[float, int | None]:
    cpu_capacity = float(max(1, os.cpu_count() or 1))
    memory_limit: int | None = None
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        if quota != _CGROUP_UNLIMITED:
            cpu_capacity = max(float(quota) / float(period), 0.001)
    except (OSError, ValueError):
        try:
            quota = float(Path("/sys/fs/cgroup/cpu/cpu.cfs_quota_us").read_text())
            period = float(Path("/sys/fs/cgroup/cpu/cpu.cfs_period_us").read_text())
            if quota > 0 and period > 0:
                cpu_capacity = max(quota / period, 0.001)
        except (OSError, ValueError):
            pass
    for path in (
        Path("/sys/fs/cgroup/memory.max"),
        Path("/sys/fs/cgroup/memory/memory.limit_in_bytes"),
    ):
        try:
            raw = path.read_text().strip()
            if raw != _CGROUP_UNLIMITED:
                value = int(raw)
                if 0 < value < 2**60:
                    memory_limit = value
                    break
        except (OSError, ValueError):
            continue
    return cpu_capacity, memory_limit
