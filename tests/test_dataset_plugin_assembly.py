from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import BaseModel, ValidationError

from perf_benchmark.application.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.application.dataset_assembly import resolve_dataset_assembly_plan
from perf_benchmark.config import (
    DatasetConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    HuggingFaceSourceConfig,
    LocalTokenizerConfig,
)
from perf_benchmark.core.resource_identity import ResolvedHubRevision
from perf_benchmark.resources.artifacts import DownloadedArtifact
from perf_benchmark.resources.datasets import DatasetArtifactAdapter


def _updated(dataset: DatasetConfig, **updates) -> DatasetConfig:
    values = dataset.model_dump(mode="python")
    values.update(updates)
    return DatasetConfig.model_validate(values)


def test_dataset_assembly_requires_adapter_and_expands_reader_and_builder_defaults(
    tmp_path: Path,
) -> None:
    source = tmp_path / "requests.jsonl"
    source.touch()

    with pytest.raises(ValidationError, match="adapter"):
        DatasetConfig(path=source, work_dir=tmp_path / "work")

    independent = DatasetConfig(
        path=source,
        work_dir=tmp_path / "work",
        adapter={"kind": "openai-messages"},
    )
    independent_plan = resolve_dataset_assembly_plan(
        independent, FixedConcurrencyConfig(concurrency=1)
    )

    assert [binding.name for binding in independent_plan.bindings] == [
        "jsonl",
        "openai-messages",
        "independent-request",
    ]
    assert [binding.category for binding in independent_plan.bindings] == [
        "dataset-reader",
        "record-adapter",
        "workload-builder",
    ]

    conversation = DatasetConfig(
        path=source,
        work_dir=tmp_path / "work",
        adapter={"kind": "sharegpt-multi"},
    )
    conversation_plan = resolve_dataset_assembly_plan(
        conversation,
        FixedActiveSessionsConfig(
            active_sessions=1,
            max_in_flight_requests=1,
            think_time={"kind": "zero"},
            context={"kind": "recorded"},
        ),
    )

    assert conversation_plan.builder.name == "conversation-trace"


def test_dataset_assembly_rejects_workload_without_unit_kind_capability(
    tmp_path: Path,
) -> None:
    class UnknownWorkload(BaseModel):
        kind: str = "unknown-workload"

    source = tmp_path / "requests.jsonl"
    source.touch()
    dataset = DatasetConfig(
        path=source,
        work_dir=tmp_path / "work",
        adapter={"kind": "openai-messages"},
    )

    with pytest.raises(ValueError, match="unknown workload-controller plugin.*unknown-workload"):
        resolve_dataset_assembly_plan(dataset, UnknownWorkload())


@pytest.mark.parametrize(
    "reader_kind",
    [
        "json",
        "jsonl",
        "json-array",
        "directory",
        "csv",
        "xlsx",
        "parquet",
        "arrow",
        "huggingface",
        "synthetic-token",
    ],
)
def test_dataset_assembly_resolves_every_existing_reader_plugin(
    tmp_path: Path, reader_kind: str
) -> None:
    dataset = DatasetConfig(
        path=tmp_path / "source-does-not-need-probing",
        work_dir=tmp_path / "work",
        reader={"kind": reader_kind},
        adapter={"kind": "openai-messages"},
    )

    plan = resolve_dataset_assembly_plan(dataset, FixedConcurrencyConfig(concurrency=1))

    assert plan.reader.name == reader_kind


@pytest.mark.parametrize(
    "adapter_kind",
    [
        "openai-messages",
        "openai-completions",
        "openai-embeddings",
        "openai-rerank",
        "openai-audio",
        "alpaca",
        "gsm8k",
        "humaneval",
        "longalpaca",
        "longbench_v1",
        "mbpp",
        "math500",
        "openqa",
        "sharegpt-single",
    ],
)
def test_dataset_assembly_resolves_existing_independent_adapter_plugins(
    tmp_path: Path, adapter_kind: str
) -> None:
    dataset = DatasetConfig(
        path=tmp_path / "source.jsonl",
        work_dir=tmp_path / "work",
        reader={"kind": "jsonl"},
        adapter={"kind": adapter_kind},
    )

    plan = resolve_dataset_assembly_plan(dataset, FixedConcurrencyConfig(concurrency=1))

    assert plan.adapter.name == adapter_kind


@pytest.mark.parametrize(
    "adapter_kind", ["openai-messages", "sharegpt-multi", "loogle", "openai-conversation"]
)
def test_dataset_assembly_resolves_existing_conversation_adapter_plugins(
    tmp_path: Path, adapter_kind: str
) -> None:
    dataset = DatasetConfig(
        path=tmp_path / "source.jsonl",
        work_dir=tmp_path / "work",
        reader={"kind": "jsonl"},
        adapter={"kind": adapter_kind},
    )
    workload = FixedActiveSessionsConfig(
        active_sessions=1,
        max_in_flight_requests=1,
        think_time={"kind": "zero"},
        context={"kind": "recorded"},
    )

    plan = resolve_dataset_assembly_plan(dataset, workload)

    assert plan.adapter.name == adapter_kind


