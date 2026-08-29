from pathlib import Path

import pytest

from perf_benchmark.plugins.host.registry import PluginRegistry
from perf_benchmark.plugins import register
from perf_benchmark.plugins.host.contracts import DefinitionCompileContext, SelectionCompilation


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
    ("plugin", "profile"),
    [
        ("openai-messages-dataset", "openai-messages"),
        ("sharegpt-dataset", "sharegpt-multi"),
        ("gsm8k-dataset", "gsm8k"),
    ],
)
def test_dataset_factories_bind_profile_from_plugin_identity(
    tmp_path: Path, plugin: str, profile: str
) -> None:
    catalog = _catalog()
    provider = _create(
        catalog, "dataset", plugin, {"path": str(tmp_path / "records.jsonl")}, tmp_path
    )

    assert provider.profile == profile
    assert provider.memory_budget_mb == 512
    assert provider.prefetch_units == 256
    assert provider.format is None


def test_dataset_plugin_rejects_explicit_profile_field(tmp_path: Path) -> None:
    catalog = _catalog()
    with pytest.raises(ValueError, match="profile|Extra"):
        _create(
            catalog,
            "dataset",
            "sharegpt-dataset",
            {
                "path": str(tmp_path / "missing.jsonl"),
                "profile": "openai-messages",
            },
            tmp_path,
        )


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

    assert provider.path is None
    assert provider.format is None
    assert provider.profile is None
    assert provider.generation.kind == "tokenizer-random"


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
