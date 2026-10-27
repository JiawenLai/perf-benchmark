"""Opt-in vLLM/SGLang acceptance using an explicitly supplied deployment Run YAML."""
import os
from pathlib import Path

import pytest

from perf_benchmark.app.config import load_config
from perf_benchmark.app.main import execute_config
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader


@pytest.mark.real_e2e
@pytest.mark.skipif(
    os.getenv("PERF_BENCHMARK_REAL_E2E") != "1" or not os.getenv("PERF_BENCHMARK_SERVING_E2E_CONFIG"),
    reason="requires an explicit vLLM/SGLang Run YAML and PERF_BENCHMARK_REAL_E2E=1",
)
async def test_real_serving_run_preserves_preparation_and_committed_facts(tmp_path):
    config, base = load_config(Path(os.environ["PERF_BENCHMARK_SERVING_E2E_CONFIG"]))
    preparation = config.get("application", {}).get("preparation", {})
    assert preparation.get("adapter") in {"vllm", "sglang"}
    assert preparation.get("exclusive") is True
    cache_isolation = config["pipeline"]["executor"]["settings"].get("cache_isolation")
    assert cache_isolation in {"salt", "first_turn_prefix"}
    config["pipeline"]["saver"] = {"plugin": "sqlite", "settings": {"path": str(tmp_path / "serving.sqlite")}}
    for binding in config["pipeline"].get("exporter", {}).get("plugins", []):
        if binding.get("plugin") == "html":
            binding.setdefault("settings", {})["output"] = str(tmp_path / "serving.html")
    run = await execute_config(config, base)
    reader = SQLiteResultReader(Path(run.artifacts["database"]))
    assert run.status in {"succeeded", "failed"}  # Request/SLO failures remain measured results.
    trials = reader.trials(run.id)
    assert trials and all(trial["execution_status"] == "succeeded" for trial in trials)
    assert all(trial["metadata"]["preparation"]["cache_state"] == f"{cache_isolation}_sent_backend_unverified" for trial in trials)
    total = reader.summary(run.id)["turn_count"]
    assert total > 0
    offset, succeeded = 0, 0
    while offset < total:
        page = reader.request_page(run.id, offset=offset, limit=100)
        assert page["total"] == total and page["items"]
        succeeded += sum(turn["status"] == "succeeded" for turn in page["items"])
        offset += len(page["items"])
    assert offset == total and succeeded > 0
