"""Exercise the seven-client matrix CLI with local stand-ins for the engine and clients."""

import io
import json
import sys
from unittest.mock import Mock

import pytest

from benchmarks.real_serving_validation_2026_10_28 import compare as matrix


INFERENCE_URL = "http://inference.example:8000/v1"
METRICS_URL = "https://monitor.example:9000/engine/metrics"


def _matrix_argv(action, tmp_path, options):
    return [
        "compare.py", action, "--engine", "vllm", "--base-url", INFERENCE_URL,
        "--model", "model", "--tokenizer", str(tmp_path), "--inputs", str(tmp_path),
        "--env-root", str(tmp_path), "--output", str(tmp_path / "out"),
        "--cache-policy", "fixed", "--workloads", "random", "--concurrencies", "1",
        "--repetitions", "1", *options,
    ]


@pytest.mark.parametrize(("action", "enabled"), [("run", True), ("run", False), ("preflight", True)])
def test_real_matrix_routes_perf_benchmark_options(tmp_path, monkeypatch, action, enabled):
    options = ["--aisbench-reference", "--prefix-cache-metrics-url", METRICS_URL] if enabled else []
    monkeypatch.setattr(sys, "argv", _matrix_argv(action, tmp_path, options))
    monkeypatch.setattr(matrix, "REPO", tmp_path)
    for directory in (".venv", *(f"{tool}-env" for tool in matrix.TOOLS)):
        binary = tmp_path / directory / "bin/python"
        binary.parent.mkdir(parents=True)
        binary.touch()
    (tmp_path / "manifest.json").write_text(json.dumps({
        "requests_per_case": 16, "max_output_tokens": 128, "workloads": {},
        "tokenizer": {"files": {}},
    }))
    opener = Mock()
    opener.open.return_value = io.BytesIO(b'{"data": [{"id":"model"}]}')
    monkeypatch.setattr(matrix.urllib.request, "build_opener", lambda *handlers: opener)
    identity = dict.fromkeys(("git_commit", "harness_sha256", "uv_lock_sha256",
                              "client_adapters_sha256", "sglang_adapter_sha256"), "test")
    monkeypatch.setattr(matrix, "identity", lambda: identity)
    client = Mock()
    client.wait.return_value = 1
    monkeypatch.setattr(matrix.subprocess, "Popen", Mock(return_value=client))

    matrix.main()

    opener.open.assert_called_once_with(INFERENCE_URL + "/models", timeout=10)
    output = tmp_path / "out"
    if action == "preflight":
        records = [json.loads((output / "preflight.json").read_text())]
    else:
        report = json.loads((output / "report.json").read_text())
        records = [report["conditions"], report["preflight"]]
        assert {case["tool"] for case in report["runs"]} == set(matrix.TOOLS)
        for case in report["runs"]:
            argv = case["argv"]
            assert argv[argv.index("--base-url") + 1] == INFERENCE_URL
            if enabled and case["tool"] == "ours":
                assert "--aisbench-reference" in argv
                assert argv[argv.index("--prefix-cache-metrics-url") + 1] == METRICS_URL
            else:
                assert "--aisbench-reference" not in argv
                assert "--prefix-cache-metrics-url" not in argv
    for record in records:
        assert record["perf_benchmark_aisbench_reference"] is enabled
        assert record["perf_benchmark_prefix_cache_metrics_url"] == (METRICS_URL if enabled else None)


@pytest.mark.parametrize("action", ["run", "preflight"])
def test_real_matrix_rejects_unsafe_metrics_url_before_preflight(tmp_path, monkeypatch, capsys, action):
    options = ["--prefix-cache-metrics-url", "https://monitor.example/metrics?token=private"]
    monkeypatch.setattr(sys, "argv", _matrix_argv(action, tmp_path, options))
    with pytest.raises(SystemExit) as error:
        matrix.main()
    assert error.value.code == 2
    stderr = capsys.readouterr().err
    assert "--prefix-cache-metrics-url" in stderr and "private" not in stderr
    assert not (tmp_path / "out").exists()
