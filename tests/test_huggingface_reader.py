from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from perf_benchmark.config import DatasetConfig, FixedConcurrencyConfig
from perf_benchmark.core.resource_identity import ResolvedHubRevision
from perf_benchmark.application.dataset_assembly import (
    resolve_dataset_assembly_plan,
    resolve_dataset_assembly_source,
)
from perf_benchmark.datasets.io.readers import DatasetReadError, HuggingFaceReader
import perf_benchmark.resources.datasets as dataset_resource_module
from perf_benchmark.datasets.pipeline.composition import build_dataset_components


def _manifest(tmp_path: Path, **overrides) -> Path:
    data = {
        "dataset": "openai/gsm8k",
        "subset": "main",
        "split": "test",
        "revision": "0123456789abcdef",
        **overrides,
    }
    path = tmp_path / "huggingface-source.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def _resolved_dataset_revisions(monkeypatch: pytest.MonkeyPatch) -> None:
    def resolve(_repository: str, requested_revision: str) -> ResolvedHubRevision:
        return ResolvedHubRevision(requested_revision, "resolved-commit")

    for hub in dataset_resource_module._REVISION_RESOLVERS:
        monkeypatch.setitem(dataset_resource_module._REVISION_RESOLVERS, hub, resolve)


def test_huggingface_reader_uses_pinned_streaming_dataset(tmp_path: Path) -> None:
    calls = []

    def loader(name, subset, **options):
        calls.append((name, subset, options))
        return iter([{"id": "one"}, {"id": "two"}])

    source = _manifest(tmp_path)
    records = list(HuggingFaceReader(loader=loader).read(source))

    assert [record.value["id"] for record in records] == ["one", "two"]
    assert calls == [
        (
            "openai/gsm8k",
            "main",
            {
                "split": "test",
                "revision": "0123456789abcdef",
                "streaming": True,
            },
        )
    ]
    assert records[1].source_ref == ("hf://openai/gsm8k/main/test@0123456789abcdef#row-2")


def test_huggingface_reader_does_not_pull_invalid_tail_before_first_row(
    tmp_path: Path,
) -> None:
    def rows():
        yield {"id": "first"}
        raise RuntimeError("remote tail failed")

    reader = HuggingFaceReader(loader=lambda *args, **kwargs: rows())
    records = iter(reader.read(_manifest(tmp_path)))

    assert next(records).value == {"id": "first"}
    with pytest.raises(RuntimeError, match="remote tail"):
        next(records)


def test_huggingface_manifest_requires_immutable_revision(tmp_path: Path) -> None:
    source = _manifest(tmp_path, revision="")

    with pytest.raises(DatasetReadError, match="revision"):
        list(HuggingFaceReader(loader=lambda *args, **kwargs: ()).read(source))


def test_huggingface_format_is_routed_by_application(tmp_path: Path) -> None:
    config = DatasetConfig(
        path=tmp_path / "source.json",
        reader={"kind": "huggingface"},
        adapter={"kind": "openai-messages"},
        work_dir=tmp_path / "work",
    )
    workload = FixedConcurrencyConfig(concurrency=1)

    assert isinstance(
        build_dataset_components(resolve_dataset_assembly_plan(config, workload)).reader,
        HuggingFaceReader,
    )


def test_inline_huggingface_source_materializes_stable_internal_descriptor(
    tmp_path: Path,
) -> None:
    config = DatasetConfig(
        reader={"kind": "huggingface"},
        adapter={"kind": "openai-messages"},
        huggingface={
            "dataset": "openai/gsm8k",
            "subset": "main",
            "split": "test",
            "revision": "0123456789abcdef",
        },
        work_dir=tmp_path / "work",
    )

    first = resolve_dataset_assembly_source(config)
    second = resolve_dataset_assembly_source(config)

    assert first == second
    assert first.parent == tmp_path / "work" / "sources"
    assert json.loads(first.read_text(encoding="utf-8")) == {
        "dataset": "openai/gsm8k",
        "hub_priority": ["modelscope", "huggingface"],
        "revision": "0123456789abcdef",
        "split": "test",
        "subset": "main",
    }


def test_inline_and_descriptor_huggingface_sources_have_equivalent_reader_input(
    tmp_path: Path,
) -> None:
    inline = resolve_dataset_assembly_source(
        DatasetConfig(
            reader={"kind": "huggingface"},
            adapter={"kind": "openai-messages"},
            huggingface={
                "dataset": "openai/gsm8k",
                "subset": "main",
                "split": "test",
                "revision": "0123456789abcdef",
            },
            work_dir=tmp_path / "work",
        )
    )
    legacy = _manifest(tmp_path)

    legacy_value = json.loads(legacy.read_text(encoding="utf-8"))
    legacy_value["hub_priority"] = ["modelscope", "huggingface"]
    assert json.loads(inline.read_text(encoding="utf-8")) == legacy_value


