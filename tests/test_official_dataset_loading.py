from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from perf_benchmark.application.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.config import DatasetConfig, FixedConcurrencyConfig
from perf_benchmark.datasets.io.readers import DatasetReadError


def _install_huggingface_sdk(monkeypatch, *, rows, subsets=("main",), splits=("test",)):
    calls: list[tuple[str, object]] = []

    class HfApi:
        def dataset_info(self, *, repo_id, revision=None):
            calls.append(("resolve", (repo_id, revision)))
            return SimpleNamespace(sha="abcdef0123456789", card_data=None)

    def get_dataset_config_names(dataset, *, revision):
        calls.append(("subsets", (dataset, revision)))
        return list(subsets)

    def get_dataset_split_names(dataset, subset, *, revision):
        calls.append(("splits", (dataset, subset, revision)))
        return list(splits)

    def load_dataset(dataset, subset, **options):
        calls.append(("load", (dataset, subset, options)))
        return iter(rows)

    monkeypatch.setitem(
        sys.modules,
        "huggingface_hub",
        SimpleNamespace(HfApi=HfApi),
    )
    monkeypatch.setitem(
        sys.modules,
        "datasets",
        SimpleNamespace(
            __version__="5.0-test",
            get_dataset_config_names=get_dataset_config_names,
            get_dataset_split_names=get_dataset_split_names,
            load_dataset=load_dataset,
        ),
    )
    return calls


def test_hub_id_streams_through_official_huggingface_sdk_without_jsonl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _install_huggingface_sdk(
        monkeypatch,
        rows=(
            {
                "id": "gsm-1",
                "question": "2+2?",
                "answer": "4",
            },
        ),
    )
    dataset = DatasetConfig(
        path=Path("openai/gsm8k"),
        normalizer={"kind": "gsm8k"},
        work_dir=tmp_path / "work",
    )

    with PreparedDatasetScope.acquire(
        dataset, FixedConcurrencyConfig(concurrency=1)
    ) as prepared:
        assert prepared.manifest.raw_count == 1
        assert prepared.manifest.normalized_count == 1
        assert prepared.manifest.diagnostics.data_plane == "arrow-record-batch"
        provenance = prepared.manifest.source_provenance
        assert {
            key: provenance[key]
            for key in (
                "kind",
                "provider",
                "resource_id",
                "resolved_revision",
                "sdk",
                "sdk_version",
                "subset",
                "split",
            )
        } == {
            "kind": "hub-dataset",
            "provider": "huggingface",
            "resource_id": "openai/gsm8k",
            "resolved_revision": "abcdef0123456789",
            "sdk": "datasets",
            "sdk_version": "5.0-test",
            "subset": "main",
            "split": "test",
        }
        assert provenance["artifact_layout"] == "sdk-native-stream"
        assert provenance["artifact_identity"] == (
            "huggingface://openai/gsm8k/main/test@abcdef0123456789"
        )
        assert len(provenance["cache_identity"]) == 64

    assert [name for name, _ in calls] == ["resolve", "subsets", "splits", "load"]
    load_options = calls[-1][1][2]
    assert load_options["streaming"] is True
    assert load_options["revision"] == "abcdef0123456789"
    assert not tuple((tmp_path / "work").rglob("data.jsonl"))


