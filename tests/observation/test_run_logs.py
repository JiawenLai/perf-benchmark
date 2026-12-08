import gzip
import json
import os
from types import SimpleNamespace

import pytest

from deploy.observation import run_logs as watch
from perf_benchmark.integrations import run_diagnostics as dp


def register(folder, run, target, observer="obs", framework="vllm", registered=1000, replay="0"):
    folder.mkdir(exist_ok=True)
    path = folder / (observer + ".engines.json")
    path.write_text(
        json.dumps(
            [
                {
                    "targets": [target],
                    "labels": {
                        "observer_id": observer,
                        "benchmark_run_id": run,
                        "observer_replay": replay,
                        "benchmark_engine": framework,
                    },
                }
            ]
        )
    )
    os.utime(path, (registered, registered))
    return path


def test_discovery_rejects_replay_wrong_address_and_unscoped_entries(tmp_path):
    run = "run-" + "a" * 32
    register(tmp_path, run, "worker.ns:80")
    register(tmp_path, "run-" + "b" * 32, "worker.ns:80", "second", replay="1")
    register(tmp_path, "run-" + "c" * 32, "worker.other:80", "third")
    (tmp_path / "resource.engines.json").write_text('[{"targets":["worker.ns:80"],"labels":{}}]')
    assert list(watch.match_runs(tmp_path, "worker.ns:80", "vllm")) == [run]
    assert not watch.match_runs(tmp_path, "worker.ns:80", "sglang")


def test_restart_is_an_edge_not_a_permanent_alarm():
    state = {}
    assert watch.changed(state, "worker", "a", 1) is False
    assert watch.changed(state, "worker", "a", 1) is False
    assert watch.changed(state, "worker", "a", 2) is True
    assert watch.changed(state, "worker", "a", 2) is False
    assert watch.changed(state, "worker", "b", 0) is True


def series(name, values, engine="0"):
    return {
        "metric": {"__name__": "vllm:" + name, "engine": engine},
        "values": [[1000 + i * 5, str(v)] for i, v in enumerate(values)],
    }


def test_progress_requires_continuous_demand_and_fresh_complete_samples():
    def status(rows, now):
        return dp.engine_report(rows, now, "vllm", 1)["progress"]

    running = series("num_requests_running", [2] * 25)
    generated = series("generation_tokens_total", [56138] * 25)
    assert status([running, generated], 1121) == "stalled"
    assert status([running, generated], 1140) == "unavailable"
    assert status([running], 1121) == "unavailable"
    assert status([running, generated, running], 1121) == "unavailable"
    assert status([series("num_requests_running", [0] * 25), generated], 1121) == "idle"
    assert status([running, series("generation_tokens_total", range(25))], 1121) == "progress"
    assert status([running, series("generation_tokens_total", [5] * 24 + [0])], 1121) == "reset"
    del generated["values"][4:10]
    assert status([running, generated], 1121) == "unavailable"


def test_short_run_can_display_rates_before_a_stall_can_be_confirmed():
    series_data = [
        series("num_requests_running", [2, 2]),
        series("generation_tokens_total", [7, 7]),
    ]
    report = dp.engine_report(series_data, 1006, "vllm", 1)
    assert report["progress"] == "unavailable"
    assert report["ranks"]["0"]["running"] == 2
    assert report["ranks"]["0"]["tokens_per_second"] == 0
    assert report["ranks"]["0"]["progress"] == "unavailable"


@pytest.mark.parametrize("secret", ["token-abc", "prompt text", "sk-123", "alice@example.org"])
def test_diagnostics_never_copy_arbitrary_text(secret):
    prefix = "2026-12-08T02:38:16.251841974+08:00 "
    line = (
        prefix + "(Worker_DP1_TP3_EP7 pid=1264) ERROR [multiproc_executor.py:1055] "
        "torch.OutOfMemoryError: error code is 507899 Device:7 " + secret
    )
    result = watch.diagnostic(line)
    assert "OutOfMemoryError" in str(result) and "507899" in str(result)
    assert "multiproc_executor.py:1055" in str(result)
    assert secret not in json.dumps(result)
    assert watch.diagnostic(prefix + "Authorization: Bearer " + secret) is None
    frame = watch.diagnostic(prefix + '  File "/private/home/model.py", line 109, in forward')
    assert "model.py:109" in str(frame) and "/private" not in str(frame)
    access = watch.diagnostic(
        prefix + "INFO uri=/v1/chat/completions method=POST "
        'request_id="chatcmpl-1qIogROezF06XZlmxRX36s2R" status_code=503 ' + secret
    )
    assert access["status"] == 503 and secret not in str(access)


