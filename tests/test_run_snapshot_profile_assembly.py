from __future__ import annotations

from support import configured_effective_config

import json

import pytest

from perf_benchmark.application.composition.assembly import create_run_snapshot
from perf_benchmark.application.preparation.workload_preparer import PreparationIntent, WorkloadPreparer
from perf_benchmark.config import (
    ClosedLoopTrialsConfig,
    DatasetConfig,
    EffectiveConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.datasets.preparation.routes import resolve_profile_binding
from perf_benchmark.core.diagnostics import sanitize_persisted
from perf_benchmark.core.freeze import copy_value


def _config(tmp_path, *, timeout_s: float = 30) -> EffectiveConfig:
    return configured_effective_config(
        target=TargetConfig(
            base_url="http://unused.invalid",
            model="configured-model",
            protocol={
                "kind": "openai-chat",
                "stream": False,
                "timeout_s": timeout_s,
            },
        ),
        dataset=DatasetConfig(
            path=tmp_path / "requests.jsonl",
            profile="openai-messages",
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


def _snapshot(config: EffectiveConfig):
    profile = resolve_profile_binding(
        config.dataset.profile,
        config.dataset.profile_settings,
    )
    return create_run_snapshot(
        config,
        profile_binding=profile,
        input_kind=profile.definition.capabilities.input_kinds[0],
    )


def test_profile_assembly_produces_stable_frozen_run_snapshot(tmp_path) -> None:
    config = _config(tmp_path)

    first = _snapshot(config)
    second = _snapshot(config)

    assert first.profile is not None
    assert first.profile["name"] == "openai-messages"
    assert first.profile["version"]
    assert first.profile["contract"] == "dataset-profile-v1"
    assert first.profile["settings"] == {}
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
    base = _config(tmp_path)
    config = base.model_copy(
        update={
            "target": base.target.model_copy(update={"model": ""}),
        }
    )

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
        assert copy_value(plan.run_snapshot.configuration, frozen=False) == sanitize_persisted(
            plan.config.model_dump(mode="json")
        )
        assert plan.run_snapshot.configuration["target"]["model"] == "resolved-model"
    finally:
        plan.release()
