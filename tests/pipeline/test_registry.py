import subprocess
import sys
from pathlib import Path
from textwrap import dedent

import pytest

from perf_benchmark.core.errors import PluginNotFound
from perf_benchmark.pipeline.registry import StageRegistry
from perf_benchmark.plugins import create_registry


@pytest.mark.parametrize("factory_kind", ["class", "function"])
def test_registration_preserves_factory_and_defers_validation_and_construction(factory_kind):
    registry = StageRegistry()
    calls = []
    settings = {"value": 7}

    class Plugin:
        def __init__(self):
            calls.append("construct")

    def make_plugin():
        return Plugin()

    def validate(value):
        assert value is settings
        calls.append("validate")
        return value

    factory = Plugin if factory_kind == "class" else make_plugin
    attributes = dict(vars(factory))
    decorated = registry.register(
        stage="executor", name="sample", description="sample executor", settings_schema=validate,
    )(factory)

    assert decorated is factory
    assert dict(vars(factory)) == attributes
    spec = registry.resolve("executor", "sample")
    assert (spec.stage, spec.name, spec.description) == ("executor", "sample", "sample executor")
    assert spec.entrypoint is factory
    assert spec.settings_schema is validate
    assert calls == []

    first = registry.create("executor", "sample", settings)
    second = registry.create("executor", "sample", settings)
    assert isinstance(first, Plugin) and isinstance(second, Plugin)
    assert first is not second
    assert calls == ["validate", "construct", "validate", "construct"]


def test_invalid_settings_fail_before_construction():
    registry = StageRegistry()

    def validate(settings):
        raise ValueError("invalid settings")

    @registry.register(
        stage="loader", name="sample", description="sample loader", settings_schema=validate,
    )
    def factory():
        pytest.fail("invalid settings must not reach the factory")

    with pytest.raises(ValueError, match="invalid settings"):
        registry.create("loader", "sample", {})


def test_unknown_stage_and_plugin_fail_without_registration():
    registry = StageRegistry()
    with pytest.raises(ValueError, match="unknown stage: unknown"):
        registry.register(stage="unknown", name="sample", description="invalid stage")(object)
    assert all(registry.names(stage) == () for stage in StageRegistry.STAGES)
    with pytest.raises(PluginNotFound, match="plugin not found: executor:missing"):
        registry.create("executor", "missing", {})


def test_names_are_scoped_by_stage_and_exact():
    registry = StageRegistry()
    for stage in ("loader", "executor"):
        registry.register(stage=stage, name="sample", description=stage)(object)
    assert registry.resolve("loader", "sample").description == "loader"
    assert registry.resolve("executor", "sample").description == "executor"
    with pytest.raises(PluginNotFound):
        registry.resolve("executor", "SAMPLE")


def test_copy_shares_definitions_but_isolates_registration_and_replacement():
    original = StageRegistry()

    @original.register(stage="loader", name="sample", description="original")
    def factory():
        pytest.fail("copy must not construct a plugin")

    copied = original.copy()
    spec = original.resolve("loader", "sample")
    assert copied is not original
    assert copied.resolve("loader", "sample") is spec
    copied.register(stage="loader", name="sample", description="replacement", replace=True)(object)
    copied.register(stage="executor", name="extra", description="extra")(object)
    original.register(stage="saver", name="later", description="later")(object)
    assert original.resolve("loader", "sample") is spec
    assert copied.resolve("loader", "sample").entrypoint is object
    assert original.names("executor") == ()
    assert copied.names("saver") == ()


def test_default_registry_replacement_does_not_change_other_or_future_copies():
    first = create_registry()
    second = create_registry()
    original = second.resolve("executor", "openai-chat")
    first.register(
        stage="executor", name="openai-chat", description="local replacement", replace=True,
    )(object)
    third = create_registry()
    assert first.resolve("executor", "openai-chat").entrypoint is object
    assert second.resolve("executor", "openai-chat") is original
    assert third.resolve("executor", "openai-chat") is original
    assert sum(len(third.names(stage)) for stage in StageRegistry.STAGES) == 18


@pytest.mark.parametrize("first_import", [
    "from perf_benchmark.plugins.executor.openai_chat import OpenAIChatExecutor",
    "from perf_benchmark.pipeline.coordinator import Coordinator",
    "from perf_benchmark.plugins import register_plugin",
])
def test_import_order_and_repeated_catalog_loading_in_fresh_process(first_import):
    script = first_import + "\n" + dedent("""
        from contextlib import ExitStack
        from unittest.mock import patch
        from perf_benchmark.plugins import create_registry
        from perf_benchmark.plugins.executor.openai_chat import OpenAIChatExecutor

        first = create_registry()
        specs = [first.resolve(stage, name)
                 for stage in first.STAGES for name in first.names(stage)]
        assert len(specs) == 18
        assert first.resolve("executor", "openai-chat").entrypoint is OpenAIChatExecutor
        with ExitStack() as stack:
            for spec in specs:
                stack.enter_context(patch.object(
                    spec.entrypoint, "__init__",
                    side_effect=AssertionError("catalog loading must not construct plugins"),
                ))
            second = create_registry()
            third = create_registry()
        assert first is not second and second is not third
        for spec in specs:
            assert second.resolve(spec.stage, spec.name) is spec
            assert third.resolve(spec.stage, spec.name) is spec
    """)
    result = subprocess.run(
        [sys.executable, "-W", "error", "-c", script],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
