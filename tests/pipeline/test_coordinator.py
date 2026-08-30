from pathlib import Path

import pytest

from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.plugins import create_registry


def test_builtin_registry_contains_all_stage_plugins() -> None:
    registry = create_registry()
    expected = {
        "loader": ("openqa-jsonl",),
        "normalization": ("openqa",),
        "selector": ("token-length",),
        "executor": ("openai-chat",),
        "scheduler": ("closed-loop",),
        "metrics": ("standard",),
        "saver": ("sqlite",),
        "exporter": ("console",),
    }

    assert StageRegistry.STAGES == tuple(expected)
    assert {stage: registry.names(stage) for stage in StageRegistry.STAGES} == expected


def test_plugin_replacement_is_explicit() -> None:
    registry = StageRegistry()
    first = PluginSpec("sample", "selector", object, "1", "first")
    second = PluginSpec("sample", "selector", object, "2", "second")
    registry.register(first)

    with pytest.raises(ValueError, match="already registered"):
        registry.register(second)

    registry.register(second, replace=True)
    assert registry.resolve("selector", "sample") is second


async def test_all_eight_bindings_are_required() -> None:
    with pytest.raises(ValueError, match="pipeline.loader.plugin is required"):
        await Coordinator().execute({"pipeline": {}})


def test_production_python_stays_below_ten_thousand_lines() -> None:
    root = Path(__file__).resolve().parents[2] / "perf_benchmark"
    lines = sum(len(path.read_text().splitlines()) for path in root.rglob("*.py"))
    assert lines < 10_000
