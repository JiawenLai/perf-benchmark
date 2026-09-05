from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from perf_benchmark.app.observe import ProcessSampler


def test_process_totals_include_new_workers_but_exclude_observer(monkeypatch):
    psutil = pytest.importorskip("psutil")
    import perf_benchmark.app.observe as module

    class Process:
        def __init__(self, pid, cpu, rss):
            self.pid, self.cpu, self.rss = pid, cpu, rss
            self.alive = True

        def is_running(self):
            return self.alive

        def children(self, recursive=False):
            return [observer, *workers]

        def oneshot(self):
            return nullcontext()

        def create_time(self):
            return float(self.pid)

        def cpu_times(self):
            return SimpleNamespace(user=self.cpu, system=0)

        def memory_info(self):
            return SimpleNamespace(rss=self.rss)

    parent, observer, worker = Process(10, 1, 100), Process(20, 2, 50), Process(30, 3, 200)
    workers = []
    monkeypatch.setattr(psutil, "Process", lambda pid=None: parent if pid else observer)
    times = iter([0, 1, 2, 3])
    monkeypatch.setattr(module, "monotonic", lambda: next(times))
    sampler = ProcessSampler(parent.pid)
    sampler.sample()
    workers.append(worker)
    values, alive = sampler.sample()
    assert alive and values["benchmark_total", "rss_bytes"] == 300
    assert ("workers", "cpu_percent") not in values  # A new process has no interval yet.
    parent.cpu += .1
    worker.cpu += .5
    observer.cpu += 1
    values, alive = sampler.sample()
    assert values["benchmark_total", "cpu_percent"] == pytest.approx(60)
    assert values["observer", "cpu_percent"] == 100
    parent.alive = False
    values, alive = sampler.sample()
    assert not alive and all(name == "observer" for name, _ in values)
