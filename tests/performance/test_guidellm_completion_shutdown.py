"""RS-2 GuideLLM shutdown handoff: exit 0 and HTTP 200 starts are not 16/16."""

import asyncio
import hashlib
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

from benchmarks.cross_tool_runners.guidellm_completion import (
    classify_guidellm_completion,
    completion_subprocess_env,
    measurement_gaps,
    patch_worker_group_module,
    reproduce_shutdown_handoff,
    write_launch_verdict,
)
from benchmarks.real_serving_validation_2026_10_28.compare import assess_measurement


FIXTURE = Path(__file__).with_name("fixtures") / "guidellm_ulp_native.json"


def _events(trace):
    return [row["event"] for row in trace]


def test_legacy_handoff_drops_the_last_update_and_records_order(tmp_path):
    original = FIXTURE.read_bytes()
    frozen = tmp_path / "original-benchmarks.json"
    frozen.write_bytes(original)
    digest = hashlib.sha256(original).hexdigest()

    verdict = reproduce_shutdown_handoff(tmp_path / "legacy", request_count=16, drain=False)

    assert verdict["measurement_complete"] is False
    assert verdict["exported_successes"] == 15
    assert verdict["processing_requests"] == 1
    assert verdict["process_exit_code"] == 0
    assert verdict["http200_stream_starts"] == 16
    assert verdict["token_counts"] is None
    assert verdict["native_guidellm_report"] is False
    names = _events(verdict["trace"])
    assert names.index("shutdown_set_before_enqueue") < names.index("legacy_break_on_shutdown_without_drain")
    assert names.index("legacy_break_on_shutdown_without_drain") < names.index("enqueue_last_after_decision")
    assert "drain_yield" not in names
    text = (tmp_path / "legacy" / "completion-order-trace.jsonl").read_text()
    assert "enqueue_last_after_decision" in text
    assert all("wall" not in row and "unix" not in row for row in verdict["trace"])
    assert verdict["trace"] == [json.loads(line) for line in text.splitlines() if line]
    assert frozen.read_bytes() == original
    assert hashlib.sha256(frozen.read_bytes()).hexdigest() == digest
    assert not (tmp_path / "legacy" / "benchmarks.json").exists()


def test_drain_closes_the_same_shutdown_window(tmp_path):
    verdict = reproduce_shutdown_handoff(tmp_path / "drained", request_count=16, drain=True)

    assert verdict["measurement_complete"] is True
    assert verdict["exported_successes"] == 16
    assert verdict["processing_requests"] == 0
    assert verdict["process_exit_code"] == 0
    assert verdict["http200_stream_starts"] == 16
    assert verdict["token_counts"] is None
    names = _events(verdict["trace"])
    assert names.index("shutdown_observed_on_timeout") < names.index("enqueue_last_after_decision")
    assert names.index("enqueue_last_after_decision") < names.index("drain_yield")
    assert names.index("drain_yield") < names.index("drain_stopped_and_empty")
    assert "legacy_break_on_shutdown_without_drain" not in names
    mono = [row["mono_ns"] for row in verdict["trace"]]
    assert mono == sorted(mono)
    assert len(set(row["thread"] for row in verdict["trace"])) >= 2


def test_http200_starts_and_exit_zero_do_not_complete_a_short_export():
    verdict = classify_guidellm_completion(
        expected_requests=16,
        exported_successes=15,
        processing_requests=1,
        process_exit_code=0,
        http200_stream_starts=16,
    )
    assert verdict["measurement_complete"] is False
    assert verdict["http200_stream_start_is_not_full_collect"] is True
    assert verdict["process_exit_0_is_not_full_collect"] is True
    text = " ".join(verdict["reasons"])
    assert "processing_requests>0" in text
    assert "process exit 0" in text
    assert "HTTP200 stream-start" in text


def test_matching_http200_starts_still_are_not_the_success_proof():
    verdict = classify_guidellm_completion(
        expected_requests=16,
        exported_successes=16,
        processing_requests=0,
        process_exit_code=0,
        http200_stream_starts=16,
    )
    assert verdict["measurement_complete"] is True
    assert verdict["http200_stream_start_is_not_full_collect"] is True
    assert verdict["reasons"] == []


