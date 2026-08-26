from pathlib import Path

import pytest

from perf_benchmark.datasets.presets import (
    built_in_dataset_presets,
    expand_dataset_preset,
    resolve_dataset_preset,
)
from perf_benchmark.datasets.recipes.catalog import DATASET_RECIPES
from perf_benchmark.plugins import register
from perf_benchmark.plugins.catalog import IndependentPluginCatalog
from perf_benchmark.plugins.contracts import DefinitionCompileContext


def _catalog() -> IndependentPluginCatalog:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    return catalog


def test_built_in_presets_bind_mapped_profile_identities() -> None:
    presets = {item.name: item for item in built_in_dataset_presets()}
    assert set(presets) == set(DATASET_RECIPES)
    assert presets["gsm8k"].profile == "gsm8k"
    assert presets["gsm8k"].path is None


def test_unknown_preset_fails_before_io() -> None:
    with pytest.raises(ValueError, match="unknown Dataset Preset"):
        resolve_dataset_preset("not-a-corpus")


def test_expand_preset_fills_omitted_profile_and_keeps_explicit_path(tmp_path: Path) -> None:
    source = tmp_path / "records.jsonl"
    path, profile = expand_dataset_preset("gsm8k", str(source), None)
    assert profile == "gsm8k"
    assert path == str(source)


def test_explicit_profile_overrides_preset() -> None:
    _path, profile = expand_dataset_preset("gsm8k", None, "openqa")
    assert profile == "openqa"


def test_jsonl_factory_records_preset_and_expanded_profile(tmp_path: Path) -> None:
    catalog = _catalog()
    source = tmp_path / "records.jsonl"
    source.write_text("{}\n", encoding="utf-8")
    activation = catalog.activate(
        {
            "name": "dataset",
            "plugin": "builtin/jsonl-dataset",
            "config": {
                "preset": "gsm8k",
                "path": str(source),
                "work_dir": str(tmp_path / "work"),
            },
        },
        expected_scope="run",
    )
    provider = catalog.create_provider(
        activation, "dataset", DefinitionCompileContext(tmp_path / "facts.sqlite")
    )
    assert provider.preset == "gsm8k"
    assert provider.profile == "gsm8k"
    assert provider.path == source


def test_unknown_preset_fails_during_activation(tmp_path: Path) -> None:
    catalog = _catalog()
    with pytest.raises(ValueError, match="unknown Dataset Preset"):
        catalog.activate(
            {
                "name": "dataset",
                "plugin": "builtin/jsonl-dataset",
                "config": {
                    "preset": "not-a-corpus",
                    "path": str(tmp_path / "records.jsonl"),
                    "work_dir": str(tmp_path / "work"),
                },
            },
            expected_scope="run",
        )


def test_tokenizer_random_rejects_preset_that_would_bind_a_profile(tmp_path: Path) -> None:
    catalog = _catalog()
    activation = catalog.activate(
        {
            "name": "generated-dataset",
            "plugin": "builtin/jsonl-dataset",
            "config": {
                "preset": "gsm8k",
                "generation": {
                    "kind": "tokenizer-random",
                    "input_kind": "chat",
                    "count": 3,
                    "input_tokens": {"distribution": "constant", "value": 8},
                    "requested_output_tokens": {
                        "distribution": "constant",
                        "value": 4,
                    },
                },
                "tokenizer": {"path": "repository/tokenizer"},
                "work_dir": str(tmp_path / "work"),
            },
        },
        expected_scope="run",
    )
    with pytest.raises(ValueError, match="tokenizer-random forbids Profile bindings"):
        catalog.create_provider(
            activation, "dataset", DefinitionCompileContext(tmp_path / "facts.sqlite")
        )