def test_hub_dataset_cache_falls_back_and_reuses_verified_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []

    def unavailable(source, destination):
        calls.append(("modelscope", source["revision"]))
        raise RuntimeError("connection refused")

    def download(source, destination):
        calls.append(("huggingface", source["revision"]))
        (destination / "data.jsonl").write_text('{"id":"one"}\n', encoding="utf-8")
        return "resolved-commit"

    monkeypatch.setitem(dataset_resource_module._DOWNLOADERS, "modelscope", unavailable)
    monkeypatch.setitem(dataset_resource_module._DOWNLOADERS, "huggingface", download)
    source = {
        "dataset": "owner/name",
        "split": "train",
        "revision": "0123456789abcdef",
        "hub_priority": ["modelscope", "huggingface"],
        "cache_dir": str(tmp_path / "datasets"),
    }

    first = dataset_resource_module.acquire_dataset_artifact(source)
    second = dataset_resource_module.acquire_dataset_artifact(source)

    assert first == second
    assert calls == [
        ("modelscope", "0123456789abcdef"),
        ("huggingface", "0123456789abcdef"),
        ("modelscope", "0123456789abcdef"),
    ]
    assert first.resolved_revision == "resolved-commit"
    assert len(first.content_fingerprint) == 64
    assert first.identity["acquisition_policy_version"] == "dataset-runtime-v1"
    assert first.identity["dataset"] == "owner/name"
    assert first.identity["hub_priority"] == ("modelscope", "huggingface")
    assert first.identity["split"] == "train"
    assert first.identity["subset"] is None
    assert not hasattr(first, "manifest_path")


def test_huggingface_reader_prepares_legacy_descriptor_with_default_hub_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def download(source, destination):
        calls.append(str(source["resolved_revision"]))
        (destination / "data.jsonl").write_text('{"id":"one"}\n', encoding="utf-8")
        return str(source["resolved_revision"])

    monkeypatch.setenv("PERF_RESOURCE_CACHE", str(tmp_path / "resources"))
    monkeypatch.setitem(dataset_resource_module._DOWNLOADERS, "modelscope", download)
    reader = HuggingFaceReader()
    source = _manifest(tmp_path)

    reader.prepare_source(source)

    assert calls == ["resolved-commit"]
    assert [record.value for record in reader.read(source)] == [{"id": "one"}]


def test_hub_dataset_rejects_symlinked_download_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = tmp_path / "outside.jsonl"
    outside.write_text('{"id":"outside"}\n', encoding="utf-8")

    def download(source, destination):
        (destination / "data.jsonl").symlink_to(outside)
        return str(source["resolved_revision"])

    monkeypatch.setitem(dataset_resource_module._DOWNLOADERS, "huggingface", download)

    with pytest.raises(ValueError, match="stage=verify error=ValueError"):
        dataset_resource_module.acquire_dataset_artifact(
            {
                "dataset": "owner/name",
                "split": "train",
                "revision": "main",
                "hub_priority": ["huggingface"],
                "cache_dir": str(tmp_path / "datasets"),
            }
        )

    assert outside.read_text(encoding="utf-8") == '{"id":"outside"}\n'
    assert not tuple((tmp_path / "datasets").rglob(".resource-manifest.json"))


def test_hub_dataset_cache_reacquires_when_mutable_alias_resolves_to_new_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    revisions = iter(("commit-a", "commit-b"))
    downloads: list[str] = []

    def resolve(_repository: str, requested_revision: str) -> ResolvedHubRevision:
        return ResolvedHubRevision(requested_revision, next(revisions))

    def download(source, destination):
        downloads.append(str(source["resolved_revision"]))
        (destination / "data.jsonl").write_text(
            json.dumps({"revision": source["resolved_revision"]}) + "\n",
            encoding="utf-8",
        )
        return str(source["resolved_revision"])

    monkeypatch.setitem(dataset_resource_module._REVISION_RESOLVERS, "huggingface", resolve)
    monkeypatch.setitem(dataset_resource_module._DOWNLOADERS, "huggingface", download)
    source = {
        "dataset": "owner/name",
        "split": "train",
        "revision": "main",
        "hub_priority": ["huggingface"],
        "cache_dir": str(tmp_path / "datasets"),
    }

    first = dataset_resource_module.acquire_dataset_artifact(source)
    second = dataset_resource_module.acquire_dataset_artifact(source)

    assert downloads == ["commit-a", "commit-b"]
    assert first.path != second.path
    assert first.resolved_revision == "commit-a"
    assert second.resolved_revision == "commit-b"


