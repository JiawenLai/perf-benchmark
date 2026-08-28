from pathlib import Path

import pytest

from perf_benchmark.plugins.host.catalog import IndependentPluginCatalog
from perf_benchmark.plugins import register
from perf_benchmark.plugins.host.contracts import DefinitionCompileContext, SelectionCompilation


def _catalog() -> IndependentPluginCatalog:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    return catalog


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
    activation = catalog.activate(
        {
            "name": "dataset",
            "plugin": plugin,
            "config": {"path": str(tmp_path / "records.jsonl")},
        },
        expected_scope="run",
    )

    provider = catalog.create_provider(
        activation, "dataset", DefinitionCompileContext(tmp_path / "facts.sqlite")
    )

    assert provider.profile == profile
    assert provider.memory_budget_mb == 512
    assert provider.prefetch_units == 256
    assert provider.format is None


def test_dataset_plugin_rejects_explicit_profile_field(tmp_path: Path) -> None:
    catalog = _catalog()
    with pytest.raises(ValueError, match="profile|Extra"):
        catalog.activate(
            {
                "name": "dataset",
                "plugin": "sharegpt-dataset",
                "config": {
                    "path": str(tmp_path / "missing.jsonl"),
                    "profile": "openai-messages",
                },
            },
            expected_scope="run",
        )


def test_generated_dataset_factory_supports_source_free_generation(tmp_path: Path) -> None:
    catalog = _catalog()
    activation = catalog.activate(
        {
            "name": "generated-dataset",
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
            },
        },
        expected_scope="run",
    )

    provider = catalog.create_provider(
        activation, "dataset", DefinitionCompileContext(tmp_path / "facts.sqlite")
    )

    assert provider.path is None
    assert provider.format is None
    assert provider.profile is None
    assert provider.generation.kind == "tokenizer-random"


def test_selection_factory_returns_typed_compilation_and_forbids_unknown_fields(
    tmp_path: Path,
) -> None:
    catalog = _catalog()
    activation = catalog.activate(
        {
            "name": "selection",
            "plugin": "selection",
            "config": {"user_quota": 3},
        },
        expected_scope="run",
    )
    provider = catalog.create_provider(
        activation, "selection", DefinitionCompileContext(tmp_path / "facts.sqlite")
    )
    assert isinstance(provider, SelectionCompilation)
    with pytest.raises(ValueError):
        catalog.activate(
            {
                "name": "selection",
                "plugin": "selection",
                "config": {"user_quota": 3, "unknown": True},
            },
            expected_scope="run",
        )
