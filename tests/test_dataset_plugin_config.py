from pathlib import Path

import pytest

from perf_benchmark.datasets.preparation.profiles import (
    built_in_profile_definitions,
    dataset_plugin_id_for_profile,
)
from perf_benchmark.plugins import register
from perf_benchmark.plugins.catalog import IndependentPluginCatalog
from perf_benchmark.plugins.contracts import DefinitionCompileContext
from perf_benchmark.plugins.dataset.registry import (
    SELF_OWNED_PROFILE_NAMES,
    profile_dataset_descriptors,
)


def _catalog() -> IndependentPluginCatalog:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    return catalog


def test_each_profile_registers_exactly_one_dataset_plugin() -> None:
    profiles = {item.name: dataset_plugin_id_for_profile(item.name) for item in built_in_profile_definitions()}
    descriptors = {item.plugin: item for item in profile_dataset_descriptors()}
    auto = {
        plugin
        for name, plugin in profiles.items()
        if name not in SELF_OWNED_PROFILE_NAMES
    }
    assert set(descriptors) == auto
    catalog = _catalog()
    installed = {item["plugin"] for item in catalog.installed()}
    assert set(profiles.values()).issubset(installed)
    assert "generated-dataset" in installed
    assert "jsonl-dataset" not in installed
    for name in SELF_OWNED_PROFILE_NAMES:
        plugin = dataset_plugin_id_for_profile(name)
        source = next(item["source"] for item in catalog.installed() if item["plugin"] == plugin)
        package = {
            "openai-completions": "independent",
            "openai-embeddings": "independent",
            "openai-rerank": "independent",
            "openai-audio": "independent",
            "sharegpt-multi": "conversation",
            "mt-bench": "conversation",
            "loogle": "conversation",
            "openai-conversation": "conversation",
            "alpaca": "recipes",
            "gsm8k": "recipes",
            "humaneval": "recipes",
            "longalpaca": "recipes",
            "longbench_v1": "recipes",
            "mbpp": "recipes",
            "math500": "recipes",
            "openqa": "recipes",
            "sharegpt-single": "recipes",
        }.get(name, name.replace("-", "_"))
        assert source.startswith(f"perf_benchmark.plugins.dataset.{package}"), (
            name,
            source,
        )


def test_gsm8k_dataset_requires_path_without_profile_field(tmp_path: Path) -> None:
    catalog = _catalog()
    source = tmp_path / "records.jsonl"
    source.write_text("{}\n", encoding="utf-8")
    activation = catalog.activate(
        {
            "name": "dataset",
            "plugin": "gsm8k-dataset",
            "config": {
                "path": str(source),
                "work_dir": str(tmp_path / "work"),
            },
        },
        expected_scope="run",
    )
    provider = catalog.create_provider(
        activation, "dataset", DefinitionCompileContext(tmp_path / "facts.sqlite")
    )
    assert provider.profile == "gsm8k"
    assert provider.path == source
    assert provider.split == "train"
    assert provider.format is None


def test_gsm8k_dataset_accepts_hub_split(tmp_path: Path) -> None:
    catalog = _catalog()
    activation = catalog.activate(
        {
            "name": "dataset",
            "plugin": "gsm8k-dataset",
            "config": {
                "path": "openai/gsm8k",
                "split": "test",
                "work_dir": str(tmp_path / "work"),
            },
        },
        expected_scope="run",
    )
    provider = catalog.create_provider(
        activation, "dataset", DefinitionCompileContext(tmp_path / "facts.sqlite")
    )
    assert provider.split == "test"
    assert provider.profile == "gsm8k"


def test_dataset_plugin_rejects_profile_name_as_path(tmp_path: Path) -> None:
    catalog = _catalog()
    activation = catalog.activate(
        {
            "name": "dataset",
            "plugin": "openqa-dataset",
            "config": {
                "path": "openqa",
                "work_dir": str(tmp_path / "work"),
            },
        },
        expected_scope="run",
    )
    with pytest.raises(ValueError, match="not a source locator"):
        catalog.create_provider(
            activation, "dataset", DefinitionCompileContext(tmp_path / "facts.sqlite")
        )


def test_dataset_plugin_rejects_profile_and_preset_fields(tmp_path: Path) -> None:
    catalog = _catalog()
    with pytest.raises(ValueError, match="profile|preset|Extra"):
        catalog.activate(
            {
                "name": "dataset",
                "plugin": "gsm8k-dataset",
                "config": {
                    "path": str(tmp_path / "records.jsonl"),
                    "profile": "gsm8k",
                    "work_dir": str(tmp_path / "work"),
                },
            },
            expected_scope="run",
        )
    with pytest.raises(ValueError, match="preset|Extra"):
        catalog.activate(
            {
                "name": "dataset",
                "plugin": "gsm8k-dataset",
                "config": {
                    "preset": "gsm8k",
                    "path": str(tmp_path / "records.jsonl"),
                    "work_dir": str(tmp_path / "work"),
                },
            },
            expected_scope="run",
        )


def test_field_map_dataset_compiles_settings(tmp_path: Path) -> None:
    catalog = _catalog()
    activation = catalog.activate(
        {
            "name": "dataset",
            "plugin": "field-map-dataset",
            "config": {
                "path": str(tmp_path / "rows.jsonl"),
                "settings": {"prompt": "my-input", "answer": "my-output"},
                "work_dir": str(tmp_path / "work"),
            },
        },
        expected_scope="run",
    )
    provider = catalog.create_provider(
        activation, "dataset", DefinitionCompileContext(tmp_path / "facts.sqlite")
    )
    assert provider.profile == "field-map"
    assert provider.profile_settings["prompt"] == "my-input"


def test_generated_dataset_rejects_source_path(tmp_path: Path) -> None:
    catalog = _catalog()
    with pytest.raises(ValueError, match="path|Extra|forbidden"):
        catalog.activate(
            {
                "name": "generated",
                "plugin": "generated-dataset",
                "config": {
                    "path": str(tmp_path / "x.jsonl"),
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
                },
            },
            expected_scope="run",
        )


def test_generated_dataset_compiles_tokenizer_random(tmp_path: Path) -> None:
    catalog = _catalog()
    activation = catalog.activate(
        {
            "name": "generated",
            "plugin": "generated-dataset",
            "config": {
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
    provider = catalog.create_provider(
        activation, "dataset", DefinitionCompileContext(tmp_path / "facts.sqlite")
    )
    assert provider.path is None
    assert provider.profile is None
    assert provider.generation.kind == "tokenizer-random"
