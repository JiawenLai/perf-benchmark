import pytest

from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.plugins import create_registry


def test_builtin_registry_contains_all_stage_plugins() -> None:
    registry = create_registry()
    expected = {
        "loader": ("hf-datasets",),
        "normalization": (
            "embedding",
            "gsm8k",
            "longalpaca",
            "longbench_v1",
            "openai-messages",
            "openqa",
            "rerank",
            "sharegpt",
        ),
        "selector": ("token-length",), "executor": ("openai-chat",),
        "scheduler": ("closed-loop", "sweep-concurrency"),
        "metrics": ("standard",),
        "saver": ("sqlite",), "exporter": ("console",),
    }
    assert {stage: registry.names(stage) for stage in StageRegistry.STAGES} == expected


def test_plugin_replacement_is_explicit() -> None:
    registry = StageRegistry()
    first = PluginSpec("sample", "selector", object, "first")
    second = PluginSpec("sample", "selector", object, "second")
    registry.register(first)
    with pytest.raises(ValueError, match="already registered"):
        registry.register(second)
    registry.register(second, replace=True)
    assert registry.resolve("selector", "sample") is second


async def test_loader_binding_is_required() -> None:
    with pytest.raises(ValueError, match="pipeline.loader.plugin is required"):
        await Coordinator().execute({"pipeline": {}})


@pytest.mark.parametrize(
    "setting",
    ("dataset_cache", "dataset_cache_directory", "dataset_cache_max_bytes"),
)
async def test_removed_cache_settings_are_rejected(setting) -> None:
    config = {
        "streaming": {setting: True},
        "pipeline": {
            stage: {"plugin": "fixture"}
            for stage in StageRegistry.STAGES
        },
    }
    with pytest.raises(ValueError, match="unsupported streaming settings"):
        await Coordinator().execute(config)