def test_log_cursor_handles_overlap_and_duplicate_timestamps(tmp_path):
    stamp = "2026-12-08T02:38:16.251841974+08:00"
    lines = [stamp + " ERROR RuntimeError", stamp + " ERROR EI0012"]
    state = {}
    assert watch.ingest(tmp_path, state, "uid-vllm-0", lines, 10000) == 2
    assert watch.ingest(tmp_path, state, "uid-vllm-0", lines, 10003) == 0
    assert (
        watch.ingest(tmp_path, state, "uid-vllm-0", lines + [stamp + " ERROR EL0004"], 10006) == 1
    )
    assert watch.ingest(tmp_path, state, "uid-vllm-1", lines, 10007) == 2
    records = [json.loads(line) for f in tmp_path.glob("*.gz") for line in gzip.open(f, "rt")]
    assert len(records) == 5
    assert len({r["source"] for r in records}) == 2


def test_cleanup_only_removes_own_expired_or_over_budget_archives(tmp_path):
    for i in [0, 170, 171]:
        (tmp_path / f"diagnostics-{i}.jsonl.gz").write_bytes(b"x" * 10)
    (tmp_path / "unrelated.gz").write_bytes(b"safe")
    watch.prune(tmp_path, 172 * 3600, 15)
    assert {p.name for p in tmp_path.iterdir()} == {"unrelated.gz", "diagnostics-171.jsonl.gz"}


def test_card_coverage_is_per_field_and_fresh():
    series = [
        {"metric": {"__name__": "npu_chip_info_" + key, "id": str(i)}, "values": [[1120, "1"]]}
        for key in (
            "hbm_used_memory",
            "hbm_total_memory",
            "utilization",
            "power",
            "temperature",
            "health_status",
        )
        for i in range(8)
    ]
    assert dp.missing_cards(series, 1121, 8) == {}
    series[7]["values"] = [[1090, "1"]]
    assert dp.missing_cards(series, 1121, 8) == {"hbm_used_memory": [7]}
    series.append(series[0])
    assert dp.missing_cards(series, 1121, 8)["hbm_used_memory"] == [0, 7]


def test_catch_up_previous_once_and_follow_current(tmp_path, monkeypatch):
    calls = []

    def fake(*args):
        calls.append(args)
        return b"2026-12-08T02:38:16.251841974+08:00 ERROR RuntimeError\n"

    monkeypatch.setattr(watch, "kube", fake)
    state = {}
    status = {"name": "vllm", "restartCount": 1, "lastState": {"terminated": {"exitCode": 1}}}
    pod = {
        "metadata": {"name": "worker", "uid": "uid"},
        "spec": {"nodeName": "node"},
        "status": {"containerStatuses": [status]},
    }
    first = watch.pod_logs("ns", pod, tmp_path, state, 10000)
    assert first["rows"] == 2 and first["exit_code"] == 1
    assert not first["changed"]
    assert watch.pod_logs("ns", pod, tmp_path, state, 10001)["rows"] == 0
    assert len(calls) == 3
    assert "--previous" in calls[0] and "--previous" not in calls[-1]
    assert any(arg.startswith("--since-time=") for arg in calls[-1])
    status["restartCount"] = 2
    assert watch.pod_logs("ns", pod, tmp_path, state, 10002)["changed"]


def test_missing_previous_does_not_block_current_or_leak_error(tmp_path, monkeypatch):
    def fake(*args):
        if "--previous" in args:
            raise OSError("private text")
        return b"2026-12-08T02:38:16.251841974+08:00 ERROR RuntimeError\n"

    monkeypatch.setattr(watch, "kube", fake)
    pod = {
        "metadata": {"name": "worker", "uid": "uid"},
        "spec": {"nodeName": "node"},
        "status": {"containerStatuses": [{"name": "router", "restartCount": 1}]},
    }
    result = watch.pod_logs("ns", pod, tmp_path, {}, 10000)
    assert result["rows"] == 1 and result["errors"] == ["previous:OSError"]
    assert "private text" not in str(result)


