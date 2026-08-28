"""Each Plugin family owns its own abstract base; instances implement required properties."""

from __future__ import annotations

import importlib
import inspect
from abc import ABC
from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict

from perf_benchmark.plugins import register
from perf_benchmark.plugins.catalog import IndependentPluginCatalog
from perf_benchmark.plugins.dataset import plugins as dataset_plugins
from perf_benchmark.plugins.dataset.base import (
    DatasetPlugin,
    MappedRecipeDatasetPlugin,
    SourceDatasetPlugin,
)
from perf_benchmark.plugins.delivery.base import DeliveryPlugin
from perf_benchmark.plugins.loader.base import LoaderPlugin
from perf_benchmark.plugins.observation.base import ObservationPlugin
from perf_benchmark.plugins.protocol.base import ProtocolPlugin
from perf_benchmark.plugins.selection.base import SelectionPlugin
from perf_benchmark.plugins.workload.base import WorkloadPlugin

_FAMILY_BASES = (
    DatasetPlugin,
    ProtocolPlugin,
    WorkloadPlugin,
    DeliveryPlugin,
    ObservationPlugin,
    SelectionPlugin,
    LoaderPlugin,
)
_GROUPED_PACKAGES = {
    "base",
    "common",
    "recipes",
    "independent",
    "conversation",
    "registry",
}
_CONTRACT_FAMILY = {
    "dataset": DatasetPlugin,
    "protocol": ProtocolPlugin,
    "workload": WorkloadPlugin,
    "selection": SelectionPlugin,
    "exporter": DeliveryPlugin,
    "reporter": DeliveryPlugin,
    "result-sink": DeliveryPlugin,
    "telemetry": ObservationPlugin,
    "analyzer": ObservationPlugin,
}
_CHASSIS_METHODS = ("descriptor", "register", "__call__")
_ABSTRACTS = {
    DatasetPlugin: {"plugin", "config_schema", "create"},
    SourceDatasetPlugin: {"profile", "settings_model", "capabilities", "create_normalizer"},
    MappedRecipeDatasetPlugin: {"recipe"},
    ProtocolPlugin: {"plugin", "config_schema", "protocol_type", "runtime"},
    WorkloadPlugin: {"plugin", "config_schema", "create"},
    DeliveryPlugin: {"plugin", "config_schema", "provides"},
    ObservationPlugin: {"plugin", "config_schema", "provides"},
    SelectionPlugin: {"plugin", "config_schema", "create"},
    LoaderPlugin: {"name"},
}

_PLUGINS_ROOT = Path(__file__).resolve().parents[1] / "perf_benchmark" / "plugins"


class _EmptyConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _catalog() -> IndependentPluginCatalog:
    catalog = IndependentPluginCatalog()
    register(catalog)
    catalog.freeze()
    return catalog


def _abstract_names(cls: type) -> set[str]:
    return set(getattr(cls, "__abstractmethods__", ()))


def test_there_is_no_unified_plugin_abc() -> None:
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("perf_benchmark.plugins.base")
    assert not (_PLUGINS_ROOT / "base.py").exists()


def test_family_bases_are_independent_abcs() -> None:
    for base in _FAMILY_BASES:
        assert issubclass(base, ABC)
        assert not any(
            other is not base and issubclass(base, other) for other in _FAMILY_BASES
        )


def test_family_bases_require_declared_abstracts() -> None:
    for cls, names in _ABSTRACTS.items():
        missing = names - _abstract_names(cls)
        assert not missing, f"{cls.__name__} lost abstracts {sorted(missing)}"


def test_family_bases_keep_chassis_methods_concrete() -> None:
    for base in _FAMILY_BASES:
        if base is LoaderPlugin:
            continue
        abstracts = _abstract_names(base)
        for method in _CHASSIS_METHODS:
            assert method not in abstracts, f"{base.__name__}.{method} must stay Chassis-owned"
            assert callable(getattr(base, method))


def test_abstract_family_bases_cannot_be_instantiated() -> None:
    for base in (SourceDatasetPlugin, MappedRecipeDatasetPlugin, *_FAMILY_BASES):
        with pytest.raises(TypeError):
            base()


