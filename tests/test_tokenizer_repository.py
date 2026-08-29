from __future__ import annotations

from support import dataset_plugin

from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
from tokenizers import Tokenizer
from tokenizers.models import WordLevel
from tokenizers.pre_tokenizers import Whitespace

from perf_benchmark.application.preparation.tokenization import (
    load_resolved_token_counter,
    resolve_dataset_tokenizer,
)
from perf_benchmark.config import DatasetConfig, LocalTokenizerConfig
from perf_benchmark.core.errors import AcquisitionAttempt, ResourceAttemptsError
from perf_benchmark.datasets.tokenization.repository import (
    normalize_model_id,
    tokenizer_repository_root,
)
from perf_benchmark.resources.tokenizers import acquire_tokenizer_artifact


def _dataset(tmp_path: Path, *, tokenizer=None) -> DatasetConfig:
    return dataset_plugin('gsm8k-dataset',
        path=tmp_path / "data.jsonl",
        work_dir=tmp_path / "work",
        tokenizer=tokenizer,
    ).provider.config


def _tokenizer_file(directory: Path) -> Path:
    directory.mkdir(parents=True)
    tokenizer = Tokenizer(WordLevel({"[UNK]": 0, "hello": 1, "world": 2}, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = Whitespace()
    path = directory / "tokenizer.json"
    tokenizer.save(str(path))
    return path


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
    ],
)
def test_hub_failure_falls_back_to_verified_bundled_tokenizer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    model_id: str,
    directory: str,
) -> None:
    monkeypatch.setattr(
        "perf_benchmark.application.preparation.tokenization.acquire_tokenizer_artifact",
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
        "perf_benchmark.application.preparation.tokenization.acquire_tokenizer_artifact",
        lambda *_args: (_ for _ in ()).throw(AssertionError("Hub must not be contacted")),
    )

    resolved = resolve_dataset_tokenizer(
        _dataset(tmp_path, tokenizer=LocalTokenizerConfig(path=tokenizer_path)),
        "custom/unknown-model",
    )

    assert resolved.tokenizer.path == tokenizer_path
    assert resolved.tokenizer.match_confidence == "explicit"
    assert "fingerprint" not in type(resolved.tokenizer).model_fields


def test_explicit_local_tokenizer_json_file_can_be_loaded(tmp_path: Path) -> None:
    tokenizer_file = _tokenizer_file(tmp_path / "tokenizer")

    resolved = resolve_dataset_tokenizer(
        _dataset(tmp_path, tokenizer=LocalTokenizerConfig(path=tokenizer_file)),
        "custom/unknown-model",
    )
    counter = load_resolved_token_counter(resolved)

    assert resolved.tokenizer.path == tokenizer_file
    assert counter.count("hello world") == 2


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
        "perf_benchmark.application.preparation.tokenization.acquire_tokenizer_artifact", acquire
    )

    resolved = resolve_dataset_tokenizer(_dataset(tmp_path), "moonshotai/Kimi-K3")

    assert captured == {
        "model_id": "moonshotai/Kimi-K3",
        "revision": None,
        "hub_priority": ("huggingface", "modelscope"),
    }
    assert resolved.tokenizer.source_revision == "abcdef0123456789"
    assert resolved.tokenizer.source_provider == "huggingface"


def test_hub_downloaded_tokenizer_can_be_loaded(tmp_path: Path, monkeypatch) -> None:
    downloaded = tmp_path / "downloaded"
    _tokenizer_file(downloaded)

    monkeypatch.setattr(
        "perf_benchmark.application.preparation.tokenization.acquire_tokenizer_artifact",
        lambda _config, model_id: SimpleNamespace(
            path=downloaded,
            resource_id=model_id,
            resolved_revision="abcdef0123456789",
            hub="huggingface",
        ),
    )

    resolved = resolve_dataset_tokenizer(_dataset(tmp_path), "org/remote-model")
    counter = load_resolved_token_counter(resolved)

    assert counter.count("hello world") == 2
    assert resolved.tokenizer.source_provider == "huggingface"
    assert resolved.tokenizer.source_revision == "abcdef0123456789"


def test_hub_download_without_tokenizer_json_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class HfApi:
        def model_info(self, **_kwargs):
            return SimpleNamespace(sha="abcdef0123456789", card_data={})

    def snapshot_download(*, local_dir, **_kwargs):
        snapshot = Path(local_dir)
        snapshot.mkdir()
        (snapshot / "tokenizer_config.json").write_text("{}", encoding="utf-8")
        return str(snapshot)

    monkeypatch.setitem(
        sys.modules,
        "huggingface_hub",
        SimpleNamespace(HfApi=HfApi, snapshot_download=snapshot_download),
    )

    with pytest.raises(ResourceAttemptsError) as raised:
        acquire_tokenizer_artifact(
            SimpleNamespace(
                cache_dir=tmp_path / "cache",
                revision="main",
                hub_priority=("huggingface",),
            ),
            "org/incomplete-tokenizer",
        )

    assert [(attempt.hub, attempt.stage) for attempt in raised.value.attempts] == [
        ("huggingface", "content-verify")
    ]


def test_huggingface_download_materializes_a_clean_tokenizer_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class HfApi:
        def model_info(self, **_kwargs):
            return SimpleNamespace(sha="abcdef0123456789", card_data={})

    def snapshot_download(*, local_dir, **_kwargs):
        snapshot = Path(local_dir)
        _tokenizer_file(snapshot)
        metadata = snapshot / ".cache" / "huggingface"
        metadata.mkdir(parents=True)
        (metadata / "download-state").write_text("internal", encoding="utf-8")
        return str(snapshot)

    monkeypatch.setitem(
        sys.modules,
        "huggingface_hub",
        SimpleNamespace(HfApi=HfApi, snapshot_download=snapshot_download),
    )

    receipt = acquire_tokenizer_artifact(
        SimpleNamespace(
            cache_dir=tmp_path / "cache",
            revision="main",
            hub_priority=("huggingface",),
        ),
        "org/standard-tokenizer",
    )

    assert Tokenizer.from_file(str(receipt.path / "tokenizer.json")).encode("hello").ids == [1]
    assert not (receipt.path / ".cache").exists()


def test_unknown_private_model_requires_explicit_local_path(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="explicit local tokenizer path"):
        resolve_dataset_tokenizer(_dataset(tmp_path), "self-deployed-private-model")


def test_default_tokenizer_repository_is_project_repository() -> None:
    assert (
        tokenizer_repository_root().resolve()
        == (Path(__file__).parents[1] / "repository" / "tokenizer").resolve()
    )


def test_bundled_index_references_existing_directories() -> None:
    import json

    root = tokenizer_repository_root()
    payload = json.loads((root / "index.json").read_text(encoding="utf-8"))
    for entry in payload["entries"]:
        assert (root / entry["path"]).is_dir()
        assert (root / entry["path"] / "tokenizer.json").is_file()
        assert "fingerprint" not in entry
