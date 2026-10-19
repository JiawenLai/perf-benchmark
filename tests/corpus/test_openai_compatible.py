"""Opt-in real service checks. These are never replaced with mock observations."""

import json
import os
from pathlib import Path

import pytest
import yaml

from perf_benchmark.corpus.compare import compare_performance, validate_service_lengths
from perf_benchmark.corpus.service import execute
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader

from .test_workloads import benchmark_config, produce, tools_history


@pytest.mark.real_e2e
@pytest.mark.skipif(os.getenv("PERF_BENCHMARK_REAL_E2E") != "1", reason="real service checks are opt-in")
async def test_openai_tools_and_paired_fixture_comparison(tmp_path):
    keys = ("URL", "MODEL", "TOKENIZER", "DEPLOYMENT", "CACHE_STATE")
    values = {key: os.getenv("PERF_BENCHMARK_OPENAI_" + key) for key in keys}
    missing = ["PERF_BENCHMARK_OPENAI_" + key for key in keys[:3] if not values[key]]
    if missing:
        pytest.fail("real service checks enabled but configuration is missing: " + ", ".join(missing))
    policy = os.getenv("PERF_BENCHMARK_OPENAI_OUTPUT_POLICY", "natural")
    assert policy in {"natural", "fixed"}, "OUTPUT_POLICY must be natural or fixed"
    model = {"path": values["TOKENIZER"], "context_tokens": 16384}
    workload = {"model": model, "mode": "random", "sessions": 2, "seed": 2, "output_policy": policy,
                "lengths": [{"turns": [{"input_tokens": 1024, "output_tokens": 16}, {"input_tokens": 2048, "output_tokens": 32}]}],
                "scenarios": [{"name": "coding", "system": ["Explain the fixed tool result."], **tools_history()}]}
    tools = await produce(tmp_path, workload, "tools")
    async def run_dataset(dataset, path):
        run = await Coordinator().execute(benchmark_config(dataset, path, values["URL"], values["MODEL"]), base_dir=tmp_path)
        assert run.status == "succeeded", "OpenAI-compatible request execution failed; inspect the SQLite result"
        reader = SQLiteResultReader(path)
        records = tuple(reader.iter_turn_records(run.id))
        assert records
        for record in records:
            assert record["status"] == "succeeded"
            usage = record["usage"]
            assert type(usage.get("prompt_tokens")) is int and usage["prompt_tokens"] > 0, "prompt usage unavailable"
            assert type(usage.get("completion_tokens")) is int, "completion usage unavailable"
            assert 0 <= usage["completion_tokens"] <= record["requested_output_tokens"], "max_tokens limit exceeded"
            assert record["measurements"]["request"]["finish_reason"] in {"stop", "length", "tool_calls", "content_filter"}
        lengths = validate_service_lengths(records)
        print(json.dumps({"run": path.stem, "output_policy": policy, "turns": len(records),
                          "fixed_length_validation": lengths,
                          "prompt_length_matches": sum(row["usage"]["prompt_tokens"] == row["estimated_input_tokens"] for row in records)}))
        if policy == "fixed":
            assert lengths["status"] == "passed", lengths
    await run_dataset(tools, tmp_path / "tools.db")
    # Handwritten representative fixture, not a claim about any customer's corpus.
    fixture = Path(__file__).resolve().parents[2] / "examples" / "corpus" / "coding.json"
    config = {"model": model, "baseline": {"output_policy": policy}, "source": {
        "loader": {"plugin": "hf-datasets", "settings": {"dataset": "json", "split": "train", "data_files": str(fixture)}},
        "normalization": {"plugin": "openai-messages", "settings": {"multi_turn": True}},
    }}
    config_path = tmp_path / "stats.yaml"
    config_path.write_text(yaml.safe_dump(config))
    await execute("stats", config_path, tmp_path / "source-profile")
    generated = await produce(tmp_path, {"model": model, "mode": "profile", "sessions": 2, "seed": 42,
                                         "output_policy": policy, "profile": str(tmp_path / "source-profile")}, "profile")
    conditions = {"deployment": values["DEPLOYMENT"], "scheduler": "multi-turn-closed-loop", "max_concurrency": 2,
                  "cache_state": values["CACHE_STATE"], "output_policy": policy}
    verified = bool(values["DEPLOYMENT"] and values["CACHE_STATE"])
    runs = []
    for index, side in enumerate(("real", "generated", "generated", "real", "real", "generated")):
        path = tmp_path / f"{side}-{index}.db"
        dataset = tmp_path / "source-profile" / "baseline" if side == "real" else generated
        await run_dataset(dataset, path)
        runs.append({"side": side, "sqlite": str(path), "conditions": conditions, "conditions_verified": verified})
    report = compare_performance(runs, tmp_path)
    print(json.dumps({"performance_comparison": report}))
    assert all(metric["availability"] == "available" for metric in report["metrics"].values()), report["metrics"]
    if verified:
        assert report["status"] == "reported_without_pass_threshold", report["reasons"]
    else:
        assert report["status"] == "not_comparable"
        assert report["reasons"] == ["deployment/scheduler/max_concurrency/output/cache conditions are unverified"]
