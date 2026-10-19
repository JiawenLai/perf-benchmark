from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from perf_benchmark.app.observe import ProcessSampler


@pytest.fixture
def processes(monkeypatch):
    psutil = pytest.importorskip("psutil")
    import perf_benchmark.app.observe as module

    class Process:
        def __init__(self, pid, cpu, rss):
            self.pid, self.cpu, self.rss = pid, cpu, rss
            self.alive = True
            self.created = float(pid)
            self.errors = {}

        def check(self, operation):
            if error := self.errors.get(operation):
                raise error

        def is_running(self):
            self.check("alive")
            return self.alive

        def children(self, recursive=False):
            assert recursive
            self.check("children")
            return [observer, display, *workers]

        def oneshot(self):
            return nullcontext()

        def create_time(self):
            self.check("identity")
            return self.created

        def cpu_times(self):
            self.check("cpu")
            return SimpleNamespace(user=self.cpu, system=0)

        def memory_info(self):
            self.check("rss")
            return SimpleNamespace(rss=self.rss)

    parent, observer, worker = Process(10, 1, 100), Process(20, 2, 50), Process(30, 3, 200)
    display = Process(40, 9, 9999)
    workers = []
    monkeypatch.setattr(psutil, "Process", lambda pid=None: parent if pid else observer)
    clock = [1000.0]
    monkeypatch.setattr(module, "monotonic", lambda: clock[0])
    monkeypatch.setattr(module, "time", lambda: clock[0])
    sampler = ProcessSampler(parent.pid, display.pid)

    def sample():
        clock[0] += 1
        return sampler.sample()

    return SimpleNamespace(parent=parent, observer=observer, worker=worker, workers=workers,
                           sampler=sampler, sample=sample, psutil=psutil)


def test_process_totals_include_new_workers_but_exclude_observer(processes):
    p = processes
    initial, _ = p.sample()
    assert initial["groups"]["workers"]["metrics"]["cpu_percent"]["value"] == 0
    assert initial["groups"]["benchmark"]["metrics"]["cpu_percent"]["reasons"] == ["initial_sample"]
    p.workers.append(p.worker)
    batch, alive = p.sample()
    assert alive and batch["groups"]["benchmark_total"]["metrics"]["rss_bytes"]["value"] == 300
    assert batch["groups"]["workers"]["metrics"]["cpu_percent"]["value"] is None
    assert batch["groups"]["workers"]["metrics"]["cpu_percent"]["observed_processes"] == 0
    assert batch["groups"]["benchmark_total"]["expected_processes"] == 2
    p.parent.cpu += .1
    p.worker.cpu += .5
    p.observer.cpu += 1
    batch, _ = p.sample()
    assert batch["groups"]["benchmark_total"]["metrics"]["cpu_percent"]["value"] == pytest.approx(60)
    assert batch["groups"]["observer"]["metrics"]["cpu_percent"]["value"] == 100
    p.parent.alive = False
    batch, alive = p.sample()
    assert not alive
    assert batch["groups"]["benchmark_total"]["membership"] == "not_applicable"
    assert batch["groups"]["benchmark_total"]["metrics"]["rss_bytes"]["reasons"] == ["parent_exited"]


def test_pid_reuse_requires_new_cpu_baseline(processes):
    p = processes
    p.workers.append(p.worker)
    p.sample()
    p.worker.created += 1
    p.worker.cpu = .01
    batch, _ = p.sample()
    worker = batch["groups"]["workers"]["metrics"]
    assert worker["cpu_percent"]["reasons"] == ["initial_sample"]
    assert worker["cpu_percent"]["value"] is None
    assert worker["rss_bytes"]["value"] == 200


def test_enumeration_failure_keeps_unknown_membership(processes):
    p = processes
    p.sample()
    p.parent.errors["children"] = p.psutil.AccessDenied(p.parent.pid)
    batch, alive = p.sample()
    assert alive
    for name in ("workers", "benchmark_total"):
        group = batch["groups"][name]
        assert group["membership"] == "unavailable"
        assert group["expected_processes"] is None
        assert group["metrics"]["rss_bytes"]["value"] is None
        assert set(group["metrics"]["rss_bytes"]["reasons"]) == {"access_denied", "enumeration_failed"}
    assert batch["groups"]["benchmark"]["metrics"]["rss_bytes"]["value"] == 100


def test_cpu_and_memory_have_independent_coverage_and_recover(processes):
    p = processes
    p.workers.append(p.worker)
    p.sample()
    p.worker.errors["rss"] = p.psutil.AccessDenied(p.worker.pid)
    p.worker.cpu += .5
    batch, _ = p.sample()
    metrics = batch["groups"]["workers"]["metrics"]
    assert metrics["cpu_percent"]["value"] == 50
    assert metrics["cpu_percent"]["observed_processes"] == 1
    assert metrics["rss_bytes"]["value"] is None
    assert metrics["rss_bytes"]["observed_processes"] == 0
    assert metrics["rss_bytes"]["reasons"] == ["access_denied"]
    assert batch["groups"]["benchmark_total"]["metrics"]["rss_bytes"]["value"] is None
    del p.worker.errors["rss"]
    p.worker.cpu += .25
    batch, _ = p.sample()
    assert batch["groups"]["workers"]["metrics"]["cpu_percent"]["value"] == 25
    assert batch["groups"]["benchmark_total"]["metrics"]["rss_bytes"]["value"] == 300


@pytest.mark.parametrize("operation", ["identity", "cpu", "rss"])
def test_exit_during_read_preserves_expected_members(processes, operation):
    p = processes
    p.workers.append(p.worker)
    p.sample()
    p.worker.errors[operation] = p.psutil.NoSuchProcess(p.worker.pid)
    batch, alive = p.sample()
    assert alive
    group = batch["groups"]["workers"]
    assert group["expected_processes"] == 1
    affected = ("cpu_percent", "rss_bytes") if operation == "identity" else ("cpu_percent" if operation == "cpu" else "rss_bytes",)
    for metric in affected:
        assert group["metrics"][metric]["value"] is None
        assert group["metrics"][metric]["observed_processes"] == 0
        assert group["metrics"][metric]["reasons"] == ["process_exited"]


def test_parent_access_denied_is_not_confirmation_of_exit(processes):
    p = processes
    p.parent.errors["alive"] = p.psutil.AccessDenied(p.parent.pid)
    batch, alive = p.sample()
    assert alive
    assert batch["groups"]["benchmark"]["membership"] == "known"


def test_replay_only_samples_observer(processes):
    batch, alive = ProcessSampler(None).sample()
    assert alive
    assert batch["groups"]["observer"]["metrics"]["rss_bytes"]["value"] == 50
    for name in ("benchmark", "workers", "benchmark_total"):
        assert batch["groups"][name]["membership"] == "not_applicable"
        assert batch["groups"][name]["metrics"]["cpu_percent"]["reasons"] == ["replay"]
