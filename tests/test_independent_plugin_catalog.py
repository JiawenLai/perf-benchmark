import importlib.metadata

import pytest

from perf_benchmark.plugin_catalog import IndependentPluginCatalog, PluginDescriptor
from perf_benchmark.plugins_builtin import ProtocolPluginConfig, register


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
    assert callable(activation.factory)
    assert activation.factory(activation.config) == activation.config


def test_catalog_rejects_unknown_contract_and_unfrozen_activation() -> None:
    catalog = IndependentPluginCatalog()
    with pytest.raises(ValueError, match="unknown Host Contract"):
        catalog.register(
            PluginDescriptor(
                "test/bad", "1", "run", ProtocolPluginConfig, ("not-a-contract",), object()
            )
        )
    with pytest.raises(RuntimeError, match="must be frozen"):
        catalog.activate({"name": "x", "plugin": "builtin/openai-chat"})


def test_contract_bindings_are_explicit_and_preserve_activation_order(tmp_path) -> None:
    catalog = _catalog()
    first = catalog.activate(
        {
            "name": "first",
            "plugin": "builtin/html-exporter",
            "config": {"output": str(tmp_path / "first.html")},
        },
        expected_scope="execution",
    )
    second = catalog.activate(
        {
            "name": "second",
            "plugin": "builtin/html-exporter",
            "config": {"output": str(tmp_path / "second.html")},
        },
        expected_scope="execution",
    )
    bindings = catalog.bindings((first, second), {"exporter": (0, None)})
    assert [binding.activation_name for binding in bindings] == ["first", "second"]


def test_package_declares_startup_discovery_entry_point() -> None:
    entries = importlib.metadata.entry_points(group="perf_benchmark.plugins")
    assert any(item.value == "perf_benchmark.plugins_builtin:register" for item in entries)