@pytest.mark.parametrize(
    "repository",
    ("../../outside", "owner/" + "x" * 512, "owner/line\nbreak"),
)
def test_hub_dataset_repository_is_opaque_cache_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repository: str
) -> None:
    cache_root = tmp_path / "datasets"

    def download(source, destination):
        (destination / "data.jsonl").write_text('{"id":"one"}\n', encoding="utf-8")
        return str(source["resolved_revision"])

    monkeypatch.setitem(dataset_resource_module._DOWNLOADERS, "huggingface", download)

    cached = dataset_resource_module.acquire_dataset_artifact(
        {
            "dataset": repository,
            "split": "train",
            "revision": "main",
            "hub_priority": ["huggingface"],
            "cache_dir": str(cache_root),
        }
    )

    assert cached.path.resolve().is_relative_to(cache_root.resolve())
    assert repository not in cached.path.as_posix()


def test_hub_dataset_cache_reacquires_corrupted_content_without_deleting_generation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    downloads = 0

    def download(source, destination):
        nonlocal downloads
        downloads += 1
        (destination / "data.jsonl").write_text('{"id":"one"}\n', encoding="utf-8")
        return str(source["resolved_revision"])

    monkeypatch.setitem(dataset_resource_module._DOWNLOADERS, "huggingface", download)
    source = {
        "dataset": "owner/name",
        "split": "train",
        "revision": "main",
        "hub_priority": ["huggingface"],
        "cache_dir": str(tmp_path / "datasets"),
    }

    first = dataset_resource_module.acquire_dataset_artifact(source)
    first.path.write_text('{"id":"corrupted"}\n', encoding="utf-8")
    second = dataset_resource_module.acquire_dataset_artifact(source)

    assert downloads == 2
    assert first.path != second.path
    assert first.path.read_text(encoding="utf-8") == '{"id":"corrupted"}\n'
    assert second.path.read_text(encoding="utf-8") == '{"id":"one"}\n'