def test_dataset_config_rejects_removed_preprocessing_fields(tmp_path: Path) -> None:
    source = tmp_path / "requests.jsonl"
    source.touch()
    with pytest.raises(ValidationError, match="transforms"):
        DatasetConfig(
            path=source,
            work_dir=tmp_path / "work",
            adapter={"kind": "openai-messages"},
            transforms=({"kind": "fixed-output-tokens", "output_tokens": 64},),
        )


def test_dataset_assembly_prepares_deterministic_plugin_identity(tmp_path: Path) -> None:
    source = tmp_path / "requests.jsonl"
    source.write_text(
        '{"messages":[{"role":"user","content":"hello"}]}\n',
        encoding="utf-8",
    )
    workload = FixedConcurrencyConfig(concurrency=1)
    dataset = DatasetConfig(
        path=source,
        work_dir=tmp_path / "work",
        adapter={"kind": "openai-messages"},
    )

    first_scope = PreparedDatasetScope.acquire(dataset, workload)
    repeated_scope = PreparedDatasetScope.acquire(dataset, workload)
    first = first_scope.prepared
    repeated = repeated_scope.prepared

    assert repeated.snapshot_id == first.snapshot_id
    assert repeated.manifest.diagnostics.cache_status == "hit"
    assert [item["category"] for item in first.manifest.plugin_bindings] == [
        "dataset-reader",
        "record-adapter",
        "workload-builder",
    ]

    first_scope.release()
    repeated_scope.release()


def test_dataset_assembly_preserves_mt_bench_context_requirement(tmp_path: Path) -> None:
    dataset = DatasetConfig(
        path=tmp_path / "mt-bench.jsonl",
        work_dir=tmp_path / "work",
        reader={"kind": "jsonl"},
        adapter={"kind": "mt-bench"},
    )
    recorded = FixedActiveSessionsConfig(
        active_sessions=1,
        max_in_flight_requests=1,
        think_time={"kind": "zero"},
        context={"kind": "recorded"},
    )
    append_actual = FixedActiveSessionsConfig(
        active_sessions=1,
        max_in_flight_requests=1,
        think_time={"kind": "zero"},
        context={"kind": "append-actual-output"},
    )

    with pytest.raises(ValueError, match="requires workload context.*append-actual-output"):
        resolve_dataset_assembly_plan(dataset, recorded)

    assert resolve_dataset_assembly_plan(dataset, append_actual).adapter.name == "mt-bench"


def test_dataset_assembly_freezes_tokenizer_fingerprint_in_plugin_binding(
    tmp_path: Path,
) -> None:
    source = tmp_path / "mapped.jsonl"
    source.touch()
    tokenizer = tmp_path / "tokenizer"
    tokenizer.mkdir()
    dataset = DatasetConfig(
        path=source,
        work_dir=tmp_path / "work",
        adapter={"kind": "gsm8k"},
        tokenizer=LocalTokenizerConfig(
            path=tokenizer,
            fingerprint="sha256:first",
        ),
    )
    workload = FixedConcurrencyConfig(concurrency=1)

    first = resolve_dataset_assembly_plan(dataset, workload)
    second = resolve_dataset_assembly_plan(
        _updated(
            dataset,
            tokenizer=dataset.tokenizer.model_copy(
                update={"fingerprint": "sha256:second"}
            ),
        ),
        workload,
    )

    assert first.adapter.config["tokenizer"]["fingerprint"] == "sha256:first"
    assert second.adapter.config["tokenizer"]["fingerprint"] == "sha256:second"
    assert first.adapter.as_dict() != second.adapter.as_dict()


def test_dataset_plugin_fields_fail_during_config_parsing(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="adapter.*unexpected|unexpected"):
        DatasetConfig(
            path=tmp_path / "source.jsonl",
            work_dir=tmp_path / "work",
            adapter={"kind": "openai-messages", "unexpected": True},
        )


def test_inline_huggingface_source_prepares_without_invalid_config_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def resolve(_repository: str, requested: str) -> ResolvedHubRevision:
        return ResolvedHubRevision(requested, "abcdef0123456789", "apache-2.0")

    def download(source, destination):
        assert source["resolved_revision"] == "abcdef0123456789"
        (destination / "data.jsonl").write_text(
            '{"messages":[{"role":"user","content":"hello"}]}\n',
            encoding="utf-8",
        )
        return "abcdef0123456789"

    monkeypatch.setattr(
        DatasetArtifactAdapter,
        "resolve",
        lambda self, hub, request: resolve(request.resource_id, request.requested_revision),
    )
    monkeypatch.setattr(
        DatasetArtifactAdapter,
        "download",
        lambda self, hub, request, evidence, destination: DownloadedArtifact(
            destination,
            download({**self.source, "resolved_revision": evidence.resolved_revision}, destination),
        ),
    )
    dataset = DatasetConfig(
        work_dir=tmp_path / "work",
        reader={"kind": "huggingface"},
        adapter={"kind": "openai-messages"},
        huggingface=HuggingFaceSourceConfig(
            dataset="owner/name",
            split="train",
            revision="0123456789abcdef",
            cache_dir=tmp_path / "runtime-datasets",
        ),
    )

    scope = PreparedDatasetScope.acquire(
        dataset, FixedConcurrencyConfig(concurrency=1)
    )
    prepared = scope.prepared

    assert prepared.manifest.unit_count == 1
    assert prepared.manifest.plugin_bindings[0]["name"] == "huggingface"
    scope.release()
