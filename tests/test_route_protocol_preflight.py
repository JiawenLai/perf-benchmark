from __future__ import annotations

from support import dataset_plugin

from support import configured_benchmark

import json

import pytest

from perf_benchmark.application.preparation.workload_preparer import (
    PreparationIntent,
    WorkloadPreparer,
)
from perf_benchmark.application.preparation.canonical_protocol import ProtocolCompatibilityError
from perf_benchmark.config import (
    ClosedLoopTrialsConfig,
    DatasetConfig,
    BenchmarkCompilation,
    LocalTokenizerConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.corpus import InputKind


class ReversibleTokenizer:
    vocab_size = 128
    all_special_ids = ()

    def encode(self, text: str, *, add_special_tokens: bool = False) -> list[int]:
        return [int(value[1:]) for value in text.split() if value]

    def decode(self, values) -> str:
        return " ".join(f"t{value}" for value in values)


def _source(tmp_path):
    source = tmp_path / "source.jsonl"
    source.write_text(
        json.dumps(
            {
                "id": "request-1",
                "messages": [{"role": "user", "content": "t1 t2"}],
                "usage": {"prompt_tokens": 2, "completion_tokens": 1},
                "token_name": "user-1",
                "created": "2026-08-10T00:00:00Z",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    return source


def _config(
    tmp_path,
    *,
    protocol: str,
    model: str = "configured-model",
    explicit_tokenizer: bool = True,
) -> BenchmarkCompilation:
    tokenizer = tmp_path / "tokenizer"
    tokenizer.mkdir()
    (tokenizer / "tokenizer.json").write_text("{}", encoding="utf-8")
    return configured_benchmark(
        target=TargetConfig(
            base_url="http://unused.invalid",
            model=model,
            protocol={"kind": protocol, "stream": False},
        ),
        dataset=dataset_plugin('openai-messages-dataset', 
            path=_source(tmp_path),
                        tokenizer={"path": tokenizer} if explicit_tokenizer else None,
            generation={
                "kind": "text-token-random",
                "input_kind": "embedding",
                "count": 1,
                "input_tokens": {"distribution": "constant", "value": 2},
            },
            work_dir=tmp_path / "work",
            cache_policy="run-scoped",
        ),
        trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=1),
        warmup={"kind": "disabled"},
        results=ResultsConfig(database=tmp_path / "results.db", reporters=()),
    )


@pytest.mark.asyncio
async def test_generated_route_uses_its_output_kind_for_protocol_compatibility(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(
        "perf_benchmark.application.preparation.dataset_preparation._load_tokenizer",
        lambda _config: ReversibleTokenizer(),
    )

    async def unexpected_preflight(*_args, **_kwargs):
        raise AssertionError("an explicit model and tokenizer must avoid target preflight")

    async def probe_server_diagnostics(_graph, _api_key):
        return {}

    plan = await WorkloadPreparer(
        preflight_model=unexpected_preflight,
        probe_server_diagnostics=probe_server_diagnostics,
    ).prepare(PreparationIntent(_config(tmp_path, protocol="openai-embeddings")))
    try:
        assert plan.route.input_kind is InputKind.EMBEDDING
        assert plan.plugin_graph.plugin("protocol").name == "openai-embeddings"
    finally:
        plan.trial_run.release_artifacts()
        plan.scope.release()


@pytest.mark.asyncio
async def test_route_protocol_mismatch_fails_before_target_io_or_trial_creation(
    tmp_path, monkeypatch
) -> None:
    calls = []

    async def unexpected_io(*_args, **_kwargs):
        calls.append("target")
        raise AssertionError("static protocol mismatch must perform zero target I/O")

    def unexpected_acquisition(*_args, **_kwargs):
        calls.append("dataset")
        raise AssertionError("static protocol mismatch must precede Trial preparation")

    monkeypatch.setattr(
        "perf_benchmark.application.preparation.workload_preparer.PreparedDatasetScope.acquire",
        unexpected_acquisition,
    )

    with pytest.raises(
        ProtocolCompatibilityError,
        match="openai-chat.*canonical input kind 'embedding'",
    ):
        await WorkloadPreparer(
            preflight_model=unexpected_io,
            probe_server_diagnostics=unexpected_io,
        ).prepare(PreparationIntent(_config(tmp_path, protocol="openai-chat")))

    assert calls == []


@pytest.mark.asyncio
async def test_missing_model_preflight_precedes_model_dependent_tokenizer_resolution(
    tmp_path, monkeypatch
) -> None:
    tokenizer_models = []
    preflight_calls = []

    def resolve_tokenizer(dataset, model, *, required):
        tokenizer_models.append((model, required))
        return dataset.model_copy(
            update={"tokenizer": LocalTokenizerConfig(path=tmp_path / "tokenizer")}
        )

    async def preflight_model(*_args):
        preflight_calls.append("preflight")
        return "discovered-model"

    monkeypatch.setattr(
        "perf_benchmark.application.preparation.workload_preparer.resolve_dataset_tokenizer",
        resolve_tokenizer,
    )
    monkeypatch.setattr(
        "perf_benchmark.application.preparation.dataset_preparation._load_tokenizer",
        lambda _config: ReversibleTokenizer(),
    )

    async def probe_server_diagnostics(_graph, _api_key):
        return {}

    plan = await WorkloadPreparer(
        preflight_model=preflight_model,
        probe_server_diagnostics=probe_server_diagnostics,
    ).prepare(
        PreparationIntent(
            _config(
                tmp_path,
                protocol="openai-embeddings",
                model="",
                explicit_tokenizer=False,
            )
        )
    )
    try:
        assert preflight_calls == ["preflight"]
        assert tokenizer_models == [("discovered-model", True)]
        assert plan.config.target.model == "discovered-model"
    finally:
        plan.trial_run.release_artifacts()
        plan.scope.release()


@pytest.mark.asyncio
async def test_failed_preflight_creates_no_dataset_scope_or_trial_artifacts(
    tmp_path, monkeypatch
) -> None:
    created = []

    def unexpected_scope(*_args, **_kwargs):
        created.append("dataset-scope")
        raise AssertionError("preflight failure must precede benchmark preparation")

    def unexpected_trial(*_args, **_kwargs):
        created.append("trial")
        raise AssertionError("preflight failure must not create requests or attempts")

    async def failed_preflight(*_args, **_kwargs):
        created.append("preflight")
        raise RuntimeError("target unavailable")

    monkeypatch.setattr(
        "perf_benchmark.application.preparation.workload_preparer.PreparedDatasetScope.acquire",
        unexpected_scope,
    )
    monkeypatch.setattr(
        "perf_benchmark.application.preparation.workload_preparer.prepare_trial_run",
        unexpected_trial,
    )

    with pytest.raises(RuntimeError, match="target unavailable"):
        await WorkloadPreparer(
            preflight_model=failed_preflight,
            probe_server_diagnostics=failed_preflight,
        ).prepare(PreparationIntent(_config(tmp_path, protocol="openai-embeddings", model="")))

    assert created == ["preflight"]
