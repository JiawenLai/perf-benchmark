import csv
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import importlib.util
from pathlib import Path
import threading
import subprocess
import sys

import pytest

from perf_benchmark.app.nsight import REPORTS, main, records, summarize


@pytest.fixture
def capture(tmp_path):
    meta = {
        "schema": "nsight-systems-summary-v2", "status": "completed",
        "nsys_version": "NVIDIA Nsight Systems version fixture",
        "diagnostic_id": "diagnostic-1", "benchmark_run_id": "run-1", "diagnostic_run_id": "run-diagnostic",
        "host": "gpu-node-1", "gpu_uuids": ["GPU-fixture"],
        "mode": "diagnostic", "association": "run-host-time-window",
        "started_unix_ns": 100, "finished_unix_ns": 200,
        "requested_delay_seconds": 0, "requested_duration_seconds": 30,
        "reports": {report: "available" for report in REPORTS},
        "untrusted_extra": "must not be exported",
    }
    (tmp_path / "capture.json").write_text(json.dumps(meta))
    for report, (name, count) in REPORTS.items():
        with (tmp_path / f"summary_{report}.csv").open("w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow([name, count, "Total Time (ns)"])
            writer.writerow(["kernel<one, two>", "2", "1500000"])
            writer.writerow(["small", "1", "500000"])
    return tmp_path, meta


def test_summary_preserves_units_counts_and_excludes_untrusted_metadata(capture):
    directory, meta = capture
    entries = records(directory, meta["nsys_version"], "https://reports.example/report.nsys-rep")
    assert len(entries) == 9
    assert entries[0]["total_ns"] == "2000000"
    assert entries[0]["count"] == 3
    assert entries[1]["share_percent"] == 75
    assert entries[1]["name"] == "kernel<one, two>"
    assert all("untrusted_extra" not in row for row in entries)
    assert all(row["association"] == "run-host-time-window" for row in entries)


def test_top_limit_does_not_change_full_denominator(tmp_path):
    path = tmp_path / "summary.csv"
    path.write_text("Name,Instances,Total Time (ns)\n" + "".join(
        f"kernel-{i},1,{i}\n" for i in range(1, 31)))
    result = summarize(path, "cuda_gpu_kern_sum")
    assert len(result["top"]) == 20
    assert result["total_ns"] == "465"
    assert result["top"][0]["total_ns"] == "30"
    assert result["count"] == 30


@pytest.mark.parametrize("content", [
    "Name,Instances,Total Time (ms)\nkernel,1,2\n",
    "Name,Instances,Total Time (ns)\nkernel,1,NaN\n",
    "Name,Instances,Total Time (ns)\nkernel,1,-1\n",
    "Name,Instances,Total Time (ns)\nkernel,1.5,2\n",
    "Name,Instances,Total Time (ns)\nkernel,1,Infinity\n",
    "Name,Instances,Total Time (ns)\nkernel,1,1e999999\n",
])
def test_unknown_units_and_invalid_numbers_fail(tmp_path, content):
    path = tmp_path / "bad.csv"
    path.write_text(content)
    with pytest.raises(ValueError):
        summarize(path, "cuda_gpu_kern_sum")


def test_version_failed_capture_and_missing_report_are_rejected(capture):
    directory, meta = capture
    with pytest.raises(ValueError, match="version"):
        records(directory, "different", "https://reports.example/report.nsys-rep")
    meta["status"] = "failed"
    (directory / "capture.json").write_text(json.dumps(meta))
    with pytest.raises(ValueError, match="completed"):
        records(directory, meta["nsys_version"], "https://reports.example/report.nsys-rep")
    meta["status"] = "completed"
    (directory / "capture.json").write_text(json.dumps(meta))
    (directory / "summary_cuda_api_sum.csv").unlink()
    with pytest.raises(FileNotFoundError):
        records(directory, meta["nsys_version"], "https://reports.example/report.nsys-rep")


def test_empty_report_is_unavailable(tmp_path):
    path = tmp_path / "empty.csv"
    path.write_text("Name,Instances,Total Time (ns)\n")
    result = summarize(path, "cuda_gpu_kern_sum")
    assert result["availability"] == "unavailable"
    assert result["reason"] == "no_records"
    assert result["top"] == []


def test_explicit_not_emitted_report_remains_unavailable(capture):
    directory, meta = capture
    report = "cuda_gpu_mem_time_sum"
    meta["reports"][report] = "report_not_emitted"
    (directory / "capture.json").write_text(json.dumps(meta))
    (directory / f"summary_{report}.csv").unlink()
    entries = records(directory, meta["nsys_version"], "https://reports.example/report.nsys-rep")
    missing = next(row for row in entries if row["report"] == report)
    assert missing["availability"] == "unavailable"
    assert "total_ns" not in missing


def capture_module():
    path = Path(__file__).resolve().parents[2] / "deploy/gpu/capture.py"
    spec = importlib.util.spec_from_file_location("nsight_capture", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_capture_failure_preserves_failed_manifest(tmp_path, monkeypatch):
    module = capture_module()
    monkeypatch.setenv("BENCHMARK_RUN_ID", "run-1")
    monkeypatch.setenv("DIAGNOSTIC_HOST", "gpu-1")
    monkeypatch.setattr(module, "Path", lambda _: tmp_path)
    monkeypatch.setattr(module.subprocess, "check_output", lambda command, **kw:
                        "Nsight fixture" if command[0] == "nsys" else "GPU-1\n")

    def fail(command, timeout):
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(module, "run", fail)
    with pytest.raises(subprocess.CalledProcessError):
        module.capture(["inference"])
    meta = json.loads(next(tmp_path.glob("*/capture.json")).read_text())
    assert meta["status"] == "failed"
    assert meta["finished_unix_ns"] >= meta["started_unix_ns"]
    assert meta["reports"] == {}


def test_capture_command_timeout_is_bounded():
    module = capture_module()
    with pytest.raises(subprocess.TimeoutExpired):
        module.run([sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.1)


def test_import_to_http_receiver_uses_import_time_and_low_cardinality_labels(capture):
    directory, meta = capture
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(204)
            self.end_headers()

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        assert main([str(directory), "--nsys-version", meta["nsys_version"],
                     "--artifact-url", "https://reports.example/report.nsys-rep",
                     "--loki-endpoint", f"http://127.0.0.1:{server.server_port}/loki/api/v1/push"]) == 0
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
    stream = received[0]["streams"][0]
    assert stream["stream"] == {"service_name": "perf-nsight", "mode": "diagnostic"}
    timestamp, line = stream["values"][0]
    assert int(timestamp) > meta["finished_unix_ns"]
    assert json.loads(line)["started_unix_ns"] == 100
    assert len(stream["values"]) == 9


def test_dcgm_basic_telemetry_does_not_collect_profiling_counters():
    path = Path(__file__).resolve().parents[2] / "deploy/gpu/dcgm-counters.csv"
    counters = {line.split(",", 1)[0] for line in path.read_text().splitlines()
                if line and not line.startswith("#")}
    assert not any(name.startswith("DCGM_FI_PROF_") for name in counters)
    assert "DCGM_FI_DEV_GPU_UTIL" in counters
