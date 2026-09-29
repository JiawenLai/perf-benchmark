import asyncio
import json
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

from benchmarks.external_load import (
    LOCUST_SCRIPT, jmeter_plan, jmeter_summary, main, managed_process, request_bytes,
)


def test_body_uses_benchmark_payload_and_protocol_parameters():
    body = asyncio.run(request_bytes(4096, 4))
    value = json.loads(body)
    from benchmarks.client_saturation import payload_bytes
    assert value["messages"] == json.loads(payload_bytes(4096))["messages"]
    assert value["model"] == "benchmark"
    assert value["stream"] is True
    assert value["max_tokens"] == 4
    assert value["stream_options"] == {"include_usage": True}
    assert len(body) == 4185


def test_jmeter_plan_preserves_exact_body_and_bounded_run(tmp_path):
    body = b'{"messages":[{"content":"<x>&"}]}'
    tree = ET.fromstring(jmeter_plan(body, 1000, 25, "http://127.0.0.1:9876", tmp_path, 5, b"data: [DONE]\n\n"))
    props = {node.get("name"): node.text for node in tree.iter("stringProp")}
    assert props["Argument.value"].encode() == body
    assert props["ThreadGroup.num_threads"] == "1000"
    assert props["ThreadGroup.duration"] == "25"
    assert props["HTTPSampler.port"] == "9876"
    assert props["HTTPSampler.response_timeout"] == "10000"
    compile(LOCUST_SCRIPT, "locust_probe.py", "exec")


def test_jmeter_summary_clips_window_and_keeps_failures(tmp_path):
    csv = tmp_path / "samples.csv"
    csv.write_text("timeStamp,elapsed,success\n900,200,true\n1100,100,false\n1900,200,true\n")
    result = jmeter_summary(csv, 1000, 2000)
    assert result["completed"] == 2
    assert result["failed"] == 1
    assert result["completed_rps"] == 2
    assert result["http_time_weighted_concurrency"] == .3
    assert result["http_elapsed_p99_ms"] == 200


def test_missing_dependency_retains_request_and_failure(tmp_path):
    output = tmp_path / "run"
    assert main(["--tool", "locust", "--output", str(output),
                 "--locust-python", str(tmp_path / "absent-python")]) == 1
    record = json.loads((output / "result.json").read_text())
    assert record["diagnostic_only"]
    assert record["formal_qualification_claim"] is False
    assert "FileNotFoundError" in record["fatal"]
    assert (output / "request.json").is_file()
    with pytest.raises(FileExistsError):
        main(["--tool", "locust", "--output", str(output)])


def test_process_timeout_reaps_child(tmp_path):
    with pytest.raises(subprocess.TimeoutExpired):
        with managed_process([sys.executable, "-c", "import time; time.sleep(60)"],
                             tmp_path / "stderr", stdout=subprocess.DEVNULL) as process:
            process.wait(timeout=.05)
    assert process.poll() is not None


@pytest.mark.parametrize("value", ["0", "-1"])
def test_invalid_load_rejected_before_output(tmp_path, value):
    output = tmp_path / "absent"
    with pytest.raises(SystemExit):
        main(["--tool", "locust", "--output", str(output), "--concurrency", value])
    assert not output.exists()


def test_resources_window_excludes_startup_and_reports_missing_and_boundary_lag():
    from benchmarks.external_load import summarize_resources
    def sample(at, cpu, rss, errors=()):
        return {"at_ns": at, "cpu_by_process": cpu, "rss_bytes": rss,
                "errors": errors, "lag_ns": 2, "collection_ns": 1}
    result = summarize_resources([
        sample(90, {"shell": 10, "java": 100}, 9000),
        sample(102, {"shell": 10, "java": 101}, 1000),
        sample(150, {"shell": 10.1, "java": 103}, 1500),
        sample(202, {"java": 104, "new": .5}, 1400, ["shell missing"]),
        sample(250, {"java": 999}, 9999),
    ], {"start": 100, "end": 200})
    assert result["cpu_seconds"] == pytest.approx(3.1)
    assert result["sampled_tree_rss_peak_bytes"] == 1500
    assert result["samples"] == 3
    assert result["start_lag_ns"] == 2
    assert result["end_lag_ns"] == 2
    assert result["missing_process_observations"] == 1
    assert result["new_process_initial_cpu_excluded_seconds"] == .5


def test_resource_missing_window_is_explicit():
    from benchmarks.external_load import summarize_resources
    result = summarize_resources([], {"start": 0, "end": 0})
    assert result["cpu_seconds"] is None
    assert result["sampled_tree_rss_peak_bytes"] is None
