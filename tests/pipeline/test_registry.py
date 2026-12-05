from collections.abc import Mapping
from operator import setitem
from typing import Any, cast
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from textwrap import dedent

import pytest

from perf_benchmark.core.errors import PluginNotFound
from perf_benchmark.pipeline.registry import StageRegistry
from perf_benchmark.plugins import create_registry


@pytest.mark.parametrize("factory_kind", ["class", "function"])
def test_binding_uses_parsed_frozen_settings_before_construction(factory_kind):
    registry = StageRegistry()
    calls = []
    settings = {"value": 7}

    class Plugin:
        def __init__(self, parsed):
            calls.append(("construct", parsed))
            self.settings = parsed

    def make_plugin(parsed):
        return Plugin(parsed)

    def parse(value):
        assert value == settings and value is not settings
        calls.append(("parse", value))
        return {"normalized": [value["value"]]}

    factory = Plugin if factory_kind == "class" else make_plugin
    attributes = dict(vars(factory))
    decorated = registry.register(
        stage="executor", name="sample", description="sample executor", settings_parser=parse,
    )(factory)

    assert decorated is factory
    assert dict(vars(factory)) == attributes
    spec = registry.resolve("executor", "sample")
    assert (spec.stage, spec.name, spec.description) == ("executor", "sample", "sample executor")
    assert spec.factory is factory
    assert spec.settings_parser is parse
    assert calls == []

    first = registry.bind("executor", "sample", settings)
    second = registry.bind("executor", "sample", settings)
    assert isinstance(first.plugin, Plugin) and isinstance(second.plugin, Plugin)
    assert first.plugin is not second.plugin
    assert first.spec is spec and second.spec is spec
    assert isinstance(first.settings, Mapping)
    assert dict(first.settings) == {"normalized": (7,)}
    with pytest.raises(TypeError):
        setitem(cast(dict, first.settings), "normalized", ())
    assert calls[0] == ("parse", settings)
    assert calls[2] == ("parse", settings)
    assert calls[1][0] == calls[3][0] == "construct"
    assert calls[1][1] is first.settings
    assert calls[3][1] is second.settings


def _empty_plugin(settings):
    return object()


def test_invalid_settings_fail_before_construction():
    registry = StageRegistry()

    def validate(settings):
        raise ValueError("invalid settings")

    @registry.register(
        stage="loader", name="sample", description="sample loader", settings_parser=validate,
    )
    def factory(settings):
        pytest.fail("invalid settings must not reach the factory")

    with pytest.raises(ValueError, match="invalid settings"):
        registry.bind("loader", "sample", {})


def test_binding_deep_freezes_fields_of_typed_settings():
    registry = StageRegistry()

    @dataclass(frozen=True, slots=True)
    class Settings:
        headers: dict[str, str]
        stops: list[str]

    @registry.register(
        stage="executor",
        name="typed",
        description="typed settings",
        settings_parser=lambda value: Settings(value["headers"], value["stops"]),
    )
    def factory(settings):
        return settings

    binding = registry.bind(
        "executor",
        "typed",
        {"headers": {"authorization": "secret"}, "stops": ["DONE"]},
    )

    assert isinstance(binding.settings, Settings)
    assert binding.settings.stops == ("DONE",)
    with pytest.raises(TypeError):
        binding.settings.headers["authorization"] = "changed"


def test_pipeline_binding_parses_every_stage_before_constructing_any_plugin():
    registry = StageRegistry()
    calls = []

    for stage in StageRegistry.STAGES:
        def parse(settings, stage=stage):
            calls.append(("parse", stage))
            if settings.get("invalid"):
                raise ValueError(f"invalid {stage}")
            return {"stage": stage}

        def factory(settings, stage=stage):
            calls.append(("construct", stage))
            return (stage, settings)

        registry.register(
            stage=stage, name="fixture", description=stage, settings_parser=parse,
        )(factory)

    pipeline: dict[str, Any] = {
        stage: {"plugin": "fixture", "settings": {}}
        for stage in StageRegistry.STAGES[:-1]
    }
    registry.register(
        stage="exporter", name="console", description="mandatory console",
        settings_parser=lambda settings: calls.append(("parse", "console")) or {},
    )(lambda settings: calls.append(("construct", "console")) or ("console", settings))
    pipeline["exporter"] = {"plugins": [{"plugin": "fixture", "settings": {"invalid": True}}]}
    with pytest.raises(ValueError, match="invalid exporter"):
        registry.bind_pipeline(pipeline)
    assert calls == [*(('parse', stage) for stage in StageRegistry.STAGES[:-1]), ("parse", "console"), ("parse", "exporter")]

    calls.clear()
    pipeline["exporter"]["plugins"][0]["settings"] = {}
    bindings = registry.bind_pipeline(pipeline)
    assert tuple(bindings) == StageRegistry.STAGES
    assert calls == [
        *(("parse", stage) for stage in StageRegistry.STAGES[:-1]),
        ("parse", "console"), ("parse", "exporter"),
        *(("construct", stage) for stage in StageRegistry.STAGES[:-1]),
        ("construct", "console"), ("construct", "exporter"),
    ]
    assert bindings["exporter"].name == "console,fixture"
    with pytest.raises(TypeError):
        setitem(cast(dict, bindings), "loader", bindings["loader"])


