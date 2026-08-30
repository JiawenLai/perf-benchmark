import asyncio
from dataclasses import FrozenInstanceError

import pytest

from perf_benchmark.core.errors import HookExecutionError
from perf_benchmark.core.lifecycle import REQUEST_BEFORE_SEND
from perf_benchmark.core.logging import configure_logging
from perf_benchmark.core.models import Run
from perf_benchmark.hooks.contracts import HookContext
from perf_benchmark.hooks.dispatcher import EventDispatcher
from perf_benchmark.hooks.registry import HookRegistry, HookSpec


def _registry(**factories) -> HookRegistry:
    registry = HookRegistry()
    for name, factory in factories.items():
        registry.register(HookSpec(name, factory, "1", name))
    return registry


async def test_inline_interceptors_chain_payload_in_configuration_order(tmp_path) -> None:
    calls = []

    class AddHeader:
        def __init__(self, settings):
            self.value = settings["value"]

        async def handle(self, event, payload, ctx):
            calls.append(self.value)
            payload["headers"][self.value] = self.value
            return payload

    run = Run(name="hooks")
    registry = _registry(first=AddHeader, second=AddHeader)
    dispatcher = EventDispatcher(run, registry, {"events": {
        REQUEST_BEFORE_SEND: [
            {"hook": "first", "mode": "inline", "settings": {"value": "one"}},
            {"hook": "second", "mode": "inline", "settings": {"value": "two"}},
        ]
    }}, HookContext(run.id, run.name, tmp_path))

    payload = await dispatcher.emit(
        REQUEST_BEFORE_SEND,
        {"url": "http://example", "headers": {}, "body": {}},
        stage="scheduler",
    )

    assert calls == ["one", "two"]
    assert payload["headers"] == {"one": "one", "two": "two"}


async def test_background_hooks_receive_frozen_snapshot_and_join_at_barrier(tmp_path) -> None:
    calls = []

    class Observer:
        def __init__(self, settings):
            pass

        async def handle(self, event, payload, ctx):
            await asyncio.sleep(0)
            with pytest.raises(TypeError):
                payload["status"] = "changed"
            with pytest.raises(FrozenInstanceError):
                event.name = "changed"
            calls.append((event.name, ctx.stage))

    run = Run(name="background")
    dispatcher = EventDispatcher(
        run,
        _registry(observer=Observer),
        {"events": {"turn.completed": [{"hook": "observer"}]}},
        HookContext(run.id, run.name, tmp_path),
    )
    await dispatcher.emit("turn.completed", {"status": "succeeded"}, stage="scheduler")
    assert calls == []
    await dispatcher.barrier("scheduler")
    assert calls == [("turn.completed", "scheduler")]


async def test_background_failure_is_raised_at_barrier_without_recursion(tmp_path) -> None:
    class Broken:
        def __init__(self, settings):
            pass

        async def handle(self, event, payload, ctx):
            raise RuntimeError("broken")

    run = Run(name="failure")
    dispatcher = EventDispatcher(
        run,
        _registry(broken=Broken),
        {"events": {"turn.completed": [{"hook": "broken"}]}},
        HookContext(run.id, run.name, tmp_path),
    )
    await dispatcher.emit("turn.completed", stage="scheduler")
    with pytest.raises(HookExecutionError, match="broken"):
        await dispatcher.barrier("scheduler")
    assert [event["name"] for event in run.events] == ["turn.completed", "handler.failed"]


async def test_unconfigured_event_has_no_background_work(tmp_path) -> None:
    run = Run(name="empty")
    dispatcher = EventDispatcher(run, HookRegistry(), {}, HookContext(run.id, run.name, tmp_path))
    await dispatcher.emit("run.started", stage="coordinator")
    await dispatcher.barrier("coordinator")
    assert run.events[0]["name"] == "run.started"


def test_global_logging_is_configured_without_hook(capsys) -> None:
    configure_logging({"level": "INFO", "stream": "stderr"})
    import logging
    logging.getLogger("perf_benchmark.test").info("configured logging")
    assert "configured logging" in capsys.readouterr().err
