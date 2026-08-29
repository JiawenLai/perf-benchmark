from pathlib import Path

import pytest
from pydantic import ValidationError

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


def test_each_dataset_implementation_is_registered() -> None:
    implementations = {plugin.plugin for plugin in iter_plugins(family="dataset")}
    registered = {spec.name for spec in _registry().all("dataset")}

    assert implementations <= registered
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

    assert gsm8k.config.split == "test"
    assert gsm8k.create_normalizer is not None
    assert field_map.create_normalizer is not None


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

    assert provider.config.path is None
    assert provider.create_normalizer is None
    assert provider.config.generation.kind == "tokenizer-random"
