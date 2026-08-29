from pathlib import Path

import pytest
from pydantic import ValidationError

from perf_benchmark.datasets.preparation.profiles import (
    built_in_profile_definitions,
    dataset_plugin_id_for_profile,
)
from perf_benchmark.plugins import register
from perf_benchmark.plugins.host.contracts import DefinitionCompileContext
from perf_benchmark.plugins.host.discovery import iter_plugins
from perf_benchmark.plugins.host.registry import PluginRegistry


def _registry() -> PluginRegistry:
    registry = PluginRegistry()
    register(registry)
    registry.freeze()
    return registry


def _dataset(registry: PluginRegistry, plugin: str, config: dict, tmp_path: Path):
    return registry.create(
        "dataset",
        plugin,
        config,
        context=DefinitionCompileContext(tmp_path / "facts.sqlite"),
        instance_name="dataset",
    ).provider


def test_each_profile_registers_exactly_one_dataset_plugin() -> None:
    profile_plugins = {
        dataset_plugin_id_for_profile(item.name) for item in built_in_profile_definitions()
    }
    implementations = {
        plugin.plugin
        for plugin in iter_plugins(family="dataset")
        if plugin.profile_definition is not None
    }
    registered = {spec.name for spec in _registry().all("dataset")}

    assert implementations == profile_plugins
    assert profile_plugins <= registered
    assert "generated-dataset" in registered
    assert "jsonl-dataset" not in registered


def test_dataset_plugin_compiles_source_and_normalizer_settings(tmp_path: Path) -> None:
    source = tmp_path / "records.jsonl"
    source.write_text("{}\n", encoding="utf-8")
    registry = _registry()

    gsm8k = _dataset(
        registry,
        "gsm8k-dataset",
        {"path": str(source), "split": "test", "work_dir": str(tmp_path / "work")},
        tmp_path,
    )
    field_map = _dataset(
        registry,
        "field-map-dataset",
        {
            "path": str(source),
            "settings": {"prompt": "my-input", "answer": "my-output"},
            "work_dir": str(tmp_path / "work"),
        },
        tmp_path,
    )

    assert gsm8k.profile == "gsm8k"
    assert gsm8k.split == "test"
    assert field_map.profile == "field-map"
    assert field_map.profile_settings["prompt"] == "my-input"


def test_dataset_plugin_rejects_retired_profile_and_preset_fields(tmp_path: Path) -> None:
    for field in ("profile", "preset"):
        with pytest.raises(ValidationError):
            _dataset(
                _registry(),
                "gsm8k-dataset",
                {
                    "path": str(tmp_path / "records.jsonl"),
                    field: "gsm8k",
                    "work_dir": str(tmp_path / "work"),
                },
                tmp_path,
            )


def test_generated_dataset_compiles_without_a_source_path(tmp_path: Path) -> None:
    provider = _dataset(
        _registry(),
        "generated-dataset",
        {
            "generation": {
                "kind": "tokenizer-random",
                "input_kind": "chat",
                "count": 3,
                "input_tokens": {"distribution": "constant", "value": 8},
                "requested_output_tokens": {"distribution": "constant", "value": 4},
            },
            "tokenizer": {"path": "repository/tokenizer"},
            "work_dir": str(tmp_path / "work"),
        },
        tmp_path,
    )

    assert provider.path is None
    assert provider.profile is None
    assert provider.generation.kind == "tokenizer-random"
