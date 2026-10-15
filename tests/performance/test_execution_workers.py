import asyncio
import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter_ns
from types import SimpleNamespace

import pytest

from benchmarks.execution_diagnostics import ExecutionProbe
from benchmarks.execution_workers import shard_concurrency, summarize, receive
from perf_benchmark.pipeline.scheduling.mechanics import AttemptLease


def test_concurrency_is_partitioned_not_multiplied():
    assert shard_concurrency(1000, 4) == [250] * 4
    assert shard_concurrency(1001, 4) == [251, 250, 250, 250]
    with pytest.raises(ValueError):
        shard_concurrency(1, 4)


def test_pool_samples_not_worker_percentiles_and_preserve_failure():
    args = SimpleNamespace(scenario="native", workers=2, concurrency=4)
    window = dict(start=1, end=2)
    def row(latencies):
        return ("result", dict(window_ns=window, first_body_sha256="same", requests_s=1,
                               average_in_flight=2), dict(ttft=latencies, e2e=latencies, loop_lag=[1]))
    result = summarize(args, window, [row([1] * 200), row([100])], {})
    assert result["e2e_p99_ms"] == 1
    assert result["requests_s"] == 2
    assert result["average_http_in_flight"] == 4
    assert result["formal_result_claim"] is False
    assert not result["errors"]
    assert summarize(args, window, [row([1]), EOFError("dead worker")], {})["errors"]


async def test_receive_timeout_is_bounded():
    class Pipe:
        def poll(self, timeout):
            return False
    with pytest.raises(TimeoutError):
        await receive(Pipe(), .01)


async def test_refill_probe_correlates_across_tasks_without_crossing_workers():
    calls = []
    async def prepare(request):
        return SimpleNamespace(input=request)
    async def execute(prepared, signal):
        at = perf_counter_ns()
        await asyncio.sleep(0)
        return SimpleNamespace(request=SimpleNamespace(started_ns=at, response_completed_ns=perf_counter_ns()))
    async def release(prepared):
        calls.append(prepared.input.turn.id)
    async def admit(ticket):
        return AttemptLease(0, 0, 0, None, lambda: None)
    async def wait():
        await asyncio.sleep(0)
    runtime = SimpleNamespace(prepare_attempt=prepare, execute_attempt=execute, release=release)
    engine = SimpleNamespace(strategy=SimpleNamespace(session_clock=None, attempts=SimpleNamespace(admit=admit)),
                             metrics=SimpleNamespace(wait_for_headroom=wait))
    result = SimpleNamespace(profile_samples={}, start=0, end=1 << 62)
    probe = ExecutionProbe(result, sample_every=1).install(runtime, engine)
    async def attempt(name):
        await engine.metrics.wait_for_headroom()
        prepared = await runtime.prepare_attempt(SimpleNamespace(turn=SimpleNamespace(id=name), attempt=1))
        lease = await engine.strategy.attempts.admit(None)
        await runtime.execute_attempt(prepared, None)
        await runtime.release(prepared)
        lease.release()
    async def lane(index):
        probe.worker_started(index)
        for number in range(3):
            await asyncio.create_task(attempt(f"{index}:{number}"))
    await asyncio.gather(lane(0), lane(1))
    assert len(calls) == 6 and len(set(calls)) == 6
    assert len(probe.rows) == 4 and not probe.active and not probe.current
    for row in probe.rows:
        assert row["turn_id"].split(':')[0] == row["next_turn_id"].split(':')[0]
        times = [row[key] for key in ("native_completed_ns", "runtime_returned_ns", "release_begin_ns",
                                      "release_returned_ns", "slot_released_ns", "next_prepare_begin_ns",
                                      "next_prepare_end_ns", "next_sent_ns")]
        assert times == sorted(times)
        assert row["result_headroom_wait_ns"] >= 0
    assert probe.report()["incomplete_samples"] == 2


