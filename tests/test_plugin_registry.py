import importlib.metadata

import pytest
from pydantic import BaseModel, ConfigDict, ValidationError

from perf_benchmark.plugins.host.registry import PluginRegistry, PluginSpec


class _Config(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prefix: str


def test_registry_creates_one_typed_plugin_instance_from_registered_spec() -> None:
    registry = PluginRegistry()
    registry.register(
        PluginSpec(
            name="example",
            kind="normalizer",
            config_model=_Config,
            factory=lambda config, context: f"{config.prefix}:{context}",
            capabilities={"input_kinds": ("chat",)},
        )
    )

    instance = registry.create(
        "normalizer",
        "example",
        {"prefix": "ready"},
        context="corpus",
        instance_name="training-data",
    )

    assert instance.name == "training-data"
    assert instance.plugin == "example"
    assert instance.kind == "normalizer"
    assert instance.provider == "ready:corpus"
    assert instance.config == {"prefix": "ready"}
    assert instance.capabilities == {"input_kinds": ("chat",)}


def test_registry_rejects_duplicate_plugins_and_changes_after_freeze() -> None:
    registry = PluginRegistry()
    spec = PluginSpec("example", "normalizer", _Config, lambda *_: object())
    registry.register(spec)
    with pytest.raises(ValueError, match="duplicate normalizer plugin"):
        registry.register(spec)
    registry.freeze()
    with pytest.raises(RuntimeError, match="frozen"):
        registry.register(
            PluginSpec("second", "normalizer", _Config, lambda *_: object())
        )


def test_registry_validates_plugin_owned_configuration_before_factory_runs() -> None:
    called = False

    def factory(_config, _context):
        nonlocal called
        called = True

    registry = PluginRegistry()
    registry.register(PluginSpec("example", "normalizer", _Config, factory))
    with pytest.raises(ValidationError):
        registry.create("normalizer", "example", {"unknown": True}, context=None)
    assert called is False


def test_package_declares_single_plugin_discovery_entry_point() -> None:
    entries = importlib.metadata.entry_points(group="perf_benchmark.plugins")
    assert [item.value for item in entries] == ["perf_benchmark.plugins:register"]
