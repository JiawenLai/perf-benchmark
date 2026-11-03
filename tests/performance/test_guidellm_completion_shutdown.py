"""GuideLLM shutdown handoff and W3-4 formal timing claims.

Exit 0 and HTTP 200 starts are not 16/16. The RS-2 handoff pair is not Formal.
"""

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

from benchmarks.cross_tool_runners.guidellm_aiperf import _LAUNCH_ENV_KEYS
from benchmarks.cross_tool_runners.guidellm_completion import (
    CLEAR,
    FORMAL_INEQUALITIES,
    PREFERRED_IMAGE,
    SOT_IMAGES,
    assess_formal_timing_claim,
    classify_guidellm_completion,
    completion_subprocess_env,
    measurement_gaps,
    patch_worker_group_module,
    reproduce_shutdown_handoff,
    write_launch_verdict,
)
from benchmarks.guidellm_15_16_timing_live import build_report, main as timing_main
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
    assert verdict["formal_done"] is False
    assert verdict["live_remeasure_recorded"] is False
    assert verdict["handoff_only_is_formal"] is False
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
    assert verdict["formal_done"] is False
    assert verdict["live_remeasure_recorded"] is False
    assert verdict["handoff_only_is_formal"] is False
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
    assert module.WorkerGroupState is module.WorkerProcessState


def _group_module():
    class Group:
        async def request_updates(self):
            if False:
                yield None

    module = type("worker_group", (), {})()
    module.WorkerProcessGroup = Group
    return module


class _NameTrace:
    def __init__(self):
        self.rows = []

    def record(self, event, **detail):
        self.rows.append((event, detail))


def test_patch_aliases_worker_group_state_when_that_is_the_export():
    module = _group_module()
    state = type("WorkerGroupState", (), {})
    state.received_callback = lambda self, update: update
    module.WorkerGroupState = state
    trace = _NameTrace()
    patch_worker_group_module(module, trace)
    assert module.WorkerProcessState is state
    assert module.WorkerGroupState.received_callback is state.received_callback
    assert state.received_callback(None, {"n": 1}) == {"n": 1}
    assert ("worker_group_patched", {"state": "WorkerGroupState"}) in trace.rows
    wrapped = state.received_callback
    patch_worker_group_module(module, trace)
    assert state.received_callback is wrapped


def test_patch_wraps_both_state_classes_when_both_are_distinct():
    module = _group_module()
    group_state = type("WorkerGroupState", (), {})
    process_state = type("WorkerProcessState", (), {})
    group_state.received_callback = lambda self, update: ("group", update)
    process_state.received_callback = lambda self, update: ("process", update)
    module.WorkerGroupState = group_state
    module.WorkerProcessState = process_state
    patch_worker_group_module(module, _NameTrace())
    assert module.WorkerGroupState is group_state
    assert module.WorkerProcessState is process_state
    assert group_state.received_callback(None, 1) == ("group", 1)
    assert process_state.received_callback(None, 1) == ("process", 1)


def test_patch_refuses_a_module_with_neither_state_class():
    module = _group_module()
    try:
        patch_worker_group_module(module, _NameTrace())
    except AttributeError as exc:
        text = str(exc)
    else:
        raise AssertionError("missing state class was accepted")
    assert "WorkerGroupState" in text
    assert "WorkerProcessState" in text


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
    stored = json.loads((tmp_path / "completion-verdict.json").read_text())
    assert stored["exported_successes"] == 15
    assert stored["formal_done"] is False
    assert stored["live_remeasure_recorded"] is False
    assert stored["http200_start_is_complete"] is False
    assert stored["exit0_is_16_of_16"] is False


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
    assert env["PERF_BENCHMARK_GUIDELLM_FORMAL_CARD"] == "W3-4"
    assert env["PERF_BENCHMARK_GUIDELLM_CLEAR"] == CLEAR
    assert "PERF_BENCHMARK_GUIDELLM_FORMAL_CARD" in _LAUNCH_ENV_KEYS
    assert "PERF_BENCHMARK_GUIDELLM_CLEAR" in _LAUNCH_ENV_KEYS
    assert "GUIDELLM__MP_POLL_INTERVAL" in _LAUNCH_ENV_KEYS
    failures, missing = measurement_gaps(
        {"counts": {"succeeded": 16}, "native_completion": {"processing_requests": 0}},
        tmp_path,
        16,
    )
    assert any("ordering trace" in item for item in missing)
    assert failures == []


