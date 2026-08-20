from pathlib import Path

import pytest

from perf_benchmark.plugin_catalog import IndependentPluginCatalog
from perf_benchmark.plugins import register
from perf_benchmark.plugins.contracts import DefinitionCompileContext, SelectionCompilation


def _catalog() -> IndependentPluginCatalog:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    return catalog


@pytest.mark.parametrize(
    ("plugin", "profile"),
    [
        ("builtin/jsonl-dataset", "openai-messages"),
        ("builtin/openai-messages-dataset", "openai-messages"),
        ("builtin/sharegpt-dataset", "sharegpt-multi"),
    ],
)
def test_official_dataset_factories_normalize_profile_and_defaults(
    tmp_path: Path, plugin: str, profile: str
) -> None:
    catalog = _catalog()
    activation = catalog.activate(
        {
            "name": "dataset",
            "plugin": plugin,
            "config": {"path": str(tmp_path / "records.jsonl"), "profile": profile},
        },
        expected_scope="run",
    )

    provider = catalog.create_provider(
        activation, "dataset", DefinitionCompileContext(tmp_path / "facts.sqlite")
    )

    assert provider.profile == profile
    assert provider.memory_budget_mb == 512
    assert provider.prefetch_units == 256


def test_profile_specific_dataset_plugin_rejects_wrong_profile_before_io(tmp_path: Path) -> None:
    catalog = _catalog()
    with pytest.raises(ValueError, match="Input should be 'sharegpt-multi'"):
        catalog.activate(
            {
                "name": "dataset",
                "plugin": "builtin/sharegpt-dataset",
                "config": {
                    "path": str(tmp_path / "missing.jsonl"),
                    "profile": "openai-messages",
                },
            },
            expected_scope="run",
        )


def test_selection_factory_returns_typed_compilation_and_forbids_unknown_fields(
    tmp_path: Path,
) -> None:
    catalog = _catalog()
    activation = catalog.activate(
        {
            "name": "selection",
            "plugin": "builtin/selection",
            "config": {"minimum_input_tokens": 4, "user_quota": 2},
        },
        expected_scope="run",
    )
    provider = catalog.create_provider(
        activation, "selection", DefinitionCompileContext(tmp_path / "facts.sqlite")
    )

    assert isinstance(provider, SelectionCompilation)
    assert provider.config.minimum_input_tokens == 4
    assert provider.config.user_quota == 2

    with pytest.raises(ValueError, match="Extra inputs are not permitted"):
        catalog.activate(
            {
                "name": "invalid-selection",
                "plugin": "builtin/selection",
                "config": {"unknown": True},
            },
            expected_scope="run",
        )
