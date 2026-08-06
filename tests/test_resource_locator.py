from __future__ import annotations

from pathlib import Path

import pytest

from perf_benchmark.core.errors import AcquisitionAttempt, ResourceAttemptsError
from perf_benchmark.core.resource_locator import (
    HUB_PROVIDER_CHAIN,
    ResourceLocatorError,
    local_fallback_guidance,
    locate_resource,
)
from perf_benchmark.resources.artifacts import RuntimeArtifactRequest
from perf_benchmark.config.loader import load_effective_config
from perf_benchmark.application.dataset_assembly import (
    resolve_dataset_assembly_plan,
    resolve_dataset_assembly_source,
)
from perf_benchmark.config import DatasetConfig, FixedConcurrencyConfig


def test_existing_relative_resource_wins_over_same_shaped_hub_id(
    tmp_path: Path,
) -> None:
    local = tmp_path / "owner" / "name"
    local.mkdir(parents=True)

    located = locate_resource("owner/name", base_dir=tmp_path)

    assert located.kind == "local"
    assert located.path == local.resolve()
    assert located.provider_chain == ()


@pytest.mark.parametrize(
    "locator",
    (
        "/missing/dataset.jsonl",
        "./missing/dataset",
        "../missing/dataset",
        "missing/dataset.jsonl",
        "snapshots/main/data",
    ),
)
def test_missing_explicit_local_resource_never_becomes_hub_id(
    tmp_path: Path, locator: str
) -> None:
    with pytest.raises(ResourceLocatorError, match="explicit local path does not exist") as raised:
        locate_resource(locator, base_dir=tmp_path)

    assert raised.value.facts.stage == "resource_locator"
    assert raised.value.facts.fallback == "specify-existing-local-path"


def test_namespace_name_uses_one_fixed_provider_chain(tmp_path: Path) -> None:
    located = locate_resource("moonshotai/PerceptionBench", base_dir=tmp_path)

    assert located.kind == "hub"
    assert located.resource_id == "moonshotai/PerceptionBench"
    assert located.provider_chain == HUB_PROVIDER_CHAIN == (
        "huggingface",
        "modelscope",
    )

    request = RuntimeArtifactRequest(
        kind="dataset",
        resource_id=located.resource_id,
        requested_revision="default",
        cache_root=tmp_path / "cache",
    )
    assert request.hubs == HUB_PROVIDER_CHAIN


def test_local_resource_requires_no_provider_packages(tmp_path: Path) -> None:
    local = tmp_path / "offline" / "dataset.jsonl"
    local.parent.mkdir()
    local.write_text("{}\n", encoding="utf-8")

    located = locate_resource(local)

    assert located.path == local.resolve()
    assert located.resource_id is None
    assert located.provider_chain == ()


def test_config_loader_preserves_hub_id_but_resolves_existing_relative_path(
    tmp_path: Path,
) -> None:
    local = tmp_path / "local" / "dataset.jsonl"
    local.parent.mkdir()
    local.write_text("{}\n", encoding="utf-8")
    config_path = tmp_path / "case.toml"
    config_path.write_text(
        """
[target]
base_url = "http://localhost"

[dataset]
path = "owner/name"
work_dir = "work"
normalizer = { kind = "openai-messages" }

[workload]
kind = "fixed-concurrency"
concurrency = 1

[results]
database = "results.db"
""",
        encoding="utf-8",
    )

    hub = load_effective_config(config_path)
    local_config = load_effective_config(
        config_path,
        direct_overrides=(("dataset.path", "local/dataset.jsonl"),),
    )

    assert hub.dataset.path == Path("owner/name")
    assert local_config.dataset.path == local.resolve()


def test_unmatched_private_model_guidance_requires_explicit_local_tokenizer(
) -> None:
    assert "explicit local tokenizer path" in local_fallback_guidance("tokenizer")


def test_failed_provider_chain_has_actionable_local_fallback() -> None:
    error = ResourceAttemptsError(
        (
            AcquisitionAttempt("huggingface", "resolve", "resource_acquisition_error"),
            AcquisitionAttempt("modelscope", "resolve", "resource_acquisition_error"),
        ),
        resource_kind="dataset",
    )

    assert "download the dataset" in str(error)
    assert "explicit local dataset path" in str(error)


def test_dataset_assembly_routes_hub_locator_without_user_provider_config(
    tmp_path: Path,
) -> None:
    dataset = DatasetConfig(
        path=Path("openai/gsm8k"),
        normalizer={"kind": "gsm8k"},
        work_dir=tmp_path / "work",
    )

    plan = resolve_dataset_assembly_plan(
        dataset, FixedConcurrencyConfig(concurrency=1)
    )
    source = resolve_dataset_assembly_source(dataset)

    assert plan.reader.name == "huggingface"
    assert source.is_file()
    assert '"dataset":"openai/gsm8k"' in source.read_text(encoding="utf-8")
    assert '"provider_chain":["huggingface","modelscope"]' in source.read_text(
        encoding="utf-8"
    )


def test_dataset_assembly_rejects_missing_explicit_local_path(tmp_path: Path) -> None:
    dataset = DatasetConfig(
        path=tmp_path / "missing.jsonl",
        normalizer={"kind": "openai-messages"},
        work_dir=tmp_path / "work",
    )

    with pytest.raises(ResourceLocatorError, match="explicit local path does not exist"):
        resolve_dataset_assembly_source(dataset)