def test_expired_files_removed_without_storage_pressure(tmp_path):
    assert watch.BUDGET == 20 * 1024**3
    for i in (0, 1):
        (tmp_path / f"diagnostics-{i}.jsonl.gz").write_bytes(b"x")
    watch.prune(tmp_path, 169 * 3600)
    assert [p.name for p in tmp_path.iterdir()] == ["diagnostics-1.jsonl.gz"]


def test_lagging_device_clock_keeps_real_sample_age_visible(monkeypatch):
    class Response:
        headers = {"Date": "Thu, 01 Jan 1970 00:17:54 GMT"}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    monkeypatch.setattr(watch, "urlopen", lambda *a, **kw: Response())
    monkeypatch.setattr(watch.time, "time", lambda: 1120)
    assert watch.clock_offset("http://device/metrics") == -46
    data = [series("generation_tokens_total", range(25)), series("num_requests_running", [1] * 25)]
    for field in dp.CARD_FIELDS:
        data.append(
            {
                "metric": {
                    "__name__": "npu_chip_info_" + field,
                    "id": "0",
                    "instance": "device:8082",
                },
                "values": [[1070, "1"]],
            }
        )
    target = SimpleNamespace(address="worker:80", engine="vllm", dp_size=None)
    host = dict(
        device="device:8082",
        cards=1,
        engines=1,
        signals={},
        collected=1120,
        device_clock_offset_seconds=-46,
    )

    def values():
        return {
            field: value for field, rank, value in dp.observations(data, target, host, 1120, "vllm")
        }

    assert values()["missing_card_fields"] == 0
    assert values()["device_age_seconds"] == 50
    data[-1]["values"] = [[1000, "1"]]
    assert values()["missing_card_fields"] == 1
    host["device"] = "other:80"
    assert values()["missing_card_fields"] == 6


def test_kube_events_are_scoped_deduplicated_and_sanitized(monkeypatch):
    item = {
        "metadata": {"uid": "a"},
        "involvedObject": {"uid": "pod-1"},
        "type": "Warning",
        "count": 1,
        "reason": "BackOff",
        "message": "prompt secret",
        "lastTimestamp": "2026-12-08T02:30:00Z",
    }

    def fake(ns, *args):
        assert "involvedObject.uid=pod-1" in args
        return json.dumps({"items": [item, dict(item, involvedObject={"uid": "other"})]})

    monkeypatch.setattr(watch, "kube", fake)
    state = {}
    events = watch.pod_events("ns", "pod-1", state)
    assert len(events) == 1 and events[0]["reason"] == "BackOff"
    assert "secret" not in str(events)
    assert watch.pod_events("ns", "pod-1", state) == []
    item.update(count=2, reason="privateFreeForm")
    assert watch.pod_events("ns", "pod-1", state)[0]["reason"] == "Other"


def test_equal_timestamps_across_fraction_width_do_not_skip_forward(tmp_path):
    state = {}
    first = "2026-12-08T02:38:16Z ERROR RuntimeError"
    second = "2026-12-08T02:38:16.100Z ERROR RuntimeError"
    assert watch.ingest(tmp_path, state, "vllm", [first], 10000) == 1
    assert watch.ingest(tmp_path, state, "vllm", [first, second], 10001) == 1


def test_preserve_kv_startup_failure_dimensions_without_free_text():
    line = (
        "2026-12-08T10:14:34.811275268+08:00 (EngineCore_DP0 pid=169) ERROR "
        "ValueError: To serve at least one request with the model's max seq len (786432), "
        "(13.95 GiB KV cache is needed, which is larger than the available KV cache memory "
        "(11.08 GiB). Based on the available memory, the estimated maximum model length "
        "is 555555. secret customer request"
    )
    row = watch.diagnostic(line)
    assert row["kv_capacity"] == {
        "max_model_len": 786432,
        "needed_gib": 13.95,
        "available_gib": 11.08,
    }
    assert "customer" not in str(row)


@pytest.mark.parametrize("level", ["DEBUG", "WARNING"])
def test_coordinator_order_is_context_only(tmp_path, level):
    text = (
        "2026-12-07T16:51:00Z " + level + " [coordinator.py:406] "
        "Received stats for out-of-order step (5, 13) from engine 1 (expected > (5, 14))"
    )
    row = watch.diagnostic(text)
    assert row["level"] == level
    assert row["dp_order"] == {
        "wave": 5,
        "step": 13,
        "engine": 1,
        "last_wave": 5,
        "last_step": 14,
        "step_lag": 1,
    }
    earlier = watch.diagnostic(text.replace("(5, 13)", "(4, 99)"))
    assert earlier["dp_order"]["step_lag"] is None
    counters = {}
    state = {}
    for i in range(2):
        watch.ingest(tmp_path, state, "uid-vllm-0", [text], 1000 + i, counters)
    assert counters == {"dp_out_of_order": 1}