@pytest.mark.parametrize("scenario", ["native", "full"])
def test_two_workers_share_one_fixture_window_and_drain(scenario):
    command = [sys.executable, '-m', 'benchmarks.execution_workers', '--scenario', scenario,
               '--workers', '2', '--concurrency', '4', '--chunks', '4', '--warmup', '.3',
               '--duration', '.5', '--repetitions', '1', '--json']
    completed = subprocess.run(command, cwd=Path(__file__).parents[2], capture_output=True, text=True, timeout=90)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    record = json.loads(completed.stdout)
    assert not record['errors'] and record['shards'] == [2, 2]
    assert record['requests_s'] > 0 and record['samples']['e2e'] > 0
    assert record['formal_result_claim'] is False
    assert len({tuple(row['window_ns'].items()) for row in record['worker_results']}) == 1
    assert record['average_http_in_flight'] <= 4.01


@pytest.mark.parametrize("failure", [RuntimeError, asyncio.CancelledError])
async def test_probe_preserves_failure_and_release(failure):
    releases = []
    async def prepare(request):
        return SimpleNamespace(input=request)
    async def execute(prepared, signal):
        raise failure("fixture failure")
    async def release(prepared):
        releases.append(prepared)
    runtime = SimpleNamespace(prepare_attempt=prepare, execute_attempt=execute, release=release)
    probe = ExecutionProbe(SimpleNamespace(profile_samples={}, start=0, end=1 << 62), sample_every=1).install(runtime, None)
    probe.worker_started(0)
    prepared = await runtime.prepare_attempt(SimpleNamespace(turn=SimpleNamespace(id="turn"), attempt=1))
    try:
        with pytest.raises(failure):
            await runtime.execute_attempt(prepared, None)
    finally:
        await runtime.release(prepared)
    assert releases == [prepared] and not probe.active and not probe.current
    assert not probe.rows


def test_probe_timeline_correlates_gc_cpu_and_loop_gap():
    probe = ExecutionProbe(SimpleNamespace(profile_samples={}), limit=1)
    probe.record_gc(2, 100, 20_000_100, 15_000_000, 7)
    probe.loop_tick(10_000_100, 10_000_100, 10)
    probe.loop_tick(30_000_100, 40_000_100, 5_000_010)
    timeline = probe.report()["runtime_timeline"]
    assert timeline["gc_collections"][0]["wall_ns"] == 20_000_000
    assert timeline["gc_collections"][0]["thread_cpu_ns"] == 15_000_000
    assert timeline["gc_collections"][0]["thread_id"] == 7
    assert timeline["loop_gaps"][0]["lag_ns"] == 10_000_000
    assert timeline["loop_gaps"][0]["interval_wall_ns"] == 30_000_000
    assert timeline["loop_gaps"][0]["interval_thread_cpu_ns"] == 5_000_000
    assert probe.report()["formal_result_claim"] is False


def test_probe_timeline_bounds_each_lane_and_counts_drops():
    probe = ExecutionProbe(SimpleNamespace(profile_samples={}), limit=1)
    for index in range(2):
        probe.record_gc(index, 0, 2_000_000, 1_000_000, 7)
        probe.record_batch("metrics", 0, 2_000_000, 1_000_000, 8)
        probe.loop_tick(0, 6_000_000 + index, index)
    timeline = probe.report()["runtime_timeline"]
    for lane in ("gc_collections", "writer_batches", "loop_gaps"):
        assert len(timeline[lane]) == 1 and timeline["dropped"][lane] == 1
    assert timeline["writer_batches"][0]["kind"] == "metrics"
    assert timeline["writer_batches"][0]["wall_ns"] == 2_000_000
    assert timeline["writer_batches"][0]["thread_cpu_ns"] == 1_000_000


def test_probe_timeline_keeps_first_loop_cpu_unknown_and_omits_small_events():
    probe = ExecutionProbe(SimpleNamespace(profile_samples={}))
    probe.record_batch("saver", 0, 999_999, 2, 8)
    probe.loop_tick(0, 4_999_999, 10)
    assert not probe.report()["runtime_timeline"]["writer_batches"]
    assert not probe.report()["runtime_timeline"]["loop_gaps"]
    fresh = ExecutionProbe(SimpleNamespace(profile_samples={}))
    fresh.loop_tick(0, 5_000_000, 10)
    row = fresh.report()["runtime_timeline"]["loop_gaps"][0]
    assert row["interval_wall_ns"] is None and row["interval_thread_cpu_ns"] is None