def test_hub_dataset_requires_explicit_subset_when_sdk_reports_multiple(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_huggingface_sdk(
        monkeypatch,
        rows=(),
        subsets=("main", "socratic"),
    )
    dataset = DatasetConfig(
        path=Path("openai/gsm8k"),
        normalizer={"kind": "gsm8k"},
        work_dir=tmp_path / "work",
    )

    with pytest.raises(DatasetReadError, match="multiple subsets.*main.*socratic"):
        PreparedDatasetScope.acquire(dataset, FixedConcurrencyConfig(concurrency=1))


def test_hub_dataset_accepts_explicit_subset_and_split(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _install_huggingface_sdk(
        monkeypatch,
        rows=({"id": "gsm-1", "question": "2+2?", "answer": "4"},),
        subsets=("main", "socratic"),
        splits=("train", "test"),
    )
    dataset = DatasetConfig(
        path=Path("openai/gsm8k"),
        subset="socratic",
        split="test",
        normalizer={"kind": "gsm8k"},
        work_dir=tmp_path / "work",
    )

    with PreparedDatasetScope.acquire(
        dataset, FixedConcurrencyConfig(concurrency=1)
    ) as prepared:
        assert prepared.manifest.source_provenance["subset"] == "socratic"
        assert prepared.manifest.source_provenance["split"] == "test"

    assert calls[-1][1][1] == "socratic"
    assert calls[-1][1][2]["split"] == "test"


def test_hub_dataset_falls_back_to_modelscope_official_sdk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "datasets", None)
    monkeypatch.setitem(sys.modules, "huggingface_hub", None)

    class HubApi:
        def get_dataset_info(self, dataset, *, revision):
            assert dataset == "owner/name"
            assert revision is None
            return {"CommitId": "fedcba9876543210"}

    class MsDataset:
        @staticmethod
        def load(dataset, **options):
            assert dataset == "owner/name"
            assert options["version"] == "fedcba9876543210"
            assert options["use_streaming"] is True
            return iter(
                ({"id": "one", "messages": [{"role": "user", "content": "hello"}]},)
            )

    monkeypatch.setitem(sys.modules, "modelscope", SimpleNamespace(__version__="1.35-test"))
    monkeypatch.setitem(
        sys.modules, "modelscope.hub.api", SimpleNamespace(HubApi=HubApi)
    )
    monkeypatch.setitem(
        sys.modules, "modelscope.msdatasets", SimpleNamespace(MsDataset=MsDataset)
    )
    dataset = DatasetConfig(
        path=Path("owner/name"),
        normalizer={"kind": "openai-messages"},
        work_dir=tmp_path / "work",
    )

    with PreparedDatasetScope.acquire(
        dataset, FixedConcurrencyConfig(concurrency=1)
    ) as prepared:
        assert prepared.manifest.raw_count == 1
        assert prepared.manifest.source_provenance["provider"] == "modelscope"
        assert prepared.manifest.source_provenance["resolved_revision"] == "fedcba9876543210"
        assert prepared.manifest.source_provenance["provider_attempts"] == (
            {
                "provider": "huggingface",
                "stage": "load",
                "code": "resource_acquisition_error",
            },
        )


def test_default_hub_revision_is_resolved_again_and_new_commit_rebuilds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    revisions = iter(("aaaaaaaaaaaaaaaa", "bbbbbbbbbbbbbbbb"))

    class HfApi:
        def dataset_info(self, *, repo_id, revision=None):
            assert repo_id == "owner/name"
            assert revision is None
            return SimpleNamespace(sha=next(revisions), card_data=None)

    sdk = SimpleNamespace(
        __version__="5.0-test",
        get_dataset_config_names=lambda *_args, **_kwargs: ["main"],
        get_dataset_split_names=lambda *_args, **_kwargs: ["test"],
        load_dataset=lambda *_args, **_kwargs: iter(
            ({"id": "one", "messages": [{"role": "user", "content": "hello"}]},)
        ),
    )
    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(HfApi=HfApi))
    monkeypatch.setitem(sys.modules, "datasets", sdk)
    dataset = DatasetConfig(
        path=Path("owner/name"),
        normalizer={"kind": "openai-messages"},
        work_dir=tmp_path / "work",
    )

    first_scope = PreparedDatasetScope.acquire(
        dataset, FixedConcurrencyConfig(concurrency=1)
    )
    second_scope = PreparedDatasetScope.acquire(
        dataset, FixedConcurrencyConfig(concurrency=1)
    )
    try:
        first = first_scope.prepared
        second = second_scope.prepared
        assert first.snapshot_id != second.snapshot_id
        assert first.manifest.source_provenance["resolved_revision"] == "aaaaaaaaaaaaaaaa"
        assert second.manifest.source_provenance["resolved_revision"] == "bbbbbbbbbbbbbbbb"
        assert second.manifest.diagnostics.cache_status == "miss"
    finally:
        first_scope.release()
        second_scope.release()