@pytest.mark.parametrize(
    "message,kind",
    [
        ("Scheduler hit an exception: Traceback", "scheduler_exception"),
        (
            "Scheduler watchdog timeout (self.watchdog_timeout=60, self.soft=True)",
            "scheduler_watchdog",
        ),
        ("Watchdog caught collective operation timeout: WorkNCCL", "collective_timeout"),
        ("HCCL operation timed out", "collective_timeout"),
        ("ERROR HCCL Timeout: collective operation failed", "collective_timeout"),
        ("ERROR NCCL AllReduce timeout after 600s", "collective_timeout"),
        ("Decode batch, #running-req: 8, #queue-req: 3", "decode_batch"),
        ("Prefill batch, #new-seq: 2, #queue-req: 17", "prefill_batch"),
    ],
)
def test_sglang_signal_with_rank_without_body(message, kind):
    row = watch.diagnostic(
        "2026-12-08T10:14:34Z [2026-12-08 10:14:34 DP1 TP3 EP1] " + message + " secret"
    )
    assert row["signal"] == kind
    assert row["ranks"] == {"dp": 1, "tp": 3, "ep": 1}
    assert "secret" not in str(row)
    if kind == "decode_batch":
        assert row["running"] == 8 and row["waiting"] == 3


def test_startup_and_plain_communication_lines_are_not_faults():
    for s in [
        "INFO Watchdog Scheduler initialized.",
        "INFO HCCL loaded",
        "NCCL timeout configured: 20",
        "INFO HCCL timeout: 1800",
        "INFO NCCL AllReduce timeout is 30",
        "INFO HCCL_TIMEOUT=120",
    ]:
        assert "signal" not in (watch.diagnostic("2026-12-08T10:14:34Z " + s) or {})


def sgl(name, values, dp="0", **extra):
    row = series(name, values)
    row["metric"] = {
        "__name__": "sglang:" + name,
        "dp_rank": dp,
        "tp_rank": "0",
        "pp_rank": "0",
        "instance": "worker:30000",
        **extra,
    }
    return row


@pytest.mark.parametrize("framework", ["sglang", "vllm"])
def test_dp_progress_exposes_single_stuck_engine_even_when_peer_advances(framework):
    make = sgl if framework == "sglang" else series
    rows = []
    for rank in ("0", "1"):
        values = range(25) if rank == "1" else [965] * 25
        if framework == "sglang":
            rows += [
                make("num_running_reqs", [4] * 25, rank),
                make("num_queue_reqs", [2] * 25, rank),
                make("realtime_tokens_total", values, rank, mode="decode"),
                make("realtime_tokens_total", range(25), rank, mode="prefill_compute"),
                make("num_running_reqs", [8] * 25, rank, priority="3"),
            ]
        else:
            rows += [
                make("num_requests_running", [4] * 25, rank),
                make("num_requests_waiting", [2] * 25, rank),
                make("generation_tokens_total", values, rank),
            ]
    report = dp.engine_report(rows, 1121, framework, 2)
    assert report["progress"] == "partial_stall"
    assert report["ranks"]["0"]["progress"] == "stalled"
    assert report["ranks"]["1"]["tokens_per_second"] == pytest.approx(0.2)
    assert report["ranks"]["1"]["waiting"] == 2
    assert report["ranks"]["1"]["running"] == 4
    assert dp.engine_report(rows, 1121, framework, 3)["progress"] == "unavailable"


def test_sglang_absent_decode_counter_and_ambiguous_ranks_are_not_zero():
    rows = [
        sgl("num_running_reqs", [4] * 25),
        sgl("generation_tokens_total", [12] * 25),
        sgl("gen_throughput", [0] * 25),
    ]
    assert dp.engine_report(rows, 1121, "sglang", 1)["progress"] == "unavailable"
    rows.append(sgl("realtime_tokens_total", range(25), mode="decode"))
    rows.append(sgl("num_running_reqs", [6] * 25, tp_rank="1"))
    assert dp.engine_report(rows, 1121, "sglang", 1)["progress"] == "unavailable"
    for row in rows[:-1]:
        del row["metric"]["dp_rank"]
    single = dp.engine_report(rows[:-1], 1121, "sglang", 1)
    assert single["ranks"]["unlabelled"]["progress"] == "progress"
    assert dp.engine_report(rows[:-1], 1121, "sglang", 2)["progress"] == "unavailable"


