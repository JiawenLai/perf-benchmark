"""Host telemetry sampler. Production collection runs in a sidecar process."""

from __future__ import annotations

import os
import platform
import resource
import shutil
import subprocess
import time
from collections.abc import Mapping
from queue import Full


_MEMORY_KEYS = frozenset(("MemTotal", "MemAvailable"))


class SystemTelemetrySampler:
    """Best-effort host/process sampler; production calls run in the sidecar."""

    def __init__(self, pid: int | None = None) -> None:
        self.pid = os.getpid() if pid is None else int(pid)
        self._previous_cpu: tuple[int, int] | None = None
        self._previous_process_cpu: tuple[float, float] | None = None

    def sample(self) -> Mapping[str, float]:
        values: dict[str, float] = {
            "process_rss_bytes": float(_rss_bytes(self.pid)),
            "system_load_1m": float(os.getloadavg()[0]) if hasattr(os, "getloadavg") else 0.0,
        }
        values.update(_memory_sample())
        values.update(_network_sample())
        values.update(_gpu_sample())
        cpu, self._previous_cpu = _host_cpu_sample(self._previous_cpu)
        if cpu is not None:
            values["cpu_utilization_percent"] = cpu
        if platform.system() == "Darwin":
            process_cpu = _ps_cpu_percent(self.pid)
        else:
            process_cpu, self._previous_process_cpu = _process_cpu_sample(
                self.pid, self._previous_process_cpu
            )
        if process_cpu is not None:
            values["process_cpu_percent"] = process_cpu
        return values

    def provenance(self) -> Mapping[str, object]:
        gpu_tool = shutil.which("nvidia-smi")
        return {
            "sampler": "system",
            "target_pid": self.pid,
            "python_version": platform.python_version(),
            "platform": platform.platform(),
            "machine": platform.machine(),
            "hardware_identity": platform.node(),
            "cpu_count": os.cpu_count(),
            "gpu_tool": gpu_tool,
            "gpu_tool_version": _gpu_tool_version(gpu_tool),
        }


def run_host_telemetry_worker(pid: int, interval_s: float, out, stop) -> None:
    sampler = SystemTelemetrySampler(pid)
    while not stop.is_set():
        started = time.monotonic()
        try:
            out.put_nowait((time.time_ns(), dict(sampler.sample())))
        except Full:
            pass
        except Exception:
            pass
        delay = interval_s - (time.monotonic() - started)
        if delay > 0 and stop.wait(delay):
            return


def _rss_bytes(pid: int) -> int:
    try:
        with open(f"/proc/{pid}/statm", encoding="ascii") as stream:
            return int(stream.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (FileNotFoundError, OSError, IndexError, ValueError):
        pass
    if pid == os.getpid():
        value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return int(value if platform.system() == "Darwin" else value * 1024)
    return _ps_rss_bytes(pid)


def _ps_rss_bytes(pid: int) -> int:
    try:
        result = subprocess.run(
            ["ps", "-o", "rss=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=0.25,
            check=True,
        )
        return int(float(result.stdout.split()[0])) * 1024
    except (OSError, IndexError, ValueError, subprocess.SubprocessError):
        return 0


def _ps_cpu_percent(pid: int) -> float | None:
    try:
        result = subprocess.run(
            ["ps", "-o", "%cpu=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=0.25,
            check=True,
        )
        return float(result.stdout.split()[0])
    except (OSError, IndexError, ValueError, subprocess.SubprocessError):
        return None


def _process_cpu_sample(
    pid: int, previous: tuple[float, float] | None
) -> tuple[float | None, tuple[float, float] | None]:
    cpu_s = _cpu_seconds(pid)
    now = time.monotonic()
    if cpu_s is None:
        return None, previous
    if previous is None or now <= previous[1]:
        return None, (cpu_s, now)
    return max(0.0, (cpu_s - previous[0]) / (now - previous[1]) * 100.0), (cpu_s, now)


def _cpu_seconds(pid: int) -> float | None:
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii") as stream:
            text = stream.read()
        fields = text[text.rfind(")") + 2 :].split()
        ticks = int(fields[11]) + int(fields[12])
        return ticks / float(os.sysconf("SC_CLK_TCK"))
    except (FileNotFoundError, OSError, IndexError, ValueError):
        pass
    if pid == os.getpid():
        usage = resource.getrusage(resource.RUSAGE_SELF)
        return float(usage.ru_utime + usage.ru_stime)
    try:
        result = subprocess.run(
            ["ps", "-o", "time=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=0.25,
            check=True,
        )
        return _ps_time_seconds(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _ps_time_seconds(raw: str) -> float:
    token = raw.split()[0]
    days, _, rest = token.partition("-")
    if not rest:
        days, rest = "0", token
    parts = rest.split(":")
    seconds = float(parts[-1])
    minutes = int(parts[-2]) if len(parts) > 1 else 0
    hours = int(parts[-3]) if len(parts) > 2 else 0
    return int(days) * 86400 + hours * 3600 + minutes * 60 + seconds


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
    return {
        "network_received_bytes_total": float(received),
        "network_sent_bytes_total": float(sent),
    }


def _host_cpu_sample(
    previous: tuple[int, int] | None,
) -> tuple[float | None, tuple[int, int] | None]:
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
        result = subprocess.run(
            [tool, "--query-gpu=utilization.gpu,memory.used", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=0.25,
            check=True,
        )
        rows = [row.split(",") for row in result.stdout.strip().splitlines() if row.strip()]
        if not rows:
            return {}
        return {
            "gpu_utilization_percent": float(rows[0][0]),
            "gpu_memory_used_bytes": float(rows[0][1]) * 1024 * 1024,
        }
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def _gpu_tool_version(tool: str | None) -> str | None:
    if not tool:
        return None
    try:
        return (
            subprocess.run(
                [tool, "--query-gpu=driver_version", "--format=csv,noheader"],
                capture_output=True,
                text=True,
                timeout=0.25,
                check=True,
            )
            .stdout.strip()
            .splitlines()[0]
        )
    except (OSError, IndexError, subprocess.SubprocessError):
        return None
