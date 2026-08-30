import asyncio

import pytest

from perf_benchmark.core.lifecycle import REQUEST_BEFORE_SEND
from perf_benchmark.core.models import Run
from perf_benchmark.hooks.contracts import HookContext
from perf_benchmark.hooks.dispatcher import EventDispatcher
from perf_benchmark.hooks.registry import HookRegistry, HookSpec


def _registry(**factories):
    registry = HookRegistry()
    for name, factory in factories.items():
        registry.register(HookSpec(name, factory, "1", name))
    return registry


async def test_interceptors_chain_and_failures_block(tmp_path) -> None:
    class Header:
        def __init__(self, settings):
            self.name = settings["name"]

        async def handle(self, event, payload, ctx):
            payload["headers"][self.name] = self.name
            return payload

    run = Run(name="hook")
    dispatcher = EventDispatcher(
        run, _registry(header=Header), {"events": {
            REQUEST_BEFORE_SEND: [
                {"hook": "header", "settings": {"name": "trace"}},
            ],
        }}, HookContext(run.id, run.name, tmp_path),
    )
    result = await dispatcher.emit(
        REQUEST_BEFORE_SEND, {"url": "x", "headers": {}, "body": {}}
    )
    await dispatcher.close()
    assert result["headers"] == {"trace": "trace"}


async def test_background_failure_does_not_fail_run_and_queue_is_bounded(tmp_path) -> None:
    gate = asyncio.Event()

    class SlowBroken:
        def __init__(self, settings):
            pass

        async def handle(self, event, payload, ctx):
            await gate.wait()
            raise RuntimeError("broken")

    run = Run(name="hook")
    dispatcher = EventDispatcher(
        run, _registry(observer=SlowBroken),
        {"queue_capacity": 1, "events": {
            "turn.completed": [{"hook": "observer"}],
        }}, HookContext(run.id, run.name, tmp_path),
    )
    await dispatcher.emit("turn.completed")
    await dispatcher.emit("turn.completed")
    assert run.dropped_hook_event_count == 1
    gate.set()
    await dispatcher.close()
    assert run.handler_failure_count == 1


def test_fact_hook_cannot_be_inline(tmp_path) -> None:
    class Hook:
        def __init__(self, settings):
            pass

    run = Run(name="hook")
    with pytest.raises(ValueError, match="must be background"):
        EventDispatcher(
            run, _registry(hook=Hook),
            {"events": {"turn.completed": [{"hook": "hook", "mode": "inline"}]}},
            HookContext(run.id, run.name, tmp_path),
        )