def test_wrapper_yields_the_update_enqueued_after_the_generator_returns():
    trace_rows = []

    class Trace:
        def record(self, event, **detail):
            trace_rows.append({"event": event, "mono_ns": time.monotonic_ns(), **detail})

    class Buffer:
        def __init__(self):
            self.queue = queue.Queue()

        def get_nowait(self):
            return self.queue.get_nowait()

    class Messaging:
        def __init__(self):
            self.buffer_receive_queue = Buffer()
            self.receive_stopped_event = threading.Event()

    class Group:
        def __init__(self):
            self.messaging = Messaging()
            self.shutdown_event = threading.Event()

        async def request_updates(self):
            for index in range(15):
                yield {"request_index": index, "processing_requests": 16 - (index + 1)}
            self.shutdown_event.set()
            threading.Thread(target=self._enqueue_last, name="receive", daemon=True).start()

        def _enqueue_last(self):
            time.sleep(0.05)
            self.messaging.buffer_receive_queue.queue.put(
                {"request_index": 15, "processing_requests": 0}
            )
            self.messaging.receive_stopped_event.set()

    module = type("worker_group", (), {})()
    module.WorkerProcessGroup = Group
    module.WorkerProcessState = type("WorkerProcessState", (), {})
    module.WorkerProcessState.received_callback = lambda self, update: update
    trace = Trace()
    patch_worker_group_module(module, trace)
    group = module.WorkerProcessGroup()

    async def collect():
        return [item async for item in group.request_updates()]

    items = asyncio.run(collect())
    assert [item["request_index"] for item in items] == list(range(16))
    assert items[-1]["processing_requests"] == 0
    names = [row["event"] for row in trace_rows]
    assert "worker_group_patched" in names
    assert names.index("upstream_generator_returned") < names.index("drain_yield")
    assert names.index("drain_yield") < names.index("request_updates_return")


def test_wrapper_does_not_invent_a_missing_terminal_update():
    class Trace:
        def record(self, event, **detail):
            return None

    class Buffer:
        def get_nowait(self):
            raise queue.Empty

    class Messaging:
        def __init__(self):
            self.buffer_receive_queue = Buffer()
            self.receive_stopped_event = threading.Event()

    class Group:
        def __init__(self):
            self.messaging = Messaging()

        async def request_updates(self):
            yield {"request_index": 0, "processing_requests": 1}
            threading.Thread(target=self.messaging.receive_stopped_event.set, daemon=True).start()

    module = type("worker_group", (), {})()
    module.WorkerProcessGroup = Group
    module.WorkerProcessState = type("State", (), {"received_callback": lambda self, update: update})
    patch_worker_group_module(module, Trace())
    items = asyncio.run(_collect(module.WorkerProcessGroup()))
    assert items == [{"request_index": 0, "processing_requests": 1}]


async def _collect(group):
    return [item async for item in group.request_updates()]


def _view(successes, processing, report: Path):
    metrics = {
        name: {"value": 1.0}
        for name in (
            "ttft_ms", "e2e_ms", "tpot_ms", "request_throughput", "output_token_throughput",
        )
    }
    return {
        "counts": {
            "submitted": successes, "succeeded": successes, "failed": 0, "incomplete": 0,
            "input_tokens": 1106 if successes == 15 else 1200,
            "output_tokens": 1920 if successes == 15 else 2048,
        },
        "metrics": metrics,
        "native_completion": {
            "created_requests": 16,
            "processed_requests": successes,
            "processing_requests": processing,
        },
        "raw": {"native_report": str(report)},
    }


def test_harness_rejects_exit_zero_with_a_live_processing_request(tmp_path):
    report = tmp_path / "benchmarks.json"
    report.write_text("{}\n")
    before = report.read_bytes()
    (tmp_path / "launch-result.json").write_text(json.dumps({"exit_code": 0}) + "\n")
    (tmp_path / "http200-stream-starts.json").write_text(
        json.dumps({"http200_stream_starts": 16}) + "\n"
    )
    (tmp_path / "completion-order-trace.jsonl").write_text(
        json.dumps({"seq": 0, "mono_ns": 1, "thread": "receive", "event": "shutdown_set_before_enqueue"}) + "\n"
        + json.dumps({"seq": 1, "mono_ns": 2, "thread": "consumer", "event": "legacy_break_on_shutdown_without_drain"}) + "\n"
        + json.dumps({"seq": 2, "mono_ns": 3, "thread": "receive", "event": "enqueue_last_after_decision"}) + "\n"
    )
    assessed = assess_measurement("guidellm", tmp_path, _view(15, 1, report), 16)
    assert assessed["measurement_status"] == "failed"
    text = " ".join(assessed["measurement_reasons"])
    assert "processing_requests>0" in text
    assert "process exit 0" in text
    assert "HTTP200 stream-start" in text
    assert report.read_bytes() == before


def test_harness_passes_only_with_sixteen_exports_and_runtime_trace(tmp_path):
    report = tmp_path / "benchmarks.json"
    report.write_text("{}\n")
    (tmp_path / "launch-result.json").write_text(json.dumps({"exit_code": 0}) + "\n")
    (tmp_path / "http200-stream-starts.json").write_text(
        json.dumps({"http200_stream_starts": 16}) + "\n"
    )
    (tmp_path / "completion-order-trace.jsonl").write_text(
        "".join(
            json.dumps({"seq": index, "mono_ns": index + 1, "thread": "main", "event": name}) + "\n"
            for index, name in enumerate((
                "coordination_installed",
                "worker_group_patched",
                "upstream_generator_returned",
                "drain_stopped_and_empty",
                "request_updates_return",
            ))
        )
    )
    passed = assess_measurement("guidellm", tmp_path, _view(16, 0, report), 16)
    assert passed["measurement_status"] == "passed"
    assert passed["measurement_reasons"] == []

    (tmp_path / "completion-order-trace.jsonl").unlink()
    untraced = assess_measurement("guidellm", tmp_path, _view(16, 0, report), 16)
    assert untraced["measurement_status"] == "indeterminate"
    assert any("process exit 0" in reason for reason in untraced["measurement_reasons"])


