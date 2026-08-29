import importlib.metadata
from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict

from perf_benchmark.plugins.catalog import (
    IndependentPluginCatalog,
    PluginBinding,
    PluginDescriptor,
)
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
            "plugin": "openai-chat",
            "config": {"base_url": "http://127.0.0.1:8000"},
        },
        expected_scope="run",
    )
    assert activation.name == "target"
    assert activation.provides == ("protocol",)
    assert activation.config["timeout_s"] == 21600
    binding = catalog.bind(
        activation,
        "protocol",
        DefinitionCompileContext(Path("facts.sqlite")),
    )
    assert isinstance(binding, PluginBinding)
    assert binding.activation is activation
    assert binding.contract == "protocol"
    assert binding.provider.target.base_url == "http://127.0.0.1:8000"
    assert binding.provider.target.protocol.kind == "openai-chat"
    assert not hasattr(activation, "factory")


def test_dataset_capabilities_are_manifest_data_not_factory_introspection() -> None:
    descriptor = _catalog().resolve("openai-messages-dataset")

    assert descriptor.capabilities == {
        "dataset": {"profile": "openai-messages", "source_backed": True}
    }
    assert descriptor.manifest()["capabilities"] == descriptor.capabilities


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
        catalog.activate({"name": "x", "plugin": "openai-chat"})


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
            "plugin": "openai-chat",
            "config": {"base_url": "http://first.invalid"},
        },
        expected_scope="run",
    )
    second = catalog.activate(
        {
            "name": "second",
            "plugin": "openai-chat",
            "config": {"base_url": "http://second.invalid"},
        },
        expected_scope="run",
    )
    bindings = catalog.bindings((first, second), {"protocol": (0, None)})
    assert [binding.activation_name for binding in bindings] == ["first", "second"]


def test_catalog_rejects_builtin_prefix_alias() -> None:
    catalog = _catalog()
    with pytest.raises(ValueError, match="unknown Plugin"):
        catalog.resolve("builtin/openai-chat")


def test_package_declares_startup_discovery_entry_point() -> None:
    entries = importlib.metadata.entry_points(group="perf_benchmark.plugins")
    assert any(item.value == "perf_benchmark.plugins:register" for item in entries)


def test_vertical_slice_manifests_name_their_executable_factories() -> None:
    from perf_benchmark.plugins.dataset import plugins as dataset_plugin_instances

    catalog = _catalog()

    installed = {item["plugin"]: item for item in catalog.installed()}
    dataset_plugins = {plugin.plugin for plugin in dataset_plugin_instances()}
    other_plugins = {
        "selection",
        "fixed-concurrency",
        "request-rate",
        "historical-replay",
        "fixed-active-sessions",
        "session-request-rate",
        "openai-chat",
        "openai-responses",
        "kts",
        "mistral-chat",
        "openai-multimodal",
        "mindie",
        "openai-completions",
        "openai-embeddings",
        "openai-rerank",
        "openai-audio",
        "console-reporter",
        "html-exporter",
        "csv-exporter",
        "requests-csv-exporter",
        "xlsx-exporter",
        "mysql-result-sink",
        "prometheus-telemetry",
        "bottleneck-analyzer",
    }

    assert set(installed) == dataset_plugins | other_plugins
    assert "jsonl-dataset" not in installed
    assert installed["openai-chat"]["factory"].endswith(
        "openai_chat.OpenAIChatProtocolPlugin"
    )
    assert installed["openai-chat"]["config_schema"] == (OpenAIChatPluginConfig.__name__)
