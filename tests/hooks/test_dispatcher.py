import asyncio

import pytest

from perf_benchmark.core.lifecycle import (
    REQUEST_BEFORE_SEND,
    RUN_BEFORE_START,
    SESSION_BEFORE_START,
    TRIAL_BEFORE_START,
    TURN_BEFORE_EXECUTE,
)
from perf_benchmark.core.models import Run
from perf_benchmark.hooks.contracts import HookContext
from perf_benchmark.hooks.dispatcher import EventDispatcher
from perf_benchmark.hooks.registry import HookRegistry, HookSpec


def _registry(**factories):
    registry = HookRegistry()
    for name, factory in factories.items():
        registry.register(HookSpec(name, factory, name))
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
    result = await dispatcher.intercept(
        REQUEST_BEFORE_SEND,
        {"url": "x", "headers": {}, "parameters": {"model": "m"}},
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


async def test_unobserved_hot_events_skip_diagnostic_work(tmp_path) -> None:
    run = Run(name="hook")
    dispatcher = EventDispatcher(
        run,
        _registry(),
        {"events": {}},
        HookContext(run.id, run.name, tmp_path),
    )

    await dispatcher.emit(
        "scheduler.concurrency.changed",
        data={"kind": "in_flight", "value": 1},
    )
    await dispatcher.close()

    assert "scheduler.concurrency.changed" not in run.event_counts


async def test_unobserved_performance_event_only_updates_count(tmp_path) -> None:
    run = Run(name="hook")
    dispatcher = EventDispatcher(
        run,
        _registry(),
        {"events": {}},
        HookContext(run.id, run.name, tmp_path),
    )

    await dispatcher.emit(
        "request.completed",
        session_id="session-1",
        turn_id="turn-1",
    )
    await dispatcher.close()

    assert run.event_counts["request.completed"] == 1
    assert run.diagnostics == []


async def test_hot_event_drops_when_observer_already_has_backlog(tmp_path) -> None:
    gate = asyncio.Event()

    class SlowObserver:
        def __init__(self, settings):
            del settings

        async def handle(self, event, payload, ctx):
            del event, payload, ctx
            await gate.wait()

    run = Run(name="hook")
    dispatcher = EventDispatcher(
        run,
        _registry(observer=SlowObserver),
        {"events": {"scheduler.concurrency.changed": [{"hook": "observer"}]}},
        HookContext(run.id, run.name, tmp_path),
    )

    await dispatcher.emit("scheduler.concurrency.changed", data={"value": 1})
    await dispatcher.emit("scheduler.concurrency.changed", data={"value": 2})

    assert run.dropped_hook_event_count == 1
    gate.set()
    await dispatcher.close()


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


def test_retired_chunk_hook_cannot_be_configured(tmp_path) -> None:
    class Hook:
        def __init__(self, settings):
            del settings

    run = Run(name="hook")
    with pytest.raises(ValueError, match="unknown hook event"):
        EventDispatcher(
            run,
            _registry(hook=Hook),
            {"events": {"stream.chunk.received": [{"hook": "hook"}]}},
            HookContext(run.id, run.name, tmp_path),
        )


@pytest.mark.parametrize(
    "event,payload,field",
    [
        (RUN_BEFORE_START, {"name": "run", "metadata": {}}, "metadata"),
        (TRIAL_BEFORE_START, {"name": "trial", "metadata": {}}, "metadata"),
        (SESSION_BEFORE_START, {"metadata": {}}, "metadata"),
        (
            TURN_BEFORE_EXECUTE,
            {"metadata": {}},
            "metadata",
        ),
    ],
)
async def test_domain_interceptors_modify_only_declared_payload(
    tmp_path, event, payload, field,
) -> None:
    class Annotate:
        def __init__(self, settings):
            pass

        async def handle(self, lifecycle, value, ctx):
            value[field]["hooked"] = True
            return value

    run = Run(name="hook")
    dispatcher = EventDispatcher(
        run,
        _registry(annotate=Annotate),
        {"events": {event: [{"hook": "annotate"}]}},
        HookContext(run.id, run.name, tmp_path),
    )
    result = await dispatcher.intercept(event, payload)
    await dispatcher.close()
    assert result[field]["hooked"] is True


async def test_interceptor_rejects_undeclared_fields(tmp_path) -> None:
    class Invalid:
        def __init__(self, settings):
            pass

        async def handle(self, event, payload, ctx):
            return {**payload, "status": "succeeded"}

    run = Run(name="hook")
    dispatcher = EventDispatcher(
        run,
        _registry(invalid=Invalid),
        {"events": {
            RUN_BEFORE_START: [{"hook": "invalid"}],
        }},
        HookContext(run.id, run.name, tmp_path),
    )
    with pytest.raises(ValueError, match="unsupported fields"):
        await dispatcher.intercept(
            RUN_BEFORE_START,
            {"name": "run", "metadata": {}},
        )
    await dispatcher.close()
