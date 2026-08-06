from __future__ import annotations

import json
from pathlib import Path

import pytest

from perf_benchmark.application.dataset_assembly import resolve_dataset_assembly_plan
from perf_benchmark.config import DatasetConfig, FixedConcurrencyConfig
from perf_benchmark.datasets.io.readers import DatasetReadError, HuggingFaceReader
from perf_benchmark.datasets.pipeline.composition import build_dataset_components


def test_hub_id_is_routed_to_official_sdk_reader(tmp_path: Path) -> None:
    config = DatasetConfig(
        path=Path("openai/gsm8k"),
        subset="main",
        split="test",
        normalizer={"kind": "gsm8k"},
        work_dir=tmp_path / "work",
    )

    plan = resolve_dataset_assembly_plan(config, FixedConcurrencyConfig(concurrency=1))

    assert isinstance(build_dataset_components(plan).reader, HuggingFaceReader)


def test_local_json_is_not_treated_as_hub_descriptor(tmp_path: Path) -> None:
    source = tmp_path / "source.json"
    source.write_text('{"id":"one"}', encoding="utf-8")
    config = DatasetConfig(
        path=source,
        normalizer={"kind": "openai-messages"},
        work_dir=tmp_path / "work",
    )

    plan = resolve_dataset_assembly_plan(config, FixedConcurrencyConfig(concurrency=1))

    assert plan.reader.name == "json"


def test_legacy_hub_descriptor_is_rejected(tmp_path: Path) -> None:
    source = tmp_path / "legacy.json"
    source.write_text(
        json.dumps(
            {
                "dataset": "openai/gsm8k",
                "subset": "main",
                "split": "test",
                "revision": "0123456789abcdef",
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(DatasetReadError, match="legacy inline Hub Dataset descriptors"):
        HuggingFaceReader().prepare_source(source)
