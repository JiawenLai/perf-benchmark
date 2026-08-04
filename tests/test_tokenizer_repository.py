from __future__ import annotations

import json
import logging
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import perf_benchmark.resources.tokenizers as tokenizer_resource_module
import perf_benchmark.resources.artifacts as artifact_resource_module
from perf_benchmark.config import AutoTokenizerConfig, DatasetConfig, LocalTokenizerConfig
from perf_benchmark.core.resource_identity import ResolvedHubRevision
from perf_benchmark.core.errors import ResourceAcquisitionError, ResourceAttemptsError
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
        adapter={"kind": "gsm8k"},
        tokenizer=tokenizer or AutoTokenizerConfig(),
    )


@pytest.fixture(autouse=True)
def _resolved_tokenizer_revisions(monkeypatch: pytest.MonkeyPatch) -> None:
    def resolve(_repository: str, requested_revision: str) -> ResolvedHubRevision:
        return ResolvedHubRevision(requested_revision, "abcdef0123456789")

    for hub in tokenizer_resource_module._REVISION_RESOLVERS:
        monkeypatch.setitem(tokenizer_resource_module._REVISION_RESOLVERS, hub, resolve)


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
    assert tokenizer_repository_root().resolve() == (
        Path(__file__).parents[1] / "repository" / "tokenizer"
    ).resolve()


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


def test_directory_fingerprint_streams_file_contents(tmp_path: Path, monkeypatch) -> None:
    tokenizer_path = tmp_path / "tokenizer"
    tokenizer_path.mkdir()
    (tokenizer_path / "tokenizer.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr(
        Path,
        "read_bytes",
        lambda _path: (_ for _ in ()).throw(AssertionError("read_bytes is unbounded")),
    )

    assert len(directory_fingerprint(tokenizer_path)) == 64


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


