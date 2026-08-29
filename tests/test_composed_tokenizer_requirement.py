from __future__ import annotations

from support import configured_effective_config

from pathlib import Path

import pytest

from perf_benchmark.application.preparation.tokenization import (
    derive_tokenizer_requirement,
    resolve_dataset_tokenizer,
)
from perf_benchmark.application.preparation.dataset_preparation import preparation_config
from perf_benchmark.application.run.benchmark import TrialApplicationResult, run_benchmark
from perf_benchmark.config import (
    DatasetConfig,
    ClosedLoopTrialsConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.datasets.selection_config import SelectionConfigModel
from perf_benchmark.datasets.preparation.configuration import (
    derive_preparation_intent,
)
from perf_benchmark.datasets.preparation.routes import (
    resolve_preparation_route,
    resolve_profile_binding,
)
from perf_benchmark.core.errors import AcquisitionAttempt, ResourceAttemptsError
from perf_benchmark.resources.artifacts import RuntimeArtifactReceipt


def _dataset(tmp_path: Path, *, normalizer: str = "gsm8k", tokenizer=None, generation=None):
    source_free = generation and generation["kind"] == "tokenizer-random"
    return DatasetConfig(
        path=None if source_free else tmp_path / "data.jsonl",
        profile=None if source_free else normalizer,
        tokenizer=tokenizer,
        generation=generation,
        work_dir=tmp_path / "work",
    )


def test_unused_tokenizer_is_not_validated_or_opened(tmp_path: Path) -> None:
    missing = tmp_path / "missing-tokenizer"
    dataset = _dataset(
        tmp_path,
        normalizer="openai-messages",
        tokenizer={"path": missing},
    )

    resolved = resolve_dataset_tokenizer(dataset, "private-model", required=False)

    assert resolved.tokenizer is None
    assert not missing.exists()


def test_required_tokenizer_without_locator_infers_target_model_and_tries_hub(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tokenizer = tmp_path / "downloaded-tokenizer"
    tokenizer.mkdir()
    (tokenizer / "tokenizer.json").write_text("{}", encoding="utf-8")
    calls = []

    def acquire(config, model_id):
        calls.append((model_id, config.revision))
        return RuntimeArtifactReceipt(
            kind="tokenizer",
            resource_id=model_id,
            hub="huggingface",
            requested_revision="default",
            resolved_revision="abcdef0123456789",
            content_fingerprint="fingerprint",
            path=tokenizer,
        )

    monkeypatch.setattr(
        "perf_benchmark.application.preparation.tokenization.acquire_tokenizer_artifact",
        acquire,
    )

    resolved = resolve_dataset_tokenizer(
        _dataset(tmp_path, tokenizer=None),
        "moonshotai/Kimi-K3",
        required=True,
    )

    assert calls == [("moonshotai/Kimi-K3", None)]
    assert resolved.tokenizer.path == tokenizer
    assert resolved.tokenizer.source_model == "moonshotai/Kimi-K3"
    assert resolved.tokenizer.source_revision == "abcdef0123456789"
    assert resolved.tokenizer.source_provider == "huggingface"
    assert resolved.tokenizer.backend_version


def test_hub_failure_falls_back_to_exact_verified_bundled_tokenizer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "perf_benchmark.application.preparation.tokenization.acquire_tokenizer_artifact",
        lambda *_args: (_ for _ in ()).throw(
            ResourceAttemptsError(
                (
                    AcquisitionAttempt("huggingface", "resolve", "unavailable"),
                    AcquisitionAttempt("modelscope", "resolve", "unavailable"),
                ),
                resource_kind="tokenizer",
            )
        ),
    )

    resolved = resolve_dataset_tokenizer(
        _dataset(tmp_path, tokenizer=None),
        "deepseek-ai/DeepSeek-V4-Flash",
        required=True,
    )

    assert resolved.tokenizer.match_confidence == "verified"
    assert resolved.tokenizer.source_model == "deepseek-ai/DeepSeek-V4-Pro"
    assert resolved.tokenizer.source_provider == "bundled"


def test_unmatched_private_model_requires_explicit_local_tokenizer_path(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValueError, match="explicit local tokenizer path"):
        resolve_dataset_tokenizer(
            _dataset(tmp_path, tokenizer=None),
            "self-deployed-private-model",
            required=True,
        )


def test_requirement_is_derived_from_composed_plugin_capabilities(tmp_path: Path) -> None:
    def requirement(dataset, selection):
        binding = (
            None
            if dataset.profile is None
            else resolve_profile_binding(dataset.profile, dataset.profile_settings)
        )
        route = resolve_preparation_route(
            derive_preparation_intent(preparation_config(dataset, object())),
            profile_binding=binding,
        )
        return derive_tokenizer_requirement(route)

    unused = requirement(
        _dataset(tmp_path, normalizer="openai-messages"), SelectionConfigModel()
    )
    exact_lengths = requirement(
        _dataset(tmp_path, normalizer="gsm8k"),
        SelectionConfigModel(minimum_input_tokens=1),
    )
    explicit = requirement(
        _dataset(tmp_path, tokenizer={"path": tmp_path / "tokenizer"}),
        SelectionConfigModel(),
    )
    generated = requirement(
        _dataset(
            tmp_path,
            normalizer="openai-messages",
            generation={
                "kind": "tokenizer-random",
                "input_kind": "chat",
                "count": 1,
                    "input_tokens": {"distribution": "constant", "value": 8},
                    "requested_output_tokens": {"distribution": "constant", "value": 8},
            },
        ),
        SelectionConfigModel(),
    )

    assert unused.required is False
    assert exact_lengths.required is False
    assert exact_lengths.reasons == ()
    assert explicit.reasons == ("explicit-tokenizer",)
    assert generated.required is True
    assert generated.reasons == ("token-generation",)


@pytest.mark.asyncio
async def test_application_does_not_touch_explicit_tokenizer_when_composition_does_not_need_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "requests.jsonl"
    source.write_text(
        '{"id":"one","messages":[{"role":"user","content":"hi"}],'
        '"usage":{"prompt_tokens":1,"completion_tokens":1},'
        '"token_name":"user","created":"2026-01-01T00:00:00Z"}\n',
        encoding="utf-8",
    )
    missing = tmp_path / "missing-tokenizer"

    class FakeClient:
        async def close(self) -> None:
            pass

    async def fake_trial(_self, plan, _selection):
        return TrialApplicationResult(plan.trial_id, None)

    async def preflight(*_args, **_kwargs):
        return "private-model"

    monkeypatch.setattr("perf_benchmark.application.run.benchmark.preflight_model", preflight)
    monkeypatch.setattr(
        "perf_benchmark.plugins.host.contracts.ProtocolProvider.build_client",
        lambda *_args, **_kwargs: FakeClient(),
    )
    monkeypatch.setattr(
        "perf_benchmark.application.execution.phase_execution.TrialPhaseExecutor.execute",
        fake_trial,
    )

    await run_benchmark(
        configured_effective_config(
            target=TargetConfig(base_url="http://localhost", model="private-model"),
            dataset=DatasetConfig(
                path=source,
                profile="openai-messages",
                tokenizer={"path": missing},
                work_dir=tmp_path / "work",
            ),
            trials=ClosedLoopTrialsConfig(
                concurrencies=1,
                measured_candidates_count=1,
            ),
            warmup={"kind": "disabled"},
            results=ResultsConfig(database=tmp_path / "results.db", reporters=()),
        )
    )

    assert not missing.exists()