def _live_trace(extra=()):
    names = (
        "coordination_installed",
        "formal_card",
        "worker_group_patched",
        "upstream_generator_returned",
        "drain_stopped_and_empty",
        *extra,
        "request_updates_return",
    )
    return [
        {"seq": index, "mono_ns": 1000 + index, "thread": "main", "event": name}
        for index, name in enumerate(names)
    ]


def _live_capture(**overrides):
    capture = {
        "source": "live",
        "run_id": "run-w3-guidellm-timing-001",
        "image": PREFERRED_IMAGE,
        "host": "windows_docker",
        "engine": "vllm",
        "expected_requests": 16,
        "exported_successes": 16,
        "processing_requests": 0,
        "process_exit_code": 0,
        "http200_stream_starts": 16,
        "order_trace": _live_trace(),
        "stream": True,
        "natural_eos": True,
        "ignore_eos": False,
    }
    capture.update(overrides)
    return capture


def test_sitecustomize_records_the_formal_card(tmp_path):
    site = Path(__file__).resolve().parents[2] / "benchmarks/cross_tool_runners/guidellm_completion_site"
    trace = tmp_path / "completion-order-trace.jsonl"
    env = os.environ.copy()
    env["PERF_BENCHMARK_GUIDELLM_COMPLETION"] = "1"
    env["PERF_BENCHMARK_GUIDELLM_COMPLETION_TRACE"] = str(trace)
    env["PERF_BENCHMARK_GUIDELLM_FORMAL_CARD"] = "W3-4"
    env["PERF_BENCHMARK_GUIDELLM_CLEAR"] = CLEAR
    env["PYTHONPATH"] = str(site)
    completed = subprocess.run(
        [sys.executable, "-c", "import guidellm"],
        env=env, text=True, capture_output=True, check=False,
    )
    assert completed.returncode != 0
    rows = [json.loads(line) for line in trace.read_text().splitlines() if line]
    assert rows[0]["event"] == "coordination_installed"
    card = next(row for row in rows if row["event"] == "formal_card")
    assert card["card"] == "W3-4"
    assert card["clear"] == CLEAR
    assert isinstance(card["mono_ns"], int)
    assert "wall" not in card and "unix" not in card


def test_default_report_does_not_launch_or_invent_a_sixteenth():
    report = build_report(None)
    assert report["clear"] == CLEAR
    assert report["outcome"] == "live_contrast_not_executed"
    assert report["formal_done"] is False
    assert report["live_remeasure_recorded"] is False
    assert report["run_id"] is None
    assert report["exported_successes"] is None
    assert report["acceptance"] == "not_yet_accepted"
    assert report["historical_native"]["exported_successes"] == 15
    assert report["historical_native"]["processing_requests"] == 1
    assert report["historical_native"]["rewritten"] is False
    assert report["historical_native"]["input_tokens"] == 1106
    assert report["historical_native"]["output_tokens"] == 1920
    assert report["dig_hold"] is True
    assert report["w3_5_locked"] is False
    assert report["soft_ok_closes_formal"] is False
    assert report["rs2_soft_ok_redone"] is False
    assert report["tip"] == "ad5bb36a"
    assert report["lock"].endswith("ac-lock-2026-11-03-w3-4-guidellm-15-16-timing-live.md")
    assert report["notion"].startswith("https://app.notion.com/p/40991aaf20ca8111835ef3889ec7fb36")
    assert report["citations"]["open_row"] == "GuideLLM 少收口 1 条"
    assert report["citations"]["rs2_role"] == "prior_soft_ok_history_only"
    assert tuple(report["inequalities"]) == FORMAL_INEQUALITIES
    assert report["image_order"] == list(SOT_IMAGES)
    assert report["preferred_image"] == PREFERRED_IMAGE
    assert report["required_host"]["executed"] is False
    assert report["required_host"]["kind"] == "windows_docker"


def test_live_sixteen_records_timing_without_closing_formal():
    report = build_report(_live_capture())
    assert report["outcome"] == "measured_16_of_16"
    assert report["live_remeasure_recorded"] is True
    assert report["measurement_complete"] is True
    assert report["formal_done"] is False
    assert report["acceptance"] == "not_yet_accepted"
    assert report["exported_successes"] == 16
    assert report["processing_requests"] == 0
    assert report["token_counts"] is None
    assert report["http200_start_is_complete"] is False
    assert report["exit0_is_16_of_16"] is False
    assert report["reasons"] == []
    assert report["historical_native"]["exported_successes"] == 15
    assert report["historical_native"]["rewritten"] is False
    assert report["required_host"]["executed"] is True
    assert report["required_host"]["formal_done"] is False
    assert report["run_id"] == "run-w3-guidellm-timing-001"