def test_launch_verdict_reads_native_rows_without_rewriting_them(tmp_path):
    native = {
        "benchmarks": [{
            "requests": {"successful": [{"prompt_tokens": 1}] * 15},
            "scheduler_state": {
                "created_requests": 16, "processed_requests": 15, "processing_requests": 1,
            },
        }]
    }
    report = tmp_path / "benchmarks.json"
    report.write_text(json.dumps(native))
    before = report.read_bytes()
    (tmp_path / "launch-result.json").write_text(json.dumps({"exit_code": 0}) + "\n")
    (tmp_path / "http200-stream-starts.json").write_text(
        json.dumps({"http200_stream_starts": 16}) + "\n"
    )
    verdict = write_launch_verdict(tmp_path, expected_requests=16)
    assert verdict["measurement_complete"] is False
    assert verdict["exported_successes"] == 15
    assert verdict["processing_requests"] == 1
    assert report.read_bytes() == before
    assert json.loads((tmp_path / "completion-verdict.json").read_text())["exported_successes"] == 15


def test_launch_verdict_requires_the_runtime_trace(tmp_path):
    native = {
        "benchmarks": [{
            "requests": {"successful": [{}] * 16},
            "scheduler_state": {"created_requests": 16, "processing_requests": 0},
        }]
    }
    report = tmp_path / "benchmarks.json"
    report.write_text(json.dumps(native))
    before = report.read_bytes()
    (tmp_path / "launch-result.json").write_text(json.dumps({"exit_code": 0}) + "\n")
    untraced = write_launch_verdict(tmp_path, expected_requests=16)
    assert untraced["measurement_complete"] is False
    assert any("process exit 0" in reason for reason in untraced["reasons"])
    (tmp_path / "completion-order-trace.jsonl").write_text(
        "".join(
            json.dumps({"seq": index, "mono_ns": index, "thread": "main", "event": name}) + "\n"
            for index, name in enumerate(("worker_group_patched", "request_updates_return"))
        )
    )
    traced = write_launch_verdict(tmp_path, expected_requests=16)
    assert traced["measurement_complete"] is True
    assert traced["reasons"] == []
    assert report.read_bytes() == before


def test_sitecustomize_records_coordination_before_guidellm_import(tmp_path):
    site = Path(__file__).resolve().parents[2] / "benchmarks/cross_tool_runners/guidellm_completion_site"
    trace = tmp_path / "completion-order-trace.jsonl"
    env = os.environ.copy()
    env["PERF_BENCHMARK_GUIDELLM_COMPLETION"] = "1"
    env["PERF_BENCHMARK_GUIDELLM_COMPLETION_TRACE"] = str(trace)
    env["PYTHONPATH"] = str(site)
    completed = subprocess.run(
        [sys.executable, "-c", "import guidellm"],
        env=env, text=True, capture_output=True, check=False,
    )
    assert completed.returncode != 0
    rows = [json.loads(line) for line in trace.read_text().splitlines() if line]
    assert rows[0]["event"] == "coordination_installed"
    assert "mono_ns" in rows[0]
    assert "wall" not in rows[0] and "unix" not in rows[0]


def test_other_tools_do_not_require_the_guidellm_trace(tmp_path):
    report = tmp_path / "result.json"
    report.write_text("{}\n")
    assessed = assess_measurement("vllm", tmp_path, _view(16, 0, report), 16)
    assert assessed["measurement_status"] == "passed"


def test_subprocess_env_arms_completion_coordination(tmp_path):
    env = completion_subprocess_env({"PYTHONPATH": "/already", "GUIDELLM__MP_POLL_INTERVAL": "1"}, tmp_path)
    assert env["PERF_BENCHMARK_GUIDELLM_COMPLETION"] == "1"
    assert env["PERF_BENCHMARK_GUIDELLM_COMPLETION_TRACE"].endswith("completion-order-trace.jsonl")
    site, previous = env["PYTHONPATH"].split(":")
    assert site.endswith("guidellm_completion_site")
    assert (Path(site) / "sitecustomize.py").is_file()
    assert previous == "/already"
    assert env["GUIDELLM__MP_POLL_INTERVAL"] == "1"
    failures, missing = measurement_gaps(
        {"counts": {"succeeded": 16}, "native_completion": {"processing_requests": 0}},
        tmp_path,
        16,
    )
    assert any("ordering trace" in item for item in missing)
    assert failures == []
