import importlib.metadata
from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict

from perf_benchmark.plugins.catalog import IndependentPluginCatalog, PluginDescriptor
from perf_benchmark.plugins import register
from perf_benchmark.plugins.contracts import DefinitionCompileContext
from perf_benchmark.plugins.protocol.openai_chat import OpenAIChatPluginConfig


def _catalog() -> IndependentPluginCatalog:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    return catalog


def test_builtin_catalog_activates_complete_protocol_plugin_once() -> None:
    catalog = _catalog()
    activation = catalog.activate(
        {
            "name": "target",
            "plugin": "builtin/openai-chat",
            "config": {"base_url": "http://127.0.0.1:8000"},
        },
        expected_scope="run",
    )
    assert activation.name == "target"
    assert activation.provides == ("protocol",)
    assert activation.config["timeout_s"] == 21600
    provider = catalog.create_provider(
        activation,
        "protocol",
        DefinitionCompileContext(Path("facts.sqlite")),
    )
    assert provider.target.base_url == "http://127.0.0.1:8000"
    assert provider.target.protocol.kind == "openai-chat"


def test_catalog_rejects_unknown_contract_and_unfrozen_activation() -> None:
    catalog = IndependentPluginCatalog()
    with pytest.raises(ValueError, match="unknown Host Contract"):
        catalog.register(
            PluginDescriptor(
                "test/bad",
                "1",
                "run",
                OpenAIChatPluginConfig,
                ("not-a-contract",),
                lambda *_args: object(),
            )
        )
    with pytest.raises(RuntimeError, match="must be frozen"):
        catalog.activate({"name": "x", "plugin": "builtin/openai-chat"})


def test_catalog_rejects_metadata_only_factory() -> None:
    class Config(BaseModel):
        model_config = ConfigDict(extra="forbid")

    catalog = IndependentPluginCatalog()
    catalog.contract("protocol", "1")

    with pytest.raises(ValueError, match="executable factory"):
        catalog.register(
            PluginDescriptor(
                "test/metadata-only",
                "1",
                "run",
                Config,
                ("protocol",),
                object(),
            )
        )


def test_contract_bindings_are_explicit_and_preserve_activation_order() -> None:
    catalog = _catalog()
    first = catalog.activate(
        {
            "name": "first",
            "plugin": "builtin/openai-chat",
            "config": {"base_url": "http://first.invalid"},
        },
        expected_scope="run",
    )
    second = catalog.activate(
        {
            "name": "second",
            "plugin": "builtin/openai-chat",
            "config": {"base_url": "http://second.invalid"},
        },
        expected_scope="run",
    )
    bindings = catalog.bindings((first, second), {"protocol": (0, None)})
    assert [binding.activation_name for binding in bindings] == ["first", "second"]


def test_package_declares_startup_discovery_entry_point() -> None:
    entries = importlib.metadata.entry_points(group="perf_benchmark.plugins")
    assert any(item.value == "perf_benchmark.plugins:register" for item in entries)


def test_vertical_slice_manifests_name_their_executable_factories() -> None:
    catalog = _catalog()

    installed = {item["plugin"]: item for item in catalog.installed()}

    assert set(installed) == {
        "builtin/jsonl-dataset",
        "builtin/openai-messages-dataset",
        "builtin/sharegpt-dataset",
        "builtin/selection",
        "builtin/fixed-concurrency",
        "builtin/request-rate",
        "builtin/historical-replay",
        "builtin/fixed-active-sessions",
        "builtin/session-request-rate",
        "builtin/openai-chat",
        "builtin/openai-responses",
        "builtin/kts",
        "builtin/mistral-chat",
        "builtin/openai-multimodal",
        "builtin/mindie",
        "builtin/openai-completions",
        "builtin/openai-embeddings",
        "builtin/openai-rerank",
        "builtin/openai-audio",
        "builtin/console-reporter",
        "builtin/html-exporter",
        "builtin/csv-exporter",
        "builtin/requests-csv-exporter",
        "builtin/xlsx-exporter",
        "builtin/mysql-result-sink",
    }
    assert installed["builtin/openai-chat"]["factory"].endswith(
        "openai_chat.OpenAIChatPluginFactory"
    )
    assert installed["builtin/openai-chat"]["config_schema"] == (OpenAIChatPluginConfig.__name__)