def test_live_fifteen_stays_incomplete_with_timing():
    report = build_report(_live_capture(exported_successes=15, processing_requests=1))
    assert report["outcome"] == "honest_incomplete"
    assert report["live_remeasure_recorded"] is True
    assert report["measurement_complete"] is False
    assert report["formal_done"] is False
    assert report["exported_successes"] == 15
    assert report["token_counts"] is None
    text = " ".join(report["reasons"])
    assert "processing_requests>0" in text
    assert "process exit 0" in text
    assert "HTTP200 stream-start" in text
    assert report["http200_start_is_complete"] is False
    assert report["exit0_is_16_of_16"] is False


def test_claimed_complete_flags_do_not_promote_a_short_export():
    claim = assess_formal_timing_claim(_live_capture(
        exported_successes=15,
        processing_requests=1,
        outcome="measured_16_of_16",
        measurement_complete=True,
    ))
    assert claim["outcome"] == "honest_incomplete"
    assert claim["measurement_complete"] is False
    assert claim["exported_successes"] == 15


def test_formal_done_flag_is_refused():
    claim = assess_formal_timing_claim(_live_capture(formal_done=True))
    assert claim["outcome"] == "rejected"
    assert claim["reason"] == "formal_done_refused"
    assert claim["formal_done"] is False
    assert claim["live_remeasure_recorded"] is False
    assert claim["run_id"] is None


def test_rs2_and_handoff_are_not_formal_proof():
    rs2 = assess_formal_timing_claim(_live_capture(source="rs2_soft_ok"))
    assert rs2["reason"] == "rs2_soft_ok_is_not_formal_remeasure"
    assert rs2["live_remeasure_recorded"] is False
    assert rs2["rs2_soft_ok_redone"] is False
    assert rs2["formal_done"] is False
    handoff = assess_formal_timing_claim({"source": "handoff", "exported_successes": 16})
    assert handoff["reason"] == "handoff_only_is_not_formal"
    assert handoff["pr97_redone"] is False
    pr97 = assess_formal_timing_claim({"claim_basis": "#97", "run_id": "run-w3-reused"})
    assert pr97["reason"] == "rs2_soft_ok_is_not_formal_remeasure"


def test_synthetic_handoff_trace_is_not_a_live_remeasure(tmp_path):
    legacy = reproduce_shutdown_handoff(tmp_path / "legacy", request_count=16, drain=False)
    drained = reproduce_shutdown_handoff(tmp_path / "drained", request_count=16, drain=True)
    for verdict in (legacy, drained):
        claim = assess_formal_timing_claim(_live_capture(
            exported_successes=verdict["exported_successes"],
            processing_requests=verdict["processing_requests"],
            order_trace=verdict["trace"],
        ))
        assert claim["reason"] == "handoff_only_is_not_formal"
        assert claim["live_remeasure_recorded"] is False
        assert claim["formal_done"] is False


def test_missing_trace_or_run_id_is_not_recorded():
    untraced = assess_formal_timing_claim(_live_capture(order_trace=[]))
    assert untraced["reason"] == "runtime timing evidence missing"
    assert untraced["live_remeasure_recorded"] is False
    missing = assess_formal_timing_claim(_live_capture(run_id="rs2"))
    assert missing["reason"] == "new_formal_run_id_required"
    assert missing["run_id"] is None


def test_eng_named_run_id_and_sglang_image_can_record():
    claim = assess_formal_timing_claim(_live_capture(
        run_id="run-eng-guidellm-timing",
        eng_named_run_id=True,
        image=SOT_IMAGES[0],
        engine="sglang",
    ))
    assert claim["live_remeasure_recorded"] is True
    assert claim["run_id"] == "run-eng-guidellm-timing"
    assert claim["image"] == SOT_IMAGES[0]
    assert claim["engine"] == "sglang"
    assert claim["formal_done"] is False
    unnamed = assess_formal_timing_claim(_live_capture(run_id="run-eng-guidellm-timing"))
    assert unnamed["reason"] == "new_formal_run_id_required"


def test_wrong_image_host_clock_and_recipe_are_rejected():
    assert assess_formal_timing_claim(
        _live_capture(image="vllm/vllm-openai:latest")
    )["reason"] == "image_not_sot"
    assert assess_formal_timing_claim(
        _live_capture(host="linux_ci")
    )["reason"] == "host_provenance_missing"
    traced = _live_trace()
    traced[0]["mono_ns"] = 5000
    assert assess_formal_timing_claim(
        _live_capture(order_trace=traced)
    )["reason"] == "runtime timing evidence is not monotonic"
    stamped = _live_trace()
    stamped[0]["wall_ns"] = 1
    assert assess_formal_timing_claim(
        _live_capture(order_trace=stamped)
    )["reason"] == "completion traces must not store wall-clock stamps"
    assert assess_formal_timing_claim(
        _live_capture(ignore_eos=True)
    )["reason"] == "recipe_is_not_stream_natural_eos"


