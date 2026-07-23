from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from perf_benchmark.config import AutoTokenizerConfig, DatasetConfig, LocalTokenizerConfig
from perf_benchmark.application.tokenization import resolve_dataset_tokenizer
from perf_benchmark.datasets.tokenization.repository import (
    directory_fingerprint,
    normalize_model_id,
    tokenizer_repository_root,
)


def _dataset(tmp_path: Path, *, tokenizer=None) -> DatasetConfig:
    return DatasetConfig(
        path=tmp_path / "data.jsonl",
        work_dir=tmp_path / "work",
        adapter="mapped-chat",
        recipe="gsm8k",
        tokenizer=tokenizer or AutoTokenizerConfig(),
    )


@pytest.mark.parametrize(
    ("model_id", "normalized"),
    [
        ("deepseek-ai/DeepSeek-V4-Pro", "deepseek-ai-deepseek-v4-pro"),
        ("deepseek-ai/DeepSeek-V4-Flash", "deepseek-ai-deepseek-v4-flash"),
    ],
)
def test_normalize_deepseek_v4_model_ids(model_id: str, normalized: str) -> None:
    assert normalize_model_id(model_id) == normalized


@pytest.mark.parametrize(
    "model_id",
    [
        "deepseek-ai/DeepSeek-V4-Pro",
        "deepseek-ai/DeepSeek-V4-Flash",
        "/models/DeepSeek-V4-Pro-AWQ",
        "/models/DeepSeek-V4-Flash-FP8",
    ],
)
def test_deepseek_v4_pro_and_flash_share_verified_tokenizer(
    tmp_path: Path,
    model_id: str,
) -> None:
    resolved = resolve_dataset_tokenizer(_dataset(tmp_path), model_id)

    assert isinstance(resolved.tokenizer, LocalTokenizerConfig)
    assert resolved.tokenizer.path == tokenizer_repository_root() / "deepseek-v4"
    assert resolved.tokenizer.match_confidence == "verified"
    assert resolved.tokenizer.source_model == "deepseek-ai/DeepSeek-V4-Pro"


def test_default_tokenizer_repository_is_the_project_root_repository() -> None:
    assert tokenizer_repository_root() == Path(__file__).parents[1] / "repository" / "tokenizer"


def test_unknown_model_is_rejected_in_strict_mode(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no bundled tokenizer matches"):
        resolve_dataset_tokenizer(_dataset(tmp_path), "custom/unknown-model")


@pytest.mark.parametrize(
    ("model_id", "directory"),
    [
        ("Qwen/Qwen3.5-27B", "qwen3-5"),
        ("Qwen3.5-35B-A3B", "qwen3-5"),
        ("Qwen3.5-397B-A17B", "qwen3-5"),
        ("ZhipuAI/GLM-5.1", "glm-5"),
        ("ZhipuAI/GLM-5.2", "glm-5"),
        ("moonshotai/Kimi-K2-Instruct", "kimi-k2"),
        ("Kimi-K2-Thinking", "kimi-k2"),
        ("Kimi-K2.5", "kimi-k2-5"),
    ],
)
def test_family_variants_share_verified_tokenizer(
    tmp_path: Path,
    model_id: str,
    directory: str,
) -> None:
    resolved = resolve_dataset_tokenizer(_dataset(tmp_path), model_id)

    assert isinstance(resolved.tokenizer, LocalTokenizerConfig)
    assert resolved.tokenizer.path == tokenizer_repository_root() / directory
    assert resolved.tokenizer.match_confidence == "verified"


def test_explicit_local_tokenizer_takes_precedence(tmp_path: Path) -> None:
    tokenizer_path = tmp_path / "custom-tokenizer"
    tokenizer_path.mkdir()
    (tokenizer_path / "tokenizer.json").write_text("{}", encoding="utf-8")
    dataset = _dataset(
        tmp_path,
        tokenizer=LocalTokenizerConfig(path=tokenizer_path),
    )

    resolved = resolve_dataset_tokenizer(dataset, "custom/unknown-model")

    assert isinstance(resolved.tokenizer, LocalTokenizerConfig)
    assert resolved.tokenizer.path == tokenizer_path
    assert resolved.tokenizer.fingerprint == directory_fingerprint(tokenizer_path)
    assert resolved.tokenizer.match_confidence == "explicit"


def test_unknown_model_warns_and_disables_token_counting(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    dataset = _dataset(tmp_path, tokenizer=AutoTokenizerConfig(on_unmatched="warn"))

    with caplog.at_level(logging.WARNING):
        resolved = resolve_dataset_tokenizer(dataset, "custom/unknown-model")

    assert resolved.tokenizer is None
    assert "token counting disabled" in caplog.text


def test_unverified_qwen36_fallback_is_rejected_in_strict_mode(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unverified"):
        resolve_dataset_tokenizer(_dataset(tmp_path), "Qwen/Qwen3.6-72B")


def test_unverified_qwen36_fallback_requires_warning_mode(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    dataset = _dataset(tmp_path, tokenizer=AutoTokenizerConfig(on_unmatched="warn"))

    with caplog.at_level(logging.WARNING):
        resolved = resolve_dataset_tokenizer(dataset, "Qwen/Qwen3.6-72B")

    assert isinstance(resolved.tokenizer, LocalTokenizerConfig)
    assert resolved.tokenizer.path == tokenizer_repository_root() / "qwen3-5"
    assert resolved.tokenizer.match_confidence == "unverified"
    assert "unverified" in caplog.text


def test_bundled_index_fingerprints_match_directories() -> None:
    root = tokenizer_repository_root()
    payload = json.loads((root / "index.json").read_text(encoding="utf-8"))

    for entry in payload["entries"]:
        assert directory_fingerprint(root / entry["path"]) == entry["fingerprint"]


def test_index_fingerprint_mismatch_is_rejected(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    tokenizer_path = repository / "fake"
    tokenizer_path.mkdir(parents=True)
    (tokenizer_path / "tokenizer.json").write_text("{}", encoding="utf-8")
    (repository / "index.json").write_text(
        json.dumps(
            {
                "entries": [
                    {
                        "id": "fake",
                        "path": "fake",
                        "source_model": "fake/model",
                        "fingerprint": "incorrect",
                        "confidence": "verified",
                        "patterns": ["fake-model"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="fingerprint mismatch"):
        resolve_dataset_tokenizer(_dataset(tmp_path), "fake/model", repository_root=repository)
