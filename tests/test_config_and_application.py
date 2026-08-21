from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from perf_benchmark.config import (
    DatasetConfig,
    MetadataConfig,
    TargetConfig,
    load_effective_config,
)
from perf_benchmark.config.loader import parse_config_value
from perf_benchmark.scheduling.models import AppendActualOutputContextConfig


def _write_config(path: Path, dataset_path: Path, result_path: Path) -> None:
    path.write_text(
        f'''
benchmark:
  fact_store:
    database: {result_path}
activations:
  - name: corpus
    plugin: builtin/jsonl-dataset
    config:
      path: {dataset_path}
      work_dir: {path.parent / "work"}
      profile: openai-messages
  - name: load
    plugin: builtin/fixed-concurrency
    config:
      concurrency: 2
      measured_candidates_count: 1
  - name: api
    plugin: builtin/openai-chat
    config:
      base_url: http://127.0.0.1:8000
      model: model-a
      stream: false
''',
        encoding="utf-8",
    )


def test_yaml_load_and_override_are_typed(tmp_path: Path) -> None:
    dataset = tmp_path / "data.jsonl"
    dataset.write_text("", encoding="utf-8")
    config_path = tmp_path / "config.yaml"
    _write_config(config_path, dataset, tmp_path / "result.db")

    config = load_effective_config(
        config_path,
        overrides=[
            "activations.1.config.concurrency=4",
            "activations.1.config.max_duration=2s",
            "activations.2.config.stream=true",
        ],
    )

    assert config.trials.kind == "closed-loop"
    assert config.trials.concurrencies == (4,)
    assert config.trials.max_duration_seconds == 2
    assert config.target.protocol.stream is True
    assert config.dataset.path == dataset


def test_config_file_rejects_non_yaml_extensions_and_custom_tags(tmp_path: Path) -> None:
    toml = tmp_path / "config.toml"
    toml.write_text("seed = 2024", encoding="utf-8")
    with pytest.raises(ValueError, match=".yaml or .yml"):
        load_effective_config(toml)

    unsafe = tmp_path / "unsafe.yaml"
    unsafe.write_text("seed: !unsafe 2024", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid YAML configuration"):
        load_effective_config(unsafe)


@pytest.mark.parametrize("value", ("2026-08-17", "!!binary YQ==", "!!set {a: null}"))
def test_yaml_values_reject_non_data_types(value: str) -> None:
    with pytest.raises(ValueError, match="must be a mapping, list, string, number"):
        parse_config_value(value)


def test_target_api_key_is_rejected_from_reproducible_config() -> None:
    with pytest.raises(ValidationError, match="api_key"):
        TargetConfig(base_url="http://localhost", model="m", api_key="secret")


def test_target_rejects_credential_headers_from_reproducible_config() -> None:
    with pytest.raises(ValidationError, match="credential header"):
        TargetConfig(
            base_url="http://localhost", extra_headers={"X-API-Key": "secret"}
        )

    assert TargetConfig(
        base_url="http://localhost", extra_headers={"X-Tenant": "benchmark"}
    ).extra_headers == {"X-Tenant": "benchmark"}


def test_metadata_uses_cpu_and_rejects_removed_legacy_fields() -> None:
    metadata = MetadataConfig(
        cpu="Intel Xeon Platinum 8468V",
        gpu="NVIDIA H20",
        gpu_count=8,
        replica_count=2,
        engine="vllm",
        engine_params={"enable_prefix_caching": True},
        software_info={"version": "0.10.1"},
        hardware_info={"memory_gb": 96},
    )

    assert metadata.model_dump() == {
        "cpu": "Intel Xeon Platinum 8468V",
        "gpu": "NVIDIA H20",
        "gpu_count": 8,
        "replica_count": 2,
        "engine_params": {"enable_prefix_caching": True},
        "engine": "vllm",
        "software_info": {"version": "0.10.1"},
        "hardware_info": {"memory_gb": 96},
    }
    for removed in ("case_id", "arch", "gpu_num", "replicas", "backend", "other_params"):
        with pytest.raises(ValidationError, match=removed):
            MetadataConfig.model_validate({removed: "legacy"})


def test_dataset_memory_sub_budgets_must_fit_total_budget(tmp_path: Path) -> None:
    valid = DatasetConfig(
        path=tmp_path / "data.jsonl",
        profile="openai-messages",
        work_dir=tmp_path / "work",
        memory_budget_mb=16,
        prefetch_mb=12,
    )
    assert valid.memory_budget_mb == 16

    with pytest.raises(ValidationError, match="memory budget"):
        DatasetConfig(
            path=tmp_path / "data.jsonl",
            profile="openai-messages",
            work_dir=tmp_path / "work",
            memory_budget_mb=16,
            prefetch_mb=13,
        )


def test_dataset_loading_exposes_only_memory_budget_and_optional_format(
    tmp_path: Path,
) -> None:
    dataset = DatasetConfig(
        path=tmp_path / "records",
        format="jsonl",
        profile="openai-messages",
        work_dir=tmp_path / "work",
    )

    assert dataset.format == "jsonl"
    assert "ingest_batch_rows" not in DatasetConfig.model_fields
    assert "ingest_batch_bytes" not in DatasetConfig.model_fields
    for retired in ("ingest_batch_rows", "ingest_batch_bytes"):
        with pytest.raises(ValidationError, match=retired):
            DatasetConfig.model_validate(
                {
                    "path": tmp_path / "records.jsonl",
                    "profile": "openai-messages",
                    "work_dir": tmp_path / "work",
                    retired: 1,
                }
            )


def test_scheduler_memory_limits_use_canonical_mb_configuration(tmp_path: Path) -> None:
    dataset = DatasetConfig(
        path=tmp_path / "data.jsonl",
        profile="openai-messages",
        work_dir=tmp_path / "work",
        prefetch_mb=8,
    )
    context = AppendActualOutputContextConfig(max_mb=2)

    assert dataset.model_dump()["prefetch_mb"] == 8
    assert context.model_dump()["max_mb"] == 2
    assert "prefetch_bytes" not in dataset.model_dump()
    assert "max_bytes" not in context.model_dump()


def test_retired_scheduler_byte_limits_are_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="prefetch_bytes"):
        DatasetConfig(
            path=tmp_path / "data.jsonl",
            profile="openai-messages",
            work_dir=tmp_path / "work",
            prefetch_bytes=1024,
        )
    with pytest.raises(ValidationError, match="max_bytes"):
        AppendActualOutputContextConfig(max_bytes=1024)