def test_latency_is_aggregated_from_matching_histogram_deltas_only():
    rows = [
        series("num_requests_running", [1] * 25),
        series("generation_tokens_total", range(25)),
        series("time_to_first_token_seconds_sum", [3 + x * 0.2 for x in range(25)]),
        series("time_to_first_token_seconds_count", [12 + x for x in range(25)]),
        series("inter_token_latency_seconds_sum", [2] * 25),
        series("inter_token_latency_seconds_count", [7] * 25),
    ]
    report = dp.engine_report(rows, 1121, "vllm", 1)
    assert report["ranks"]["0"]["ttft_mean_ms"] == pytest.approx(200)
    assert report["ranks"]["0"]["itl_mean_ms"] is None
    rows[2]["values"][-1][1] = "0"
    assert dp.engine_report(rows, 1121, "vllm", 1)["ranks"]["0"]["ttft_mean_ms"] is None


def test_sglang_custom_container(tmp_path, monkeypatch):
    monkeypatch.setattr(
        watch, "kube", lambda *a: b"2026-12-08T02:38:16Z [DP0 TP0] Scheduler hit an exception\n"
    )
    pod = {
        "metadata": {"name": "worker", "uid": "id"},
        "spec": {"nodeName": "node"},
        "status": {"containerStatuses": [{"name": "sglang", "restartCount": 0}]},
    }
    result = watch.pod_logs("n", pod, tmp_path, {}, 1121, "sglang", "router")
    assert result["signals"] == {"scheduler_exception": 1}


def test_service_latency_without_dp_label_is_not_copied_to_each_rank():
    data = []
    for r in ("0", "1"):
        data += [
            sgl("num_running_reqs", [3] * 25, r),
            sgl("realtime_tokens_total", range(25), r, mode="decode"),
        ]
    for key, scale in (("sum", 0.004), ("count", 1)):
        row = sgl("inter_token_latency_seconds_" + key, [i * scale for i in range(25)])
        del row["metric"]["dp_rank"]
        del row["metric"]["tp_rank"]
        data.append(row)
    report = dp.engine_report(data, 1121, "sglang", 2)
    assert report["service_latency_ms"]["itl"] == pytest.approx(4)
    assert all(r["itl_mean_ms"] is None for r in report["ranks"].values())


def test_mismatched_histogram_labels_do_not_invent_latency():
    rows = [
        series("num_requests_running", [1] * 25),
        series("generation_tokens_total", range(25)),
        series("time_to_first_token_seconds_sum", range(25)),
        series("time_to_first_token_seconds_count", range(25)),
    ]
    rows[2]["metric"]["adapter"] = "other"
    report = dp.engine_report(rows, 1121, "vllm", 1)
    assert report["ranks"]["0"]["ttft_mean_ms"] is None


def test_two_live_runs_do_not_inherit_pre_run_errors_or_earlier_counts(tmp_path, monkeypatch):
    runs = ["run-" + "a" * 12, "run-" + "b" * 32]
    folder = tmp_path / "targets"
    target = SimpleNamespace(address="worker.ns:80", engine="vllm")
    a = register(folder, runs[0], target.address)
    args = SimpleNamespace(
        root=tmp_path,
        target=target.address,
        framework="vllm",
        namespace="ns",
        engine_container="vllm",
        router_container="",
        selector="app=test",
        device=None,
        router_health=None,
        cards=0,
        engines=1,
    )
    logs = [
        "1970-01-01T00:01:00Z ERROR HCCL operation timed out",
        "1970-01-01T00:16:41Z WARNING Received stats for out-of-order step (5, 13) from engine 1 (expected > (5, 14))",
    ]
    pod = {
        "metadata": {"name": "p", "uid": "u"},
        "spec": {"nodeName": "node"},
        "status": {"containerStatuses": [{"name": "vllm", "restartCount": 0}]},
    }

    def kube(ns, *parts):
        if parts[0] == "logs":
            return ("\n".join(logs) + "\n").encode()
        return json.dumps({"items": [pod] if parts[1] == "pods" else []})

    monkeypatch.setattr(watch, "kube", kube)
    monkeypatch.setattr(watch.time, "time", lambda: 1121)
    first = watch.collect(args)
    assert first["runs"][runs[0]]["signals"] == {"dp_out_of_order": 1}
    assert first["runs"][runs[0]]["log_rows"] == 1
    b = register(folder, runs[1], target.address, "obs2", registered=1100)
    logs.append("1970-01-01T00:18:22Z ERROR HCCL operation timed out")
    watch.collect(args)
    watch.collect(args)
    old = dp.host_sample(folder, target, runs[0], "obs", 1122)
    new = dp.host_sample(folder, target, runs[1], "obs2", 1122)
    assert old["signals"] == {"dp_out_of_order": 1, "collective_timeout": 1}
    assert new["signals"] == {"collective_timeout": 1}
    assert not dp.host_sample(folder, target, runs[1], "obs", 1122)
    assert not dp.host_sample(folder, target, runs[0], "obs", 1220)
    rows = [
        json.loads(line)
        for path in (tmp_path / "monitor/diagnostics").glob("*.gz")
        for line in gzip.open(path, "rt")
        if '"source"' in line
    ]
    assert [sorted(row["run_ids"]) for row in rows] == [[], [runs[0]], runs]
    assert rows[1]["dp_order"]["step_lag"] == 1
    a.unlink()
    b.unlink()
    watch.collect(args)
    assert not list(folder.glob("run-logs-*.json"))


