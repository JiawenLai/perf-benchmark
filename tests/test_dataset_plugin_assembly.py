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
    LocalTokenizerConfig,
)


def _updated(dataset: DatasetConfig, **updates) -> DatasetConfig:
    values = dataset.model_dump(mode="python")
    values.update(updates)
    return DatasetConfig.model_validate(values)


def test_dataset_assembly_requires_normalizer_and_expands_reader_and_builder_defaults(
    tmp_path: Path,
) -> None:
    source = tmp_path / "requests.jsonl"
    source.touch()

    with pytest.raises(ValidationError, match="normalizer"):
        DatasetConfig(path=source, work_dir=tmp_path / "work")

    independent = DatasetConfig(
        path=source,
        work_dir=tmp_path / "work",
        normalizer={"kind": "openai-messages"},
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
        "record-normalizer",
        "workload-builder",
    ]

    conversation = DatasetConfig(
        path=source,
        work_dir=tmp_path / "work",
        normalizer={"kind": "sharegpt-multi"},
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


def test_dataset_plan_freezes_record_normalizer_contract(tmp_path: Path) -> None:
    source = tmp_path / "requests.jsonl"
    source.touch()
    plan = resolve_dataset_assembly_plan(
        DatasetConfig(
            path=source,
            work_dir=tmp_path / "work",
            normalizer={"kind": "openai-messages"},
        ),
        FixedConcurrencyConfig(concurrency=1),
    )

    assert plan.normalizer.category == "record-normalizer"
    assert plan.normalizer.name == "openai-messages"
    assert plan.normalizer.capabilities == {
        "contract": "arrow-record-batch-v1",
        "input_kinds": ("chat",),
        "unit_kinds": ("independent", "conversation"),
        "tokenizer": False,
        "shared_prefix": False,
        "required_context": None,
        "media_kinds": ("image", "audio", "video"),
        "allows_record_filtering": False,
        "unexpected_error_policy": "terminal",
    }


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
        normalizer={"kind": "openai-messages"},
    )

    with pytest.raises(ValueError, match="unknown workload-controller plugin.*unknown-workload"):
        resolve_dataset_assembly_plan(dataset, UnknownWorkload())


@pytest.mark.parametrize(
    ("filename", "reader_kind"),
    [
        ("source.json", "json"),
        ("source.jsonl", "jsonl"),
        ("source.csv", "csv"),
        ("source.xlsx", "xlsx"),
        ("source.parquet", "parquet"),
        ("source.arrow", "arrow"),
    ],
)
def test_dataset_assembly_infers_file_reader_plugins(
    tmp_path: Path, filename: str, reader_kind: str
) -> None:
    dataset = DatasetConfig(
        path=tmp_path / filename,
        work_dir=tmp_path / "work",
        normalizer={"kind": "openai-messages"},
    )

    plan = resolve_dataset_assembly_plan(dataset, FixedConcurrencyConfig(concurrency=1))

    assert plan.reader.name == reader_kind