def test_exporter_console_is_implicit_and_additional_exporters_are_unique():
    registry = StageRegistry()
    for stage in StageRegistry.STAGES[:-1]:
        registry.register(
            stage=stage, name="fixture", description=stage,
            settings_parser=lambda value: value,
        )(_empty_plugin)
    for name in ("console", "html"):
        registry.register(
            stage="exporter", name=name, description=name,
            settings_parser=lambda value: value,
        )(_empty_plugin)
    pipeline = {
        **{stage: {"plugin": "fixture"} for stage in StageRegistry.STAGES[:-1]},
        "exporter": {},
    }
    bindings = registry.bind_pipeline(pipeline)
    assert bindings["exporter"].name == "console"

    pipeline["exporter"] = {"plugins": [{"plugin": "console"}]}
    with pytest.raises(ValueError, match="duplicate exporter plugin: console"):
        registry.bind_pipeline(pipeline)

    pipeline["exporter"] = {"plugins": [{"plugin": "html"}, {"plugin": "html"}]}
    with pytest.raises(ValueError, match="duplicate exporter plugin: html"):
        registry.bind_pipeline(pipeline)


@pytest.mark.parametrize(
    ("retired", "current"),
    (
        ("single-turn-closed-loop", "turn-closed-loop"),
        ("single-turn-open-loop", "turn-open-loop"),
        ("multi-turn-closed-loop", "session-closed-loop"),
        ("multi-turn-open-loop", "session-open-loop"),
    ),
)
def test_retired_scheduler_lookup_names_the_replacement(retired, current):
    with pytest.raises(PluginNotFound) as caught:
        create_registry().resolve("scheduler", retired)
    message = str(caught.value)
    assert current in message
    assert f"renamed to {current}" in message


def test_current_scheduler_names_resolve():
    registry = create_registry()
    for name in (
        "turn-closed-loop",
        "turn-open-loop",
        "session-closed-loop",
        "session-open-loop",
    ):
        assert registry.resolve("scheduler", name).name == name


def test_unknown_stage_and_plugin_fail_without_registration():
    registry = StageRegistry()
    with pytest.raises(ValueError, match="unknown stage: unknown"):
        registry.register(
            stage="unknown", name="sample", description="invalid stage",
            settings_parser=lambda value: value,
        )(_empty_plugin)
    assert all(registry.names(stage) == () for stage in StageRegistry.STAGES)
    with pytest.raises(PluginNotFound, match="plugin not found: executor:missing"):
        registry.bind("executor", "missing", {})


def test_names_are_scoped_by_stage_and_exact():
    registry = StageRegistry()
    for stage in ("loader", "executor"):
        registry.register(
            stage=stage, name="sample", description=stage, settings_parser=lambda value: value,
        )(_empty_plugin)
    assert registry.resolve("loader", "sample").description == "loader"
    assert registry.resolve("executor", "sample").description == "executor"
    with pytest.raises(PluginNotFound):
        registry.resolve("executor", "SAMPLE")


def test_copy_shares_definitions_but_isolates_registration_and_replacement():
    original = StageRegistry()

    @original.register(
        stage="loader", name="sample", description="original", settings_parser=lambda value: value,
    )
    def factory(settings):
        pytest.fail("copy must not construct a plugin")

    copied = original.copy()
    spec = original.resolve("loader", "sample")
    assert copied is not original
    assert copied.resolve("loader", "sample") is spec

    def parser(value):
        return value

    copied.register(
        stage="loader", name="sample", description="replacement",
        settings_parser=parser, replace=True,
    )(_empty_plugin)
    copied.register(
        stage="executor", name="extra", description="extra", settings_parser=parser,
    )(_empty_plugin)
    original.register(
        stage="saver", name="later", description="later", settings_parser=parser,
    )(_empty_plugin)
    assert original.resolve("loader", "sample") is spec
    assert copied.resolve("loader", "sample").factory is _empty_plugin
    assert original.names("executor") == ()
    assert copied.names("saver") == ()


def test_default_registry_replacement_does_not_change_other_or_future_copies():
    first = create_registry()
    second = create_registry()
    original = second.resolve("executor", "openai-chat")
    first.register(
        stage="executor", name="openai-chat", description="local replacement",
        settings_parser=lambda value: value, replace=True,
    )(_empty_plugin)
    third = create_registry()
    assert first.resolve("executor", "openai-chat").factory is _empty_plugin
    assert second.resolve("executor", "openai-chat") is original
    assert third.resolve("executor", "openai-chat") is original
    assert {
        "aimo_validation_aime", "codeforces", "aya",
        "openthoughts", "openr1_math", "opencodereasoning", "opencode_instruct",
        "agenttrove", "pubmedqa", "chinese_r1", "qasper", "codefeedback",
    } <= set(third.names("normalization"))
    assert sum(len(third.names(stage)) for stage in StageRegistry.STAGES) == 82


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
        assert len(specs) == 82
        assert first.resolve("executor", "openai-chat").factory is OpenAIChatExecutor
        with ExitStack() as stack:
            for spec in specs:
                stack.enter_context(patch.object(
                    spec.factory, "__init__",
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