def test_auto_tokenizer_falls_back_between_hubs_and_reuses_verified_cache(
    tmp_path: Path, monkeypatch
) -> None:
    calls = []

    def unavailable(repo_id, revision, destination, trust_remote_code):
        calls.append(("modelscope", repo_id, revision))
        raise RuntimeError("connection refused")

    def download(repo_id, revision, destination, trust_remote_code):
        calls.append(("huggingface", repo_id, revision))
        (destination / "tokenizer.json").write_text("{}", encoding="utf-8")
        return destination, "abcdef0123456789"

    monkeypatch.setitem(tokenizer_resource_module._DOWNLOADERS, "modelscope", unavailable)
    monkeypatch.setitem(tokenizer_resource_module._DOWNLOADERS, "huggingface", download)
    tokenizer = AutoTokenizerConfig(
        revision="main",
        cache_dir=tmp_path / "runtime-tokenizers",
    )
    dataset = _dataset(tmp_path, tokenizer=tokenizer)

    first = resolve_dataset_tokenizer(dataset, "org/new-model")
    second = resolve_dataset_tokenizer(dataset, "org/new-model")

    assert calls == [
        ("modelscope", "org/new-model", "abcdef0123456789"),
        ("huggingface", "org/new-model", "abcdef0123456789"),
        ("modelscope", "org/new-model", "abcdef0123456789"),
    ]
    assert first.tokenizer.path == second.tokenizer.path
    assert first.tokenizer.fingerprint == second.tokenizer.fingerprint
    manifest = json.loads(
        (first.tokenizer.path / ".resource-manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["requested_revision"] == "main"
    assert manifest["resolved_revision"] == "abcdef0123456789"
    assert manifest["sha256"] == first.tokenizer.fingerprint
    assert manifest["schema_version"] == 2
    assert manifest["acquisition_policy_version"] == "tokenizer-runtime-v1"
    assert manifest["trust_remote_code"] is False
    assert "*.py" not in manifest["allow_patterns"]


def test_auto_tokenizer_reacquires_when_mutable_alias_resolves_to_new_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    revisions = iter(("commit-a", "commit-b"))
    downloads: list[str] = []

    def resolve(_repo_id: str, requested_revision: str) -> ResolvedHubRevision:
        return ResolvedHubRevision(requested_revision, next(revisions))

    def download(_repo_id, resolved_revision, destination, _trust_remote_code):
        downloads.append(resolved_revision)
        (destination / "tokenizer.json").write_text(resolved_revision, encoding="utf-8")
        return destination, resolved_revision

    monkeypatch.setitem(tokenizer_resource_module._REVISION_RESOLVERS, "huggingface", resolve)
    monkeypatch.setitem(tokenizer_resource_module._DOWNLOADERS, "huggingface", download)
    dataset = _dataset(
        tmp_path,
        tokenizer=AutoTokenizerConfig(
            revision="main",
            hub_priority=("huggingface",),
            cache_dir=tmp_path / "runtime-tokenizers",
        ),
    )

    first = resolve_dataset_tokenizer(dataset, "org/new-model")
    second = resolve_dataset_tokenizer(dataset, "org/new-model")

    assert downloads == ["commit-a", "commit-b"]
    assert first.tokenizer.path != second.tokenizer.path
    assert first.tokenizer.source_revision == "commit-a"
    assert second.tokenizer.source_revision == "commit-b"


def test_auto_tokenizer_download_error_lists_each_hub_and_stage(
    tmp_path: Path, monkeypatch
) -> None:
    def fail(_repo_id, _revision, _destination, _trust_remote_code):
        raise RuntimeError("hub unreachable")

    monkeypatch.setitem(tokenizer_resource_module._DOWNLOADERS, "modelscope", fail)
    monkeypatch.setitem(tokenizer_resource_module._DOWNLOADERS, "huggingface", fail)
    dataset = _dataset(
        tmp_path,
        tokenizer=AutoTokenizerConfig(
            revision="0123456789abcdef",
            cache_dir=tmp_path / "runtime-tokenizers",
        ),
    )

    with pytest.raises(ValueError) as captured:
        resolve_dataset_tokenizer(dataset, "org/unreachable")

    message = str(captured.value)
    assert "hub=modelscope repo_identity=" in message
    assert "hub=huggingface repo_identity=" in message
    assert message.count("requested_revision_identity=") == 2
    assert message.count("stage=download error=RuntimeError") == 2
    assert "org/unreachable" not in message
    assert "0123456789abcdef" not in message


def test_modelscope_sdk_cache_is_confined_to_attempt(tmp_path: Path, monkeypatch) -> None:
    cache_root = tmp_path / "runtime-tokenizers"
    observed: list[Path] = []

    class HubApi:
        def get_model(self, _repo_id, *, revision):
            assert revision == "main"
            return {"CommitId": "ms-model-commit"}

    def snapshot_download(_repo_id, *, revision, cache_dir, allow_file_pattern):
        assert revision == "ms-model-commit"
        sdk_cache = Path(cache_dir)
        observed.append(sdk_cache)
        source = sdk_cache / "snapshot"
        source.mkdir()
        (source / "tokenizer.json").write_text("{}", encoding="utf-8")
        return str(source)

    monkeypatch.setitem(
        sys.modules,
        "modelscope",
        SimpleNamespace(snapshot_download=snapshot_download),
    )
    monkeypatch.setitem(sys.modules, "modelscope.hub.api", SimpleNamespace(HubApi=HubApi))
    monkeypatch.setitem(
        tokenizer_resource_module._REVISION_RESOLVERS,
        "modelscope",
        tokenizer_resource_module._resolve_modelscope_revision,
    )
    dataset = _dataset(
        tmp_path,
        tokenizer=AutoTokenizerConfig(
            revision="main",
            hub_priority=("modelscope",),
            cache_dir=cache_root,
        ),
    )

    resolved = resolve_dataset_tokenizer(dataset, "org/new-model")

    assert (resolved.tokenizer.path / "tokenizer.json").is_file()
    assert len(observed) == 1
    assert observed[0].parent == cache_root
    assert observed[0].name.startswith("tokenizer-")
    assert not observed[0].exists()


def test_modelscope_mutable_alias_without_commit_evidence_falls_back_before_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    class HubApi:
        def get_model(self, _repo_id, *, revision):
            calls.append(f"modelscope-resolve:{revision}")
            return {"Revision": revision}

    monkeypatch.setitem(sys.modules, "modelscope.hub.api", SimpleNamespace(HubApi=HubApi))
    monkeypatch.setitem(
        tokenizer_resource_module._REVISION_RESOLVERS,
        "modelscope",
        tokenizer_resource_module._resolve_modelscope_revision,
    )
    monkeypatch.setitem(
        tokenizer_resource_module._REVISION_RESOLVERS,
        "huggingface",
        lambda _repo_id, requested: ResolvedHubRevision(requested, "hf-commit"),
    )

    def modelscope_download(*_args):
        pytest.fail("ModelScope download must not run without immutable revision evidence")

    def huggingface_download(_repo_id, revision, destination, _trust_remote_code):
        calls.append(f"huggingface-download:{revision}")
        (destination / "tokenizer.json").write_text("{}", encoding="utf-8")
        return destination, revision

    monkeypatch.setitem(tokenizer_resource_module._DOWNLOADERS, "modelscope", modelscope_download)
    monkeypatch.setitem(tokenizer_resource_module._DOWNLOADERS, "huggingface", huggingface_download)
    dataset = _dataset(
        tmp_path,
        tokenizer=AutoTokenizerConfig(
            revision="master",
            hub_priority=("modelscope", "huggingface"),
            cache_dir=tmp_path / "runtime-tokenizers",
        ),
    )

    resolved = resolve_dataset_tokenizer(dataset, "org/new-model")

    manifest = json.loads(
        (resolved.tokenizer.path / ".resource-manifest.json").read_text(encoding="utf-8")
    )
    assert calls == ["modelscope-resolve:master", "huggingface-download:hf-commit"]
    assert manifest["hub"] == "huggingface"
    assert manifest["requested_revision"] == "master"
    assert manifest["resolved_revision"] == "hf-commit"


def test_huggingface_model_metadata_sha_is_downloaded_and_persisted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    observed: list[str] = []

    class HfApi:
        def model_info(self, *, repo_id, revision):
            assert repo_id == "org/new-model"
            assert revision == "main"
            return SimpleNamespace(
                sha="hf-model-commit",
                card_data=SimpleNamespace(license="apache-2.0"),
            )

    def snapshot_download(**kwargs):
        observed.append(kwargs["revision"])
        destination = Path(kwargs["cache_dir"]) / "snapshot"
        destination.mkdir()
        (destination / "tokenizer.json").write_text("{}", encoding="utf-8")
        return str(destination)

    monkeypatch.setitem(
        sys.modules,
        "huggingface_hub",
        SimpleNamespace(HfApi=HfApi, snapshot_download=snapshot_download),
    )
    monkeypatch.setitem(
        tokenizer_resource_module._REVISION_RESOLVERS,
        "huggingface",
        tokenizer_resource_module._resolve_huggingface_revision,
    )
    monkeypatch.setitem(
        tokenizer_resource_module._DOWNLOADERS,
        "huggingface",
        tokenizer_resource_module._download_huggingface,
    )
    dataset = _dataset(
        tmp_path,
        tokenizer=AutoTokenizerConfig(
            revision="main",
            hub_priority=("huggingface",),
            cache_dir=tmp_path / "runtime-tokenizers",
        ),
    )

    resolved = resolve_dataset_tokenizer(dataset, "org/new-model")

    manifest = json.loads(
        (resolved.tokenizer.path / ".resource-manifest.json").read_text(encoding="utf-8")
    )
    assert observed == ["hf-model-commit"]
    assert manifest["requested_revision"] == "main"
    assert manifest["resolved_revision"] == "hf-model-commit"
    assert manifest["license"] == "apache-2.0"
    assert manifest["hub_priority"] == ["huggingface"]


def test_downloader_error_redacts_paths_and_credentials(tmp_path: Path, monkeypatch) -> None:
    private_path = tmp_path / "private-tokenizer-path"

    def fail(_repo_id, _revision, _destination, _trust_remote_code):
        raise RuntimeError(f"failed at {private_path}?token=secret-value")

    monkeypatch.setitem(tokenizer_resource_module._DOWNLOADERS, "huggingface", fail)
    dataset = _dataset(
        tmp_path,
        tokenizer=AutoTokenizerConfig(
            revision=str(private_path),
            hub_priority=("huggingface",),
            cache_dir=tmp_path / "runtime-tokenizers",
        ),
    )

    with pytest.raises(ValueError) as captured:
        resolve_dataset_tokenizer(dataset, "org/new-model")

    message = str(captured.value)
    assert "hub=huggingface repo_identity=" in message
    assert "requested_revision_identity=" in message
    assert "stage=download error=RuntimeError" in message
    assert "private-tokenizer-path" not in message
    assert "secret-value" not in message


def test_remote_tokenizer_revision_cannot_escape_runtime_artifact_cache(
    tmp_path: Path, monkeypatch
) -> None:
    cache_root = tmp_path / "runtime-tokenizers"
    outside = tmp_path / "outside-sentinel"
    outside.mkdir()
    sentinel = outside / "keep.txt"
    sentinel.write_text("keep", encoding="utf-8")

    def download(_repo_id, _revision, destination, _trust_remote_code):
        (destination / "tokenizer.json").write_text("{}", encoding="utf-8")
        return destination, "abcdef0123456789"

    monkeypatch.setitem(tokenizer_resource_module._DOWNLOADERS, "huggingface", download)
    dataset = _dataset(
        tmp_path,
        tokenizer=AutoTokenizerConfig(
            revision=str(outside),
            hub_priority=("huggingface",),
            cache_dir=cache_root,
        ),
    )

    resolved = resolve_dataset_tokenizer(dataset, "org/new-model")

    assert sentinel.read_text(encoding="utf-8") == "keep"
    assert resolved.tokenizer.path.is_relative_to(cache_root)


def test_remote_tokenizer_cache_identity_includes_trust_policy(
    tmp_path: Path, monkeypatch
) -> None:
    calls: list[bool] = []

    def download(_repo_id, _revision, destination, trust_remote_code):
        calls.append(trust_remote_code)
        (destination / "tokenizer.json").write_text("{}", encoding="utf-8")
        if trust_remote_code:
            (destination / "tokenizer.py").write_text("# trusted", encoding="utf-8")
        return destination, "abcdef0123456789"

    monkeypatch.setitem(tokenizer_resource_module._DOWNLOADERS, "huggingface", download)
    cache_root = tmp_path / "runtime-tokenizers"
    strict = _dataset(
        tmp_path,
        tokenizer=AutoTokenizerConfig(
            revision="main",
            hub_priority=("huggingface",),
            cache_dir=cache_root,
            trust_remote_code=False,
        ),
    )
    trusted = strict.model_copy(
        update={
            "tokenizer": strict.tokenizer.model_copy(update={"trust_remote_code": True})
        }
    )

    strict_result = resolve_dataset_tokenizer(strict, "org/new-model")
    trusted_result = resolve_dataset_tokenizer(trusted, "org/new-model")

    assert calls == [False, True]
    assert strict_result.tokenizer.path != trusted_result.tokenizer.path
    assert not (strict_result.tokenizer.path / "tokenizer.py").exists()
    assert (trusted_result.tokenizer.path / "tokenizer.py").is_file()


def test_remote_tokenizer_rejects_files_outside_selected_policy(
    tmp_path: Path, monkeypatch
) -> None:
    def download(_repo_id, _revision, destination, _trust_remote_code):
        (destination / "tokenizer.json").write_text("{}", encoding="utf-8")
        (destination / "tokenizer.py").write_text("# unexpected", encoding="utf-8")
        return destination, "abcdef0123456789"

    monkeypatch.setitem(tokenizer_resource_module._DOWNLOADERS, "huggingface", download)
    dataset = _dataset(
        tmp_path,
        tokenizer=AutoTokenizerConfig(
            revision="main",
            hub_priority=("huggingface",),
            cache_dir=tmp_path / "runtime-tokenizers",
            trust_remote_code=False,
        ),
    )

    with pytest.raises(ValueError, match="stage=verify error=ValueError"):
        resolve_dataset_tokenizer(dataset, "org/new-model")


def test_remote_tokenizer_rejects_symlink_publication_outside_cache(
    tmp_path: Path, monkeypatch
) -> None:
    cache_root = tmp_path / "runtime-tokenizers"
    cache_root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (cache_root / "huggingface").symlink_to(outside, target_is_directory=True)

    def download(_repo_id, _revision, destination, _trust_remote_code):
        (destination / "tokenizer.json").write_text("{}", encoding="utf-8")
        return destination, "abcdef0123456789"

    monkeypatch.setitem(tokenizer_resource_module._DOWNLOADERS, "huggingface", download)
    dataset = _dataset(
        tmp_path,
        tokenizer=AutoTokenizerConfig(
            revision="main",
            hub_priority=("huggingface",),
            cache_dir=cache_root,
        ),
    )

    with pytest.raises(ValueError, match="stage=cache-namespace error=ValueError"):
        resolve_dataset_tokenizer(dataset, "org/new-model")

    assert tuple(outside.iterdir()) == ()


def test_remote_tokenizer_reacquisition_does_not_delete_existing_entry(
    tmp_path: Path, monkeypatch
) -> None:
    downloads = 0

    def download(_repo_id, _revision, destination, _trust_remote_code):
        nonlocal downloads
        downloads += 1
        (destination / "tokenizer.json").write_text(
            json.dumps({"generation": downloads}), encoding="utf-8"
        )
        return destination, "abcdef0123456789"

    monkeypatch.setitem(tokenizer_resource_module._DOWNLOADERS, "huggingface", download)
    dataset = _dataset(
        tmp_path,
        tokenizer=AutoTokenizerConfig(
            revision="main",
            hub_priority=("huggingface",),
            cache_dir=tmp_path / "runtime-tokenizers",
        ),
    )

    first = resolve_dataset_tokenizer(dataset, "org/new-model")
    sentinel = first.tokenizer.path / "keep-for-diagnosis.txt"
    sentinel.write_text("keep", encoding="utf-8")
    second = resolve_dataset_tokenizer(dataset, "org/new-model")

    assert downloads == 2
    assert first.tokenizer.path != second.tokenizer.path
    assert sentinel.read_text(encoding="utf-8") == "keep"
    assert json.loads(
        (second.tokenizer.path / "tokenizer.json").read_text(encoding="utf-8")
    ) == {"generation": 2}


def test_remote_tokenizer_rejects_downloader_replacing_attempt_with_symlink(
    tmp_path: Path, monkeypatch
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "tokenizer.json").write_text("{}", encoding="utf-8")

    def download(_repo_id, _revision, destination, _trust_remote_code):
        destination.rmdir()
        destination.symlink_to(outside, target_is_directory=True)
        return destination, "abcdef0123456789"

    monkeypatch.setitem(tokenizer_resource_module._DOWNLOADERS, "huggingface", download)
    dataset = _dataset(
        tmp_path,
        tokenizer=AutoTokenizerConfig(
            revision="main",
            hub_priority=("huggingface",),
            cache_dir=tmp_path / "runtime-tokenizers",
        ),
    )

    with pytest.raises(ValueError, match="stage=verify error=ValueError"):
        resolve_dataset_tokenizer(dataset, "org/new-model")

    assert not (outside / ".resource-manifest.json").exists()
    assert (outside / "tokenizer.json").read_text(encoding="utf-8") == "{}"


def test_remote_tokenizer_rejects_external_symlink_source_to_attempt(
    tmp_path: Path, monkeypatch
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    sentinel = outside / "keep.txt"
    sentinel.write_text("keep", encoding="utf-8")

    def download(_repo_id, _revision, destination, _trust_remote_code):
        (destination / "tokenizer.json").write_text("{}", encoding="utf-8")
        source = outside / "source-link"
        source.symlink_to(destination, target_is_directory=True)
        return source, "abcdef0123456789"

    monkeypatch.setitem(tokenizer_resource_module._DOWNLOADERS, "huggingface", download)
    dataset = _dataset(
        tmp_path,
        tokenizer=AutoTokenizerConfig(
            revision="main",
            hub_priority=("huggingface",),
            cache_dir=tmp_path / "runtime-tokenizers",
        ),
    )

    with pytest.raises(ValueError, match="stage=verify error=ValueError"):
        resolve_dataset_tokenizer(dataset, "org/new-model")

    assert sentinel.read_text(encoding="utf-8") == "keep"
    assert (outside / "source-link").is_symlink()


def test_remote_tokenizer_rejects_symlink_in_direct_attempt(tmp_path: Path, monkeypatch) -> None:
    def download(_repo_id, _revision, destination, _trust_remote_code):
        (destination / "config.json").write_text("{}", encoding="utf-8")
        (destination / "tokenizer.json").symlink_to(destination / "config.json")
        return destination, "abcdef0123456789"

    monkeypatch.setitem(tokenizer_resource_module._DOWNLOADERS, "huggingface", download)
    dataset = _dataset(
        tmp_path,
        tokenizer=AutoTokenizerConfig(
            revision="main",
            hub_priority=("huggingface",),
            cache_dir=tmp_path / "runtime-tokenizers",
        ),
    )

    with pytest.raises(ValueError, match="stage=verify error=ValueError"):
        resolve_dataset_tokenizer(dataset, "org/new-model")

    assert tuple((tmp_path / "runtime-tokenizers").rglob("tokenizer.json")) == ()


def test_remote_tokenizer_checks_materialized_directory_symlink_policy(
    tmp_path: Path, monkeypatch
) -> None:
    def download(_repo_id, _revision, destination, _trust_remote_code):
        shared = destination / "shared"
        shared.mkdir()
        (shared / "evil.py").write_text("# unexpected", encoding="utf-8")
        source = destination / "source"
        source.mkdir()
        (source / "linked").symlink_to(shared, target_is_directory=True)
        return source, "abcdef0123456789"

    monkeypatch.setitem(tokenizer_resource_module._DOWNLOADERS, "huggingface", download)
    dataset = _dataset(
        tmp_path,
        tokenizer=AutoTokenizerConfig(
            revision="main",
            hub_priority=("huggingface",),
            cache_dir=tmp_path / "runtime-tokenizers",
            trust_remote_code=False,
        ),
    )

    with pytest.raises(ValueError, match="stage=verify error=ValueError"):
        resolve_dataset_tokenizer(dataset, "org/new-model")


@pytest.mark.parametrize(
    "revision",
    ("../../outside", "refs/pull/123/head", "x" * 512, "line\nbreak"),
)
def test_remote_tokenizer_revision_is_opaque_cache_identity(
    tmp_path: Path, monkeypatch, revision: str
) -> None:
    cache_root = tmp_path / "runtime-tokenizers"

    def download(_repo_id, _revision, destination, _trust_remote_code):
        (destination / "tokenizer.json").write_text("{}", encoding="utf-8")
        return destination, "abcdef0123456789"

    monkeypatch.setitem(tokenizer_resource_module._DOWNLOADERS, "huggingface", download)
    dataset = _dataset(
        tmp_path,
        tokenizer=AutoTokenizerConfig(
            revision=revision,
            hub_priority=("huggingface",),
            cache_dir=cache_root,
        ),
    )

    resolved = resolve_dataset_tokenizer(dataset, "../org/model")

    assert resolved.tokenizer.path.resolve().is_relative_to(cache_root.resolve())
    manifest = json.loads(
        (resolved.tokenizer.path / ".resource-manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["requested_revision"] == revision


def test_remote_tokenizer_invalid_source_error_does_not_expose_path(
    tmp_path: Path, monkeypatch
) -> None:
    private_path = tmp_path / "private-tokenizer-path"
    private_path.write_text("private", encoding="utf-8")

    def download(_repo_id, _revision, _destination, _trust_remote_code):
        return private_path, "abcdef0123456789"

    monkeypatch.setitem(tokenizer_resource_module._DOWNLOADERS, "huggingface", download)
    dataset = _dataset(
        tmp_path,
        tokenizer=AutoTokenizerConfig(
            revision="main",
            hub_priority=("huggingface",),
            cache_dir=tmp_path / "runtime-tokenizers",
        ),
    )

    with pytest.raises(ValueError) as captured:
        resolve_dataset_tokenizer(dataset, "org/new-model")

    message = str(captured.value)
    assert "hub=huggingface repo_identity=" in message
    assert "stage=verify error=ValueError" in message
    assert "private-tokenizer-path" not in message


def test_remote_tokenizer_publication_failure_leaves_no_partial_artifact(
    tmp_path: Path, monkeypatch
) -> None:
    cache_root = tmp_path / "runtime-tokenizers"
    cache_root.mkdir()
    beside_sentinel = cache_root / "beside.keep"
    outside_sentinel = tmp_path / "outside.keep"
    beside_sentinel.write_text("keep", encoding="utf-8")
    outside_sentinel.write_text("keep", encoding="utf-8")

    def download(_repo_id, _revision, destination, _trust_remote_code):
        (destination / "tokenizer.json").write_text("{}", encoding="utf-8")
        return destination, "abcdef0123456789"

    monkeypatch.setitem(tokenizer_resource_module._DOWNLOADERS, "huggingface", download)
    dataset = _dataset(
        tmp_path,
        tokenizer=AutoTokenizerConfig(
            revision="main",
            hub_priority=("huggingface",),
            cache_dir=cache_root,
        ),
    )
    real_replace = artifact_resource_module.os.replace

    with monkeypatch.context() as publication:
        publication.setattr(
            artifact_resource_module.os,
            "replace",
            lambda _source, _destination: (_ for _ in ()).throw(OSError("publish failed")),
        )
        with pytest.raises(ValueError, match="stage=publish error=OSError"):
            resolve_dataset_tokenizer(dataset, "org/new-model")

    assert tuple(cache_root.rglob("tokenizer.json")) == ()
    assert not any(path.name.startswith("tokenizer-") for path in cache_root.iterdir())
    assert beside_sentinel.read_text(encoding="utf-8") == "keep"
    assert outside_sentinel.read_text(encoding="utf-8") == "keep"

    monkeypatch.setattr(artifact_resource_module.os, "replace", real_replace)
    resolved = resolve_dataset_tokenizer(dataset, "org/new-model")

    assert (resolved.tokenizer.path / "tokenizer.json").is_file()
    assert (resolved.tokenizer.path / ".resource-manifest.json").is_file()


@pytest.mark.parametrize("invalid_shape", ("non-object", "missing-sha"))
def test_remote_tokenizer_reacquires_invalid_manifest_shape(
    tmp_path: Path, monkeypatch, invalid_shape: str
) -> None:
    downloads = 0

    def download(_repo_id, _revision, destination, _trust_remote_code):
        nonlocal downloads
        downloads += 1
        (destination / "tokenizer.json").write_text("{}", encoding="utf-8")
        return destination, "abcdef0123456789"

    monkeypatch.setitem(tokenizer_resource_module._DOWNLOADERS, "huggingface", download)
    dataset = _dataset(
        tmp_path,
        tokenizer=AutoTokenizerConfig(
            revision="main",
            hub_priority=("huggingface",),
            cache_dir=tmp_path / "runtime-tokenizers",
        ),
    )
    first = resolve_dataset_tokenizer(dataset, "org/new-model")
    manifest_path = first.tokenizer.path / ".resource-manifest.json"
    manifest_payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    if invalid_shape == "non-object":
        manifest_payload = []
    else:
        manifest_payload.pop("sha256")
    manifest_path.write_text(json.dumps(manifest_payload), encoding="utf-8")

    second = resolve_dataset_tokenizer(dataset, "org/new-model")

    assert downloads == 2
    assert second.tokenizer.path != first.tokenizer.path


def test_remote_tokenizer_reacquires_cache_outside_selected_file_policy(
    tmp_path: Path, monkeypatch
) -> None:
    downloads = 0

    def download(_repo_id, _revision, destination, _trust_remote_code):
        nonlocal downloads
        downloads += 1
        (destination / "tokenizer.json").write_text("{}", encoding="utf-8")
        return destination, "abcdef0123456789"

    monkeypatch.setitem(tokenizer_resource_module._DOWNLOADERS, "huggingface", download)
    dataset = _dataset(
        tmp_path,
        tokenizer=AutoTokenizerConfig(
            revision="main",
            hub_priority=("huggingface",),
            cache_dir=tmp_path / "runtime-tokenizers",
        ),
    )
    first = resolve_dataset_tokenizer(dataset, "org/new-model")
    (first.tokenizer.path / "unselected.py").write_text("# unexpected", encoding="utf-8")
    manifest_path = first.tokenizer.path / ".resource-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["sha256"] = directory_fingerprint(first.tokenizer.path)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    second = resolve_dataset_tokenizer(dataset, "org/new-model")

    assert downloads == 2
    assert second.tokenizer.path != first.tokenizer.path
    assert not (second.tokenizer.path / "unselected.py").exists()


def test_remote_tokenizer_selects_generation_deterministically(
    tmp_path: Path, monkeypatch
) -> None:
    def download(_repo_id, _revision, destination, _trust_remote_code):
        (destination / "tokenizer.json").write_text("{}", encoding="utf-8")
        return destination, "abcdef0123456789"

    monkeypatch.setitem(tokenizer_resource_module._DOWNLOADERS, "huggingface", download)
    dataset = _dataset(
        tmp_path,
        tokenizer=AutoTokenizerConfig(
            revision="main",
            hub_priority=("huggingface",),
            cache_dir=tmp_path / "runtime-tokenizers",
        ),
    )
    first = resolve_dataset_tokenizer(dataset, "org/new-model")
    preferred = first.tokenizer.path.parent / "000-preferred"
    shutil.copytree(first.tokenizer.path, preferred)

    second = resolve_dataset_tokenizer(dataset, "org/new-model")

    assert second.tokenizer.path == preferred


def test_remote_tokenizer_redacts_cache_scan_error(tmp_path: Path, monkeypatch) -> None:
    def download(_repo_id, _revision, destination, _trust_remote_code):
        (destination / "tokenizer.json").write_text("{}", encoding="utf-8")
        return destination, "abcdef0123456789"

    monkeypatch.setitem(tokenizer_resource_module._DOWNLOADERS, "huggingface", download)
    dataset = _dataset(
        tmp_path,
        tokenizer=AutoTokenizerConfig(
            revision="main",
            hub_priority=("huggingface",),
            cache_dir=tmp_path / "runtime-tokenizers",
        ),
    )
    resolve_dataset_tokenizer(dataset, "org/new-model")
    private_path = tmp_path / "private-cache-path"
    monkeypatch.setattr(
        artifact_resource_module.os,
        "scandir",
        lambda _path: (_ for _ in ()).throw(OSError(f"cannot scan {private_path}")),
    )

    with pytest.raises(ValueError, match="stage=cache-verify error=OSError") as captured:
        resolve_dataset_tokenizer(dataset, "org/new-model")

    assert "private-cache-path" not in str(captured.value)


@pytest.mark.parametrize("failed_stage", ("cache-create", "attempt-create"))
def test_remote_tokenizer_redacts_local_setup_errors(
    tmp_path: Path, monkeypatch, failed_stage: str
) -> None:
    cache_root = tmp_path / "runtime-tokenizers"
    private_path = tmp_path / "private-cache-path"
    if failed_stage == "cache-create":
        real_mkdir = Path.mkdir

        def mkdir(path, *args, **kwargs):
            if path == cache_root:
                raise OSError(f"cannot create {private_path}")
            return real_mkdir(path, *args, **kwargs)

        monkeypatch.setattr(Path, "mkdir", mkdir)
    else:
        monkeypatch.setattr(
            artifact_resource_module.tempfile,
            "mkdtemp",
            lambda **_kwargs: (_ for _ in ()).throw(OSError(f"cannot create {private_path}")),
        )
    dataset = _dataset(
        tmp_path,
        tokenizer=AutoTokenizerConfig(
            revision="main",
            hub_priority=("huggingface",),
            cache_dir=cache_root,
        ),
    )

    with pytest.raises(ResourceAcquisitionError) as captured:
        resolve_dataset_tokenizer(dataset, "org/new-model")

    stages = (
        [attempt.stage for attempt in captured.value.attempts]
        if isinstance(captured.value, ResourceAttemptsError)
        else [captured.value.stage]
    )
    assert stages == [failed_stage]
    assert "private-cache-path" not in str(captured.value)