@pytest.mark.parametrize("invalid", ["2", True])
def test_scheduler_memory_limits_reject_coercive_values(
    tmp_path: Path, invalid
) -> None:
    with pytest.raises(ValidationError):
        DatasetConfig(
            path=tmp_path / "data.jsonl",
            profile="openai-messages",
            work_dir=tmp_path / "work",
            prefetch_mb=invalid,
        )


def test_scheduler_mb_limits_stay_strict_when_configs_are_copied(tmp_path: Path) -> None:
    dataset = DatasetConfig(
        path=tmp_path / "data.jsonl",
        profile="openai-messages",
        work_dir=tmp_path / "work",
        prefetch_mb=8,
    )
    context = AppendActualOutputContextConfig(max_mb=2)

    with pytest.raises(ValidationError):
        dataset.prefetch_mb = 16
    with pytest.raises(ValidationError):
        context.max_mb = 4
    assert dataset.model_copy(update={"prefetch_mb": 16}).prefetch_mb == 16
    assert context.model_copy(update={"max_mb": 4}).max_mb == 4
    with pytest.raises(ValueError, match="too large"):
        dataset.model_copy(update={"prefetch_mb": 1e308})
    with pytest.raises(ValueError, match="too large"):
        context.model_copy(update={"max_mb": 1e308})


def test_conversation_partition_configuration_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        DatasetConfig(
            path=tmp_path / "data.jsonl",
            profile="openai-messages",
            work_dir=tmp_path / "work",
            conversation_partition={"kind": "user-idle-gap", "idle_gap_seconds": 10},
        )
    with pytest.raises(ValidationError):
        DatasetConfig(
            path=tmp_path / "data.jsonl",
            profile="openai-messages",
            work_dir=tmp_path / "work",
            conversation_partition={"kind": "conversation-key"},
        )