def test_dataset_assembly_infers_directory_hub_and_generation_readers(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "records"
    directory.mkdir()
    base = {"work_dir": tmp_path / "work", "normalizer": {"kind": "openai-messages"}}
    workload = FixedConcurrencyConfig(concurrency=1)

    local = resolve_dataset_assembly_plan(
        DatasetConfig(path=directory, **base), workload
    )
    hub = resolve_dataset_assembly_plan(
        DatasetConfig(path="owner/name", **base), workload
    )
    generated = resolve_dataset_assembly_plan(
        DatasetConfig(
            generation={
                "kind": "explicit-synthetic",
                "count": 1,
                "input_tokens": {"distribution": "constant", "value": 8},
                "output_tokens": {"distribution": "constant", "value": 8},
            },
            **base,
        ),
        workload,
    )

    assert (local.reader.name, hub.reader.name, generated.reader.name) == (
        "directory",
        "huggingface",
        "synthetic-token",
    )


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
def test_dataset_assembly_resolves_existing_independent_normalizer_plugins(
    tmp_path: Path, adapter_kind: str
) -> None:
    dataset = DatasetConfig(
        path=tmp_path / "source.jsonl",
        work_dir=tmp_path / "work",
        normalizer={"kind": adapter_kind},
    )

    plan = resolve_dataset_assembly_plan(dataset, FixedConcurrencyConfig(concurrency=1))

    assert plan.normalizer.name == adapter_kind


@pytest.mark.parametrize(
    "adapter_kind", ["openai-messages", "sharegpt-multi", "loogle", "openai-conversation"]
)
def test_dataset_assembly_resolves_existing_conversation_normalizer_plugins(
    tmp_path: Path, adapter_kind: str
) -> None:
    dataset = DatasetConfig(
        path=tmp_path / "source.jsonl",
        work_dir=tmp_path / "work",
        normalizer={"kind": adapter_kind},
    )
    workload = FixedActiveSessionsConfig(
        active_sessions=1,
        max_in_flight_requests=1,
        think_time={"kind": "zero"},
        context={"kind": "recorded"},
    )

    plan = resolve_dataset_assembly_plan(dataset, workload)

    assert plan.normalizer.name == adapter_kind


def test_dataset_config_rejects_removed_preprocessing_fields(tmp_path: Path) -> None:
    source = tmp_path / "requests.jsonl"
    source.touch()
    with pytest.raises(ValidationError, match="transforms"):
        DatasetConfig(
            path=source,
            work_dir=tmp_path / "work",
            normalizer={"kind": "openai-messages"},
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
        normalizer={"kind": "openai-messages"},
    )

    first_scope = PreparedDatasetScope.acquire(dataset, workload)
    repeated_scope = PreparedDatasetScope.acquire(dataset, workload)
    first = first_scope.prepared
    repeated = repeated_scope.prepared

    assert repeated.snapshot_id == first.snapshot_id
    assert repeated.manifest.diagnostics.cache_status == "hit"
    assert [item["category"] for item in first.manifest.plugin_bindings] == [
        "dataset-reader",
        "record-normalizer",
        "workload-builder",
    ]

    first_scope.release()
    repeated_scope.release()


def test_dataset_assembly_preserves_mt_bench_context_requirement(tmp_path: Path) -> None:
    dataset = DatasetConfig(
        path=tmp_path / "mt-bench.jsonl",
        work_dir=tmp_path / "work",
        normalizer={"kind": "mt-bench"},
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

    assert resolve_dataset_assembly_plan(dataset, append_actual).normalizer.name == "mt-bench"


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
        normalizer={"kind": "gsm8k"},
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

    assert first.normalizer.config["tokenizer"]["fingerprint"] == "sha256:first"
    assert second.normalizer.config["tokenizer"]["fingerprint"] == "sha256:second"
    assert first.normalizer.as_dict() != second.normalizer.as_dict()


def test_dataset_plugin_fields_fail_during_config_parsing(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="normalizer.*unexpected|unexpected"):
        DatasetConfig(
            path=tmp_path / "source.jsonl",
            work_dir=tmp_path / "work",
            normalizer={"kind": "openai-messages", "unexpected": True},
        )


@pytest.mark.parametrize(
    "legacy_field",
    [
        {"adapter": {"kind": "openai-messages"}},
        {"reader": {"kind": "jsonl"}},
        {"huggingface": {"dataset": "owner/name"}},
    ],
)
def test_legacy_dataset_source_and_adapter_fields_are_rejected(
    tmp_path: Path, legacy_field: dict[str, object]
) -> None:
    with pytest.raises(ValidationError):
        DatasetConfig(
            path=tmp_path / "source.jsonl",
            work_dir=tmp_path / "work",
            normalizer={"kind": "openai-messages"},
            **legacy_field,
        )