def test_probe_captures_gc_policy_at_install(monkeypatch):
    import benchmarks.execution_diagnostics as diagnostics

    monkeypatch.setattr(diagnostics.gc, "isenabled", lambda: False)
    monkeypatch.setattr(diagnostics, "perf_counter_ns", lambda: 123)
    runtime = SimpleNamespace(prepare_attempt=None, execute_attempt=None, release=None)
    probe = ExecutionProbe(SimpleNamespace(profile_samples={})).install(runtime, None)
    timeline = probe.report()["runtime_timeline"]
    assert timeline["gc_enabled_at_install"] is False
    assert timeline["gc_policy_observed_ns"] == 123


def test_probe_linux_schedstat_correlates_raw_counters_and_interval_deltas(monkeypatch):
    import benchmarks.execution_diagnostics as diagnostics

    monkeypatch.setattr(diagnostics, "platform", "linux")
    readings = iter(["100 20 3\n", "130 40 5\n", "140 42 6\n"])
    observed_paths = []

    def read_text(path):
        observed_paths.append(str(path))
        return next(readings)

    monkeypatch.setattr(diagnostics.Path, "read_text", read_text)
    stamps = iter([10, 11, 20, 21, 30, 31])
    monkeypatch.setattr(diagnostics, "perf_counter_ns", lambda: next(stamps))
    probe = ExecutionProbe(SimpleNamespace(profile_samples={}), limit=1)
    probe.loop_tick(0, 0, 10)
    probe.loop_tick(10_000_000, 20_000_000, 15)
    probe.loop_tick(30_000_000, 40_000_000, 20)
    timeline = probe.report()["runtime_timeline"]
    row = timeline["loop_schedstat"][0]
    assert row == {
        "expected_ns": 10_000_000, "observed_ns": 20_000_000,
        "availability": "available", "read_start_ns": 20, "read_end_ns": 21,
        "previous_read_start_ns": 10, "previous_read_end_ns": 11,
        "runtime_ns": 130, "runqueue_wait_ns": 40, "timeslices": 5,
        "interval_delta": {"availability": "available", "runtime_ns": 30,
                           "runqueue_wait_ns": 20, "timeslices": 2},
    }
    assert observed_paths == ["/proc/thread-self/schedstat"] * 3
    assert timeline["loop_schedstat_status"]["availability"] == "available"
    assert timeline["dropped"]["loop_schedstat"] == 1
    assert probe.report()["formal_result_claim"] is False


def test_probe_schedstat_preserves_previous_read_overrunning_next_deadline(monkeypatch):
    import benchmarks.execution_diagnostics as diagnostics

    monkeypatch.setattr(diagnostics, "platform", "linux")
    readings = iter(["100 20 3", "130 40 5"])
    monkeypatch.setattr(diagnostics.Path, "read_text", lambda _path: next(readings))
    stamps = iter([0, 25_000_000, 25_000_000, 25_000_100])
    monkeypatch.setattr(diagnostics, "perf_counter_ns", lambda: next(stamps))
    probe = ExecutionProbe(SimpleNamespace(profile_samples={}))
    probe.loop_tick(0, 0, 10)
    probe.loop_tick(10_000_000, 25_000_000, 15)
    timeline = probe.report()["runtime_timeline"]
    row = timeline["loop_schedstat"][0]
    assert (row["previous_read_start_ns"], row["previous_read_end_ns"]) == (0, 25_000_000)
    assert row["previous_read_end_ns"] > row["expected_ns"]
    assert (row["read_start_ns"], row["read_end_ns"]) == (25_000_000, 25_000_100)
    assert timeline["loop_gaps"][0]["interval_wall_ns"] == 25_000_000
    assert row["interval_delta"] == {
        "availability": "available", "runtime_ns": 30, "runqueue_wait_ns": 20, "timeslices": 2,
    }
    assert "not loop intervals" in timeline["loop_schedstat_scope"]


