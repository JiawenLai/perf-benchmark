from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from perf_benchmark.application.tokenization import resolve_dataset_tokenizer
from perf_benchmark.config import DatasetConfig, LocalTokenizerConfig
from perf_benchmark.core.errors import AcquisitionAttempt, ResourceAttemptsError
from perf_benchmark.datasets.tokenization.repository import normalize_model_id, tokenizer_repository_root


def _dataset(tmp_path: Path, *, tokenizer=None) -> DatasetConfig:
    return DatasetConfig(
        path=tmp_path / "data.jsonl",
        work_dir=tmp_path / "work",
        profile="gsm8k",
        tokenizer=tokenizer,
    )


def _hub_unavailable(*_args, **_kwargs):
    raise ResourceAttemptsError(
        (
            AcquisitionAttempt("huggingface", "resolve", "unavailable"),
            AcquisitionAttempt("modelscope", "resolve", "unavailable"),
        ),
        resource_kind="tokenizer",
    )


@pytest.mark.parametrize(
    ("model_id", "normalized"),
    [
        ("deepseek-ai/DeepSeek-V4-Pro", "deepseek-ai-deepseek-v4-pro"),
        ("deepseek-ai/DeepSeek-V4-Flash", "deepseek-ai-deepseek-v4-flash"),
    ],
)
def test_normalize_model_ids(model_id: str, normalized: str) -> None:
    assert normalize_model_id(model_id) == normalized


@pytest.mark.parametrize(
    ("model_id", "directory"),
    [
        ("deepseek-ai/DeepSeek-V4-Flash", "deepseek-v4"),
        ("Qwen/Qwen3.5-27B", "qwen3-5"),
        ("ZhipuAI/GLM-5.2", "glm-5"),
        ("moonshotai/Kimi-K2-Instruct", "kimi-k2"),
        ("Kimi-K2.5", "kimi-k2-5"),
    ],
)
def test_hub_failure_falls_back_to_verified_bundled_tokenizer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    model_id: str,
    directory: str,
) -> None:
    monkeypatch.setattr(
        "perf_benchmark.application.tokenization.acquire_tokenizer_artifact",
        _hub_unavailable,
    )

    resolved = resolve_dataset_tokenizer(_dataset(tmp_path), model_id)

    assert isinstance(resolved.tokenizer, LocalTokenizerConfig)
    assert resolved.tokenizer.path == tokenizer_repository_root() / directory
    assert resolved.tokenizer.match_confidence == "verified"
    assert resolved.tokenizer.source_provider == "bundled"


def test_explicit_local_tokenizer_takes_precedence(tmp_path: Path, monkeypatch) -> None:
    tokenizer_path = tmp_path / "custom-tokenizer"
    tokenizer_path.mkdir()
    (tokenizer_path / "tokenizer.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(
        "perf_benchmark.application.tokenization.acquire_tokenizer_artifact",
        lambda *_args: (_ for _ in ()).throw(AssertionError("Hub must not be contacted")),
    )

    resolved = resolve_dataset_tokenizer(
        _dataset(tmp_path, tokenizer=LocalTokenizerConfig(path=tokenizer_path)),
        "custom/unknown-model",
    )

    assert resolved.tokenizer.path == tokenizer_path
    assert resolved.tokenizer.match_confidence == "explicit"
    assert "fingerprint" not in type(resolved.tokenizer).model_fields


def test_hub_resolution_uses_fixed_provider_chain_and_moving_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured = {}
    downloaded = tmp_path / "downloaded"
    downloaded.mkdir()
    (downloaded / "tokenizer.json").write_text("{}", encoding="utf-8")

    def acquire(config, model_id):
        captured.update(
            model_id=model_id,
            revision=config.revision,
            hub_priority=config.hub_priority,
        )
        return SimpleNamespace(
            path=downloaded,
            content_fingerprint="fingerprint",
            resource_id=model_id,
            resolved_revision="abcdef0123456789",
            hub="huggingface",
        )

    monkeypatch.setattr(
        "perf_benchmark.application.tokenization.acquire_tokenizer_artifact", acquire
    )

    resolved = resolve_dataset_tokenizer(_dataset(tmp_path), "moonshotai/Kimi-K3")

    assert captured == {
        "model_id": "moonshotai/Kimi-K3",
        "revision": None,
        "hub_priority": ("huggingface", "modelscope"),
    }
    assert resolved.tokenizer.source_revision == "abcdef0123456789"
    assert resolved.tokenizer.source_provider == "huggingface"


def test_unknown_private_model_requires_explicit_local_path(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="explicit local tokenizer path"):
        resolve_dataset_tokenizer(_dataset(tmp_path), "self-deployed-private-model")


def test_default_tokenizer_repository_is_project_repository() -> None:
    assert tokenizer_repository_root().resolve() == (
        Path(__file__).parents[1] / "repository" / "tokenizer"
    ).resolve()


def test_bundled_index_references_existing_directories() -> None:
    import json

    root = tokenizer_repository_root()
    payload = json.loads((root / "index.json").read_text(encoding="utf-8"))
    for entry in payload["entries"]:
        assert (root / entry["path"]).is_dir()
        assert "fingerprint" not in entry


@pytest.mark.parametrize(
    "legacy_tokenizer",
    [
        {"kind": "auto"},
        {"path": "tokenizer", "kind": "local"},
        {"path": "tokenizer", "hub_priority": ["modelscope"]},
        {"path": "tokenizer", "revision": "main"},
        {"path": "tokenizer", "resource_mode": "local-only"},
        {"path": "tokenizer", "local_only": True},
        {"path": "tokenizer", "provider": "huggingface"},
        {"path": "tokenizer", "fingerprint": "retired"},
    ],
)
def test_legacy_tokenizer_controls_are_rejected(
    tmp_path: Path, legacy_tokenizer: dict[str, object]
) -> None:
    with pytest.raises(ValidationError):
        _dataset(tmp_path, tokenizer=legacy_tokenizer)