def test_incomplete_subclass_still_cannot_instantiate() -> None:
    class IncompleteDataset(DatasetPlugin):
        plugin = "incomplete-dataset"
        config_schema = _EmptyConfig

    class IncompleteProtocol(ProtocolPlugin):
        plugin = "incomplete-protocol"
        config_schema = _EmptyConfig

    class IncompleteRecipe(MappedRecipeDatasetPlugin):
        profile = "incomplete"

    with pytest.raises(TypeError):
        IncompleteDataset()
    with pytest.raises(TypeError):
        IncompleteProtocol()
    with pytest.raises(TypeError):
        IncompleteRecipe()


def test_each_dataset_plugin_is_its_own_package() -> None:
    seen: set[str] = set()
    for plugin in dataset_plugins():
        assert isinstance(plugin, DatasetPlugin)
        module = type(plugin).__module__
        assert module.startswith("perf_benchmark.plugins.dataset.")
        package = module.split(".")[3]
        assert package not in _GROUPED_PACKAGES
        assert package not in seen
        seen.add(package)
        descriptor = plugin.descriptor()
        assert descriptor.source == module
        assert descriptor.manifest()["factory"].startswith(module + ".")


def test_catalog_plugins_subclass_their_family_base() -> None:
    catalog = _catalog()
    for item in catalog.installed():
        descriptor = catalog.resolve(item["plugin"])
        family = _CONTRACT_FAMILY[item["provides"][0]]
        assert isinstance(descriptor.factory, family), item["plugin"]
        module = type(descriptor.factory).__module__
        assert descriptor.source == module
        assert item["source"] == module
        assert item["factory"].startswith(module + ".")
        parts = module.split(".")
        assert parts[:3] == ["perf_benchmark", "plugins", family.__module__.split(".")[2]]
        assert parts[3] not in _GROUPED_PACKAGES


def test_loader_plugins_subclass_loader_base_in_own_packages() -> None:
    seen: set[str] = set()
    for child in sorted(_PLUGINS_ROOT.joinpath("loader").iterdir()):
        if not child.is_dir() or child.name in _GROUPED_PACKAGES:
            continue
        if not (child / "__init__.py").exists():
            continue
        module = importlib.import_module(f"perf_benchmark.plugins.loader.{child.name}")
        plugin = module.PLUGIN
        assert isinstance(plugin, LoaderPlugin)
        assert type(plugin).__module__.endswith(f".{child.name}")
        assert child.name not in seen
        seen.add(child.name)
        definition = plugin.definition()
        assert definition.name == plugin.name
        assert inspect.getmodule(definition.factory).__name__.endswith(f".{child.name}")
    assert seen == {
        "json",
        "jsonl",
        "csv",
        "parquet",
        "arrow",
        "xlsx",
        "huggingface",
        "modelscope",
    }


def test_catalog_plugins_subclass_their_family_base_samples() -> None:
    from perf_benchmark.plugins.dataset.gsm8k import PLUGIN as gsm8k
    from perf_benchmark.plugins.delivery.csv_exporter import PLUGIN as csv_exporter
    from perf_benchmark.plugins.loader.jsonl import PLUGIN as jsonl
    from perf_benchmark.plugins.observation.prometheus_telemetry import PLUGIN as prometheus
    from perf_benchmark.plugins.protocol.openai_chat import PLUGIN as openai_chat
    from perf_benchmark.plugins.selection.default import PLUGIN as selection
    from perf_benchmark.plugins.workload.fixed_concurrency import PLUGIN as fixed_concurrency

    assert isinstance(gsm8k, DatasetPlugin)
    assert isinstance(openai_chat, ProtocolPlugin)
    assert isinstance(fixed_concurrency, WorkloadPlugin)
    assert isinstance(csv_exporter, DeliveryPlugin)
    assert isinstance(prometheus, ObservationPlugin)
    assert isinstance(selection, SelectionPlugin)
    assert isinstance(jsonl, LoaderPlugin)
    assert inspect.getmodule(type(gsm8k)).__name__.endswith(".gsm8k")