def test_huggingface_save_to_disk_uses_official_local_loader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "saved"
    source.mkdir()
    (source / "state.json").write_text("{}", encoding="utf-8")
    (source / "dataset_info.json").write_text("{}", encoding="utf-8")
    calls = []

    def load_from_disk(path, *, keep_in_memory):
        calls.append((path, keep_in_memory))
        return iter(
            (
                {
                    "id": "request-1",
                    "messages": [{"role": "user", "content": "hello"}],
                },
            )
        )

    monkeypatch.setitem(
        sys.modules,
        "datasets",
        SimpleNamespace(__version__="5.0-test", load_from_disk=load_from_disk),
    )
    dataset = DatasetConfig(
        path=source,
        normalizer={"kind": "openai-messages"},
        work_dir=tmp_path / "work",
    )

    with PreparedDatasetScope.acquire(
        dataset, FixedConcurrencyConfig(concurrency=1)
    ) as prepared:
        assert prepared.manifest.raw_count == 1
        assert prepared.manifest.diagnostics.data_plane == "arrow-record-batch"
        assert prepared.manifest.source_provenance["layout"] == "save-to-disk"

    assert calls == [(str(source.resolve()), False)]


def test_local_hub_snapshot_uses_huggingface_sdk_before_format_reader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "snapshot"
    data = source / "data"
    data.mkdir(parents=True)
    (source / ".gitattributes").write_text("", encoding="utf-8")
    (source / "README.md").write_text("dataset card", encoding="utf-8")
    (data / "test.parquet").write_bytes(b"not-read-by-the-format-fallback")
    calls = []

    def load_dataset(path, **options):
        calls.append((path, options))
        return iter(
            ({"id": "one", "messages": [{"role": "user", "content": "hello"}]},)
        )

    monkeypatch.setitem(
        sys.modules,
        "datasets",
        SimpleNamespace(__version__="5.0-test", load_dataset=load_dataset),
    )
    dataset = DatasetConfig(
        path=source,
        normalizer={"kind": "openai-messages"},
        work_dir=tmp_path / "work",
    )

    with PreparedDatasetScope.acquire(
        dataset, FixedConcurrencyConfig(concurrency=1)
    ) as prepared:
        assert prepared.manifest.raw_count == 1
        assert prepared.manifest.source_provenance["layout"] == "hub-snapshot"

    assert calls == [(str(source.resolve()), {"streaming": True})]


def test_recognized_save_to_disk_without_sdk_is_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "saved"
    source.mkdir()
    (source / "state.json").write_text("{}", encoding="utf-8")
    (source / "dataset_info.json").write_text("{}", encoding="utf-8")
    monkeypatch.setitem(sys.modules, "datasets", None)
    dataset = DatasetConfig(
        path=source,
        normalizer={"kind": "openai-messages"},
        work_dir=tmp_path / "work",
    )

    with pytest.raises(DatasetReadError, match="requires the datasets package"):
        PreparedDatasetScope.acquire(dataset, FixedConcurrencyConfig(concurrency=1))


def test_local_hub_snapshot_falls_back_to_modelscope_sdk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "snapshot"
    source.mkdir()
    (source / ".gitattributes").write_text("", encoding="utf-8")
    monkeypatch.setitem(sys.modules, "datasets", None)

    class MsDataset:
        @staticmethod
        def load(path, *, use_streaming):
            assert path == str(source.resolve())
            assert use_streaming is True
            return iter(
                ({"id": "one", "messages": [{"role": "user", "content": "hello"}]},)
            )

    monkeypatch.setitem(sys.modules, "modelscope", SimpleNamespace(__version__="1.35-test"))
    monkeypatch.setitem(
        sys.modules, "modelscope.msdatasets", SimpleNamespace(MsDataset=MsDataset)
    )
    dataset = DatasetConfig(
        path=source,
        normalizer={"kind": "openai-messages"},
        work_dir=tmp_path / "work",
    )

    with PreparedDatasetScope.acquire(
        dataset, FixedConcurrencyConfig(concurrency=1)
    ) as prepared:
        assert prepared.manifest.raw_count == 1
        assert prepared.manifest.source_provenance["provider"] == "modelscope"
        assert prepared.manifest.source_provenance["layout"] == "hub-snapshot"