def test_hub_dataset_cache_reports_every_failed_hub(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    private_path = tmp_path / "private-dataset-cache"

    def fail(_source, _destination):
        raise RuntimeError(f"offline at {private_path}?token=secret-value")

    monkeypatch.setitem(dataset_resource_module._DOWNLOADERS, "modelscope", fail)
    monkeypatch.setitem(dataset_resource_module._DOWNLOADERS, "huggingface", fail)

    with pytest.raises(ValueError) as captured:
        dataset_resource_module.acquire_dataset_artifact(
            {
                "dataset": "owner/unreachable",
                "split": "train",
                "revision": "0123456789abcdef",
                "hub_priority": ["modelscope", "huggingface"],
                "cache_dir": str(tmp_path / "datasets"),
            }
        )

    message = str(captured.value)
    assert "hub=modelscope repo_identity=" in message
    assert "hub=huggingface repo_identity=" in message
    assert message.count("requested_revision_identity=") == 2
    assert message.count("stage=download error=RuntimeError") == 2
    assert "owner/unreachable" not in message
    assert "0123456789abcdef" not in message
    assert "private-dataset-cache" not in message
    assert "secret-value" not in message


def test_modelscope_dataset_alias_without_commit_evidence_falls_back_before_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    class HubApi:
        def get_dataset_info(self, _repository, *, revision):
            calls.append(f"modelscope-resolve:{revision}")
            return {"Revision": revision}

    monkeypatch.setitem(sys.modules, "modelscope.hub.api", SimpleNamespace(HubApi=HubApi))
    monkeypatch.setitem(
        dataset_resource_module._REVISION_RESOLVERS,
        "modelscope",
        dataset_resource_module._resolve_modelscope_revision,
    )
    monkeypatch.setitem(
        dataset_resource_module._REVISION_RESOLVERS,
        "huggingface",
        lambda _repository, requested: ResolvedHubRevision(requested, "hf-commit"),
    )

    def modelscope_download(*_args):
        pytest.fail("ModelScope download must not run without immutable revision evidence")

    def huggingface_download(source, destination):
        calls.append(f"huggingface-download:{source['resolved_revision']}")
        (destination / "data.jsonl").write_text('{"id":"one"}\n', encoding="utf-8")
        return str(source["resolved_revision"])

    monkeypatch.setitem(dataset_resource_module._DOWNLOADERS, "modelscope", modelscope_download)
    monkeypatch.setitem(dataset_resource_module._DOWNLOADERS, "huggingface", huggingface_download)

    cached = dataset_resource_module.acquire_dataset_artifact(
        {
            "dataset": "owner/name",
            "split": "train",
            "revision": "master",
            "hub_priority": ["modelscope", "huggingface"],
            "cache_dir": str(tmp_path / "datasets"),
        }
    )

    assert calls == ["modelscope-resolve:master", "huggingface-download:hf-commit"]
    assert cached.hub == "huggingface"
    assert cached.requested_revision == "master"
    assert cached.resolved_revision == "hf-commit"


def test_huggingface_dataset_metadata_sha_is_streamed_and_persisted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    observed: list[str] = []

    class HfApi:
        def dataset_info(self, *, repo_id, revision):
            assert repo_id == "owner/name"
            assert revision == "main"
            return SimpleNamespace(
                sha="hf-dataset-commit",
                card_data=SimpleNamespace(license="apache-2.0"),
            )

    class Rows:
        def __iter__(self):
            yield {"id": "one"}
            yield {"id": "two"}

        def __len__(self):
            raise AssertionError("dataset materialization must not pre-size or list remote rows")

    def load_dataset(_dataset, _subset=None, **kwargs):
        observed.append(kwargs["revision"])
        return Rows()

    monkeypatch.setitem(
        sys.modules,
        "huggingface_hub",
        SimpleNamespace(HfApi=HfApi),
    )
    monkeypatch.setitem(
        sys.modules,
        "datasets",
        SimpleNamespace(load_dataset=load_dataset),
    )
    monkeypatch.setitem(
        dataset_resource_module._REVISION_RESOLVERS,
        "huggingface",
        dataset_resource_module._resolve_huggingface_revision,
    )
    monkeypatch.setitem(
        dataset_resource_module._DOWNLOADERS,
        "huggingface",
        dataset_resource_module._download_huggingface,
    )
    cached = dataset_resource_module.acquire_dataset_artifact(
        {
            "dataset": "owner/name",
            "subset": "main",
            "split": "train",
            "revision": "main",
            "hub_priority": ["huggingface"],
            "cache_dir": str(tmp_path / "datasets"),
        }
    )

    assert observed == ["hf-dataset-commit"]
    assert cached.requested_revision == "main"
    assert cached.resolved_revision == "hf-dataset-commit"
    assert cached.identity["license"] == "apache-2.0"


def test_modelscope_dataset_commit_id_is_downloaded_and_persisted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    observed: list[str] = []

    class HubApi:
        def get_dataset_info(self, _repository, *, revision):
            assert revision == "main"
            return {"CommitId": "ms-dataset-commit"}

    class MsDataset:
        @staticmethod
        def load(_dataset, **kwargs):
            observed.append(kwargs["version"])
            return iter([{"id": "one"}])

    monkeypatch.setitem(sys.modules, "modelscope.hub.api", SimpleNamespace(HubApi=HubApi))
    monkeypatch.setitem(sys.modules, "modelscope.msdatasets", SimpleNamespace(MsDataset=MsDataset))
    monkeypatch.setitem(
        dataset_resource_module._REVISION_RESOLVERS,
        "modelscope",
        dataset_resource_module._resolve_modelscope_revision,
    )
    monkeypatch.setitem(
        dataset_resource_module._DOWNLOADERS,
        "modelscope",
        dataset_resource_module._download_modelscope,
    )
    cached = dataset_resource_module.acquire_dataset_artifact(
        {
            "dataset": "owner/name",
            "split": "train",
            "revision": "main",
            "hub_priority": ["modelscope"],
            "cache_dir": str(tmp_path / "datasets"),
        }
    )

    assert observed == ["ms-dataset-commit"]
    assert cached.hub == "modelscope"
    assert cached.resolved_revision == "ms-dataset-commit"


def test_huggingface_reader_consumes_materialized_cache_without_remote_tail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def download(_source, destination):
        (destination / "data.jsonl").write_text(
            '{"id":"one"}\n{"id":"two"}\n', encoding="utf-8"
        )
        return "resolved-commit"

    monkeypatch.setitem(dataset_resource_module._DOWNLOADERS, "huggingface", download)
    source = _manifest(
        tmp_path,
        hub_priority=["huggingface"],
        cache_dir=str(tmp_path / "datasets"),
    )
    reader = HuggingFaceReader(loader=lambda *_args, **_kwargs: pytest.fail("remote loader used"))

    reader.prepare_source(source)
    records = list(reader.read(source))

    assert [record.value["id"] for record in records] == ["one", "two"]
    assert len(reader.source_dependencies(source)) == 1
    assert records[0].source_ref.startswith("huggingface://openai/gsm8k/main/test@resolved-commit")
