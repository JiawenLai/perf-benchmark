from __future__ import annotations

from support import dataset_plugin

from support import configured_benchmark

import json

import pytest

from perf_benchmark.application.composition.assembly import create_run_snapshot
from perf_benchmark.application.preparation.workload_preparer import (
    PreparationIntent,
    WorkloadPreparer,
)
from perf_benchmark.config import (
    ClosedLoopTrialsConfig,
    DatasetConfig,
    BenchmarkCompilation,
    ResultsConfig,
    TargetConfig,
)


def _config(
    tmp_path, *, timeout_s: float = 30, model: str = "configured-model"
) -> BenchmarkCompilation:
    return configured_benchmark(
        target=TargetConfig(
            base_url="http://unused.invalid",
            model=model,
            protocol={
                "kind": "openai-chat",
                "stream": False,
                "timeout_s": timeout_s,
            },
        ),
        dataset=dataset_plugin('openai-messages-dataset', 
            path=tmp_path / "requests.jsonl",
                        work_dir=tmp_path / "work",
        ),
        trials=ClosedLoopTrialsConfig(
            measured_candidates_count=1,
            concurrencies=1,
        ),
        results=ResultsConfig(
            database=tmp_path / "results.db",
            reporters=(),
        ),
    )


def _snapshot(config: BenchmarkCompilation):
    return create_run_snapshot(
        config,
        input_kind=config.dataset.capabilities.input_kinds[0],
    )


def test_dataset_assembly_produces_stable_frozen_run_snapshot(tmp_path) -> None:
    config = _config(tmp_path)

    first = _snapshot(config)
    second = _snapshot(config)

    dataset_manifest = next(item for item in first.plugin_set if item["kind"] == "dataset")
    assert dataset_manifest["plugin"] == "openai-messages-dataset"
    assert dataset_manifest["version"]
    assert first.plugin_graph.plugin("protocol").name == "openai-chat"
    assert first.graph_hash == first.plugin_graph.manifest_hash()
    assert second.graph_hash == first.graph_hash
    assert second.snapshot_hash == first.snapshot_hash
    assert first.manifest == second.manifest

    changed = _snapshot(_config(tmp_path, timeout_s=31))

    assert changed.plugin_graph.plugin("protocol").config["timeout_s"] == 31
    assert changed.graph_hash != first.graph_hash
    assert changed.snapshot_hash != first.snapshot_hash


@pytest.mark.asyncio
async def test_run_retains_snapshot_of_effective_config_and_frozen_graph(tmp_path) -> None:
    source = tmp_path / "requests.jsonl"
    source.write_text(
        json.dumps(
            {
                "id": "request-1",
                "messages": [{"role": "user", "content": "hello"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                "token_name": "user-1",
                "created": "2026-08-18T00:00:00Z",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    config = _config(tmp_path, model="")

    async def resolve_model(*_args):
        return "resolved-model"

    async def diagnostics(_graph, _api_key):
        return {}

    plan = await WorkloadPreparer(
        preflight_model=resolve_model,
        probe_server_diagnostics=diagnostics,
    ).prepare(PreparationIntent(config))
    try:
        assert plan.run_snapshot.plugin_graph is plan.plugin_graph
        assert (
            tuple(plan.run_snapshot.configuration["workload"]["trials"]["concurrencies"])
            == config.workload.trials.concurrencies
        )
        assert plan.run_snapshot.configuration["target"]["model"] == "resolved-model"
    finally:
        plan.release()