def test_sglang_cli_end_to_end_two_ranks_no_router(tmp_path, monkeypatch):
    import sys
    from urllib.parse import parse_qs, urlparse

    run = "run-" + "a" * 32
    target = SimpleNamespace(address="worker:30000", engine="sglang", dp_size=None)
    register(tmp_path / "targets", run, target.address, framework="sglang")
    rows = []
    for rank in ("0", "1"):
        rows.extend(
            [
                sgl("num_running_reqs", [2] * 25, rank),
                sgl("num_queue_reqs", [1] * 25, rank),
                sgl(
                    "realtime_tokens_total",
                    range(25) if rank == "0" else [10] * 25,
                    rank,
                    mode="decode",
                ),
            ]
        )

    def response(url):
        selector = parse_qs(urlparse(url).query)["query"][0]
        assert "sglang:(" in selector and "vllm" not in selector
        assert "realtime_tokens_total" in selector and "npu_chip_info" not in selector
        return {"data": {"result": rows}}

    def kubectl(command, **kwargs):
        if "logs" in command:
            assert command[command.index("-c") + 1] == "inference"
            return (
                b"2026-12-08T02:00:00Z [DP1 TP3] Decode batch, #running-req: 2, #queue-req: 1\n"
                b"2026-12-08T02:00:01Z [DP1 TP3] Scheduler watchdog timeout (self.soft=True) promptSECRET\n"
            )
        if "events" in command:
            return b'{"items":[]}'
        pod = {
            "metadata": {"name": "serve-0", "uid": "pod-1"},
            "spec": {"nodeName": "n1"},
            "status": {"containerStatuses": [{"name": "inference", "restartCount": 0}]},
        }
        return json.dumps({"items": [pod]}).encode()

    monkeypatch.setattr(dp, "read_json", response)
    monkeypatch.setattr(watch.subprocess, "check_output", kubectl)
    monkeypatch.setattr(watch.time, "time", lambda: 1121)
    monkeypatch.setattr(watch.os, "umask", lambda value: None)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_logs.py",
            "--root",
            str(tmp_path),
            "--target",
            target.address,
            "--namespace",
            "ns",
            "--selector",
            "app=test",
            "--framework",
            "sglang",
            "--engines",
            "2",
            "--engine-container",
            "inference",
            "--router-container",
            "",
        ],
    )
    probe = dp.RunDiagnostics(run, "obs", tmp_path / "targets", [target], "http://prom")
    for _ in range(2):
        watch.main()
        probe.refresh()
        metrics = {(key, labels[-1]): value for key, labels, value in probe.snapshot[1]}
        assert metrics["partial_stall", ""] == 1 and metrics["generation_stalled", ""] == 0
        assert metrics["dp_stalled", "0"] == 0 and metrics["dp_stalled", "1"] == 1
        assert metrics["scheduler_watchdog_total", ""] == 1
    with gzip.open(next((tmp_path / "monitor/diagnostics").glob("*.gz")), "rt") as file:
        output = file.read()
    assert "promptSECRET" not in output
    assert output.count('"signal":"scheduler_watchdog"') == 1
