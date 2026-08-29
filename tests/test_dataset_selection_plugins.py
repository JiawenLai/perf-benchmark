from pathlib import Path

import pytest

from perf_benchmark.plugins.host.registry import PluginRegistry
from perf_benchmark.plugins import register
from perf_benchmark.plugins.host.contracts import (
    DatasetProvider,
    DefinitionCompileContext,
    SelectionCompilation,
)


def _catalog() -> PluginRegistry:
    catalog = PluginRegistry()
    register(catalog)
    catalog.freeze()
    return catalog


def _create(catalog, kind, plugin, config, tmp_path):
    return catalog.create(
        kind,
        plugin,
        config,
        context=DefinitionCompileContext(tmp_path / "facts.sqlite"),
        instance_name=kind,
    ).provider


@pytest.mark.parametrize(
    "plugin",
    [
        "openai-messages-dataset",
        "sharegpt-dataset",
        "gsm8k-dataset",
    ],
)
def test_source_dataset_factories_return_typed_providers(
    tmp_path: Path, plugin: str
) -> None:
    catalog = _catalog()
    provider = _create(
        catalog, "dataset", plugin, {"path": str(tmp_path / "records.jsonl")}, tmp_path
    )

    assert isinstance(provider, DatasetProvider)
    assert provider.config.memory_budget_mb == 512
    assert provider.config.prefetch_units == 256
    assert provider.config.format is None
    assert provider.capabilities is not None
    assert provider.create_normalizer is not None


def test_generated_dataset_factory_supports_source_free_generation(tmp_path: Path) -> None:
    catalog = _catalog()
    provider = _create(
        catalog,
        "dataset",
        "generated-dataset",
        {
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
        tmp_path,
    )

    assert isinstance(provider, DatasetProvider)
    assert provider.config.path is None
    assert provider.config.format is None
    assert provider.config.generation.kind == "tokenizer-random"
    assert provider.create_normalizer is None


def test_selection_factory_returns_typed_compilation_and_forbids_unknown_fields(
    tmp_path: Path,
) -> None:
    catalog = _catalog()
    provider = _create(
        catalog,
        "selection",
        "selection",
        {"user_quota": 3},
        tmp_path,
    )
    assert isinstance(provider, SelectionCompilation)
    with pytest.raises(ValueError):
        _create(
            catalog,
            "selection",
            "selection",
            {"user_quota": 3, "unknown": True},
            tmp_path,
        )