def test_invented_sixteenth_and_history_rewrite_are_refused():
    invented = assess_formal_timing_claim(_live_capture(
        invented_request=True, exported_successes=16,
    ))
    assert invented["reason"] == "invented_sixteenth_request"
    assert invented["invented_sixteenth"] is False
    assert invented["exported_successes"] is None
    assert invented["live_remeasure_recorded"] is False
    rewritten = assess_formal_timing_claim({"overwrite_native_reports": True})
    assert rewritten["reason"] == "history_stays"
    assert rewritten["history_rewritten"] is False
    assert rewritten["native_report_rewritten"] is False


def test_soft_ok_paths_do_not_close_formal():
    blocked = assess_formal_timing_claim({
        "soft_ok": "blocked_on_host",
        "eng_accepts_soft_ok_formal": True,
        "run_id": "run-w3-should-not-stick",
        "exported_successes": 16,
    })
    assert blocked["outcome"] == "blocked_on_host"
    assert blocked["formal_done"] is False
    assert blocked["soft_ok_closes_formal"] is False
    assert blocked["blocked_on_host_closes_formal"] is False
    assert blocked["eng_accepts_soft_ok_formal"] is True
    assert blocked["live_remeasure_recorded"] is False
    assert blocked["run_id"] is None
    assert blocked["exported_successes"] is None
    bare = assess_formal_timing_claim({"soft_ok": "host_unavailable"})
    assert bare["reason"] == "host_unavailable_requires_probe"
    probed = assess_formal_timing_claim({
        "soft_ok": "host_unavailable",
        "probed_at": "2026-11-03T02:51:00+08:00",
        "target": "windows-docker",
        "probe_result": "connection refused",
    })
    assert probed["outcome"] == "host_unavailable"
    assert probed["probe"]["target"] == "windows-docker"
    assert probed["run_id"] is None
    assert probed["formal_done"] is False
    no_host = assess_formal_timing_claim({"soft_ok": "no_host_requested"})
    assert no_host["outcome"] == "no_host_requested"
    assert no_host["outcome"] != "host_unavailable"
    assert no_host["no_host_requested_is_formal"] is False
    assert no_host["no_host_requested_is_host_unavailable"] is False
    assert assess_formal_timing_claim({"source": "w3-5"})["reason"] == "out_of_scope"


def test_drain_wait_expired_is_recorded_incomplete():
    offline = assess_formal_timing_claim({"outcome": "drain_wait_expired"})
    assert offline["outcome"] == "drain_wait_expired"
    assert offline["live_remeasure_recorded"] is False
    assert offline["measurement_complete"] is False
    live = assess_formal_timing_claim(_live_capture(
        exported_successes=16,
        processing_requests=0,
        drain_wait_expired=True,
        order_trace=_live_trace(("drain_wait_expired",)),
    ))
    assert live["outcome"] == "drain_wait_expired"
    assert live["live_remeasure_recorded"] is True
    assert live["measurement_complete"] is False
    assert live["formal_done"] is False
    assert "not an invented success" in " ".join(live["reasons"])


def test_timing_cli_writes_a_sibling_claim_and_refuses_native_paths(tmp_path):
    capture = tmp_path / "capture.json"
    capture.write_text(json.dumps(_live_capture(token_counts={"input_tokens": 1200})))
    output = tmp_path / "formal-timing-claim.json"
    timing_main(["--capture", str(capture), "--output", str(output)])
    stored = json.loads(output.read_text())
    assert stored["outcome"] == "measured_16_of_16"
    assert stored["token_counts"] == {"input_tokens": 1200}
    assert stored["formal_done"] is False
    assert not (tmp_path / "benchmarks.json").exists()
    native = Path(__file__).resolve().parents[2] / (
        "benchmarks/real_serving_validation_2026_10_28/formal-timing-claim.json"
    )
    try:
        timing_main(["--output", str(native)])
    except SystemExit as exc:
        assert "2026-10-28" in str(exc)
    else:
        raise AssertionError("native report directory accepted a write")
    try:
        timing_main(["--output", str(tmp_path / "benchmarks.json")])
    except SystemExit as exc:
        assert "benchmarks.json" in str(exc)
    else:
        raise AssertionError("benchmarks.json write was accepted")