@pytest.mark.parametrize("reading,reason", [
    (PermissionError("denied"), "read_failed"),
    (FileNotFoundError("missing"), "read_failed"),
    ("1 2\n", "invalid_counters"),
    ("1 nope 3\n", "invalid_counters"),
    ("1 -2 3\n", "invalid_counters"),
    ("0 0 0\n", "inactive_counters"),
])
def test_probe_schedstat_unavailable_preserves_loop_evidence(monkeypatch, reading, reason):
    import benchmarks.execution_diagnostics as diagnostics

    monkeypatch.setattr(diagnostics, "platform", "linux")

    def read_text(_path):
        if isinstance(reading, Exception):
            raise reading
        return reading

    monkeypatch.setattr(diagnostics.Path, "read_text", read_text)
    probe = ExecutionProbe(SimpleNamespace(profile_samples={}))
    probe.loop_tick(0, 6_000_000, 10)
    timeline = probe.report()["runtime_timeline"]
    assert timeline["loop_gaps"][0]["lag_ns"] == 6_000_000
    row = timeline["loop_schedstat"][0]
    assert row["availability"] == "unavailable" and row["reason"] == reason
    assert "interval_delta" not in row
    assert timeline["loop_schedstat_status"]["reason"] == reason


def test_probe_schedstat_darwin_is_explicitly_unavailable_without_proc_reads(monkeypatch):
    import benchmarks.execution_diagnostics as diagnostics

    monkeypatch.setattr(diagnostics, "platform", "darwin")

    def read_text(_path):
        raise AssertionError("unsupported platform must not read proc")

    monkeypatch.setattr(diagnostics.Path, "read_text", read_text)
    probe = ExecutionProbe(SimpleNamespace(profile_samples={}))
    probe.loop_tick(0, 0, 10)
    assert probe.report()["runtime_timeline"]["loop_schedstat_status"] == {
        "availability": "unavailable", "reason": "unsupported_platform",
    }


def test_probe_schedstat_accepts_measured_zero_runqueue_wait(monkeypatch):
    import benchmarks.execution_diagnostics as diagnostics

    monkeypatch.setattr(diagnostics, "platform", "linux")
    readings = iter(["100 0 3", "130 0 4"])
    monkeypatch.setattr(diagnostics.Path, "read_text", lambda _path: next(readings))
    probe = ExecutionProbe(SimpleNamespace(profile_samples={}))
    probe.loop_tick(0, 0, 10)
    probe.loop_tick(10_000_000, 20_000_000, 15)
    row = probe.report()["runtime_timeline"]["loop_schedstat"][0]
    assert row["availability"] == "available"
    assert row["interval_delta"] == {
        "availability": "available", "runtime_ns": 30, "runqueue_wait_ns": 0, "timeslices": 1,
    }


@pytest.mark.parametrize("middle,reason", [
    ("90 19 2", "counters_regressed"),
    ("0 0 0", "previous_sample_unavailable"),
    (PermissionError("denied"), "previous_sample_unavailable"),
])
def test_probe_schedstat_never_subtracts_regressed_or_missing_sample(monkeypatch, middle, reason):
    import benchmarks.execution_diagnostics as diagnostics

    monkeypatch.setattr(diagnostics, "platform", "linux")
    readings = iter(["100 20 3", middle, "110 30 4"])
    def read_text(_path):
        reading = next(readings)
        if isinstance(reading, Exception):
            raise reading
        return reading

    monkeypatch.setattr(diagnostics.Path, "read_text", read_text)
    probe = ExecutionProbe(SimpleNamespace(profile_samples={}))
    probe.loop_tick(0, 0, 10)
    probe.loop_tick(10_000_000, 20_000_000, 15)
    if reason == "counters_regressed":
        row = probe.report()["runtime_timeline"]["loop_schedstat"][0]
    else:
        probe.loop_tick(30_000_000, 40_000_000, 20)
        row = probe.report()["runtime_timeline"]["loop_schedstat"][1]
    assert row["interval_delta"] == {"availability": "unavailable", "reason": reason}
