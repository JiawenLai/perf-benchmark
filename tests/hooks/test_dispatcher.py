import asyncio

import pytest

from perf_benchmark.core.lifecycle import (
    EVENT_NAMES,
    RUN_BEFORE_START,
    TRIAL_BEFORE_START,
)
from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.hooks import HookContext, HookRegistry, HookSpec
from perf_benchmark.runtime.events import EventDispatcher


def _registry(**factories):
    registry = HookRegistry()
    for name, factory in factories.items():
        registry.register(HookSpec(name, factory, name))
    return registry


@pytest.mark.parametrize("event_name", [RUN_BEFORE_START, TRIAL_BEFORE_START])
async def test_interceptors_chain_before_returning(tmp_path, event_name) -> None:
    class Annotate:
        def __init__(self, settings):
            self.name = settings["name"]

        async def handle(self, event, payload, ctx):
            payload["name"] += f"-{self.name}"
            payload["metadata"][self.name] = True
            return payload

    run = Run(name="hook")
    dispatcher = EventDispatcher(
        run, _registry(annotate=Annotate), {"events": {
            event_name: [
                {"hook": "annotate", "settings": {"name": "first"}},
                {"hook": "annotate", "mode": "inline", "settings": {"name": "second"}},
            ],
        }}, HookContext(run.id, run.name, tmp_path),
    )
    result = await dispatcher.emit(
        event_name,
        {"name": "original", "metadata": {}},
    )
    await dispatcher.close()
    assert result == {"name": "original-first-second", "metadata": {"first": True, "second": True}}


@pytest.mark.parametrize("event_name", [RUN_BEFORE_START, TRIAL_BEFORE_START])
@pytest.mark.parametrize("partial", [True, False])
async def test_inline_emit_preserves_fields_and_copies_input(tmp_path, event_name, partial):
    class ChangeName:
        async def handle(self, event, payload, ctx):
            payload["name"] = "changed"
            return {"name": "returned"} if partial else None

    run = Run(name="hook")
    dispatcher = EventDispatcher(
        run, _registry(rename=lambda settings: ChangeName()),
        {"events": {event_name: [{"hook": "rename"}]}},
        HookContext(run.id, run.name, tmp_path),
    )
    original = {"name": "original", "metadata": {"tag": "kept"}}
    result = await dispatcher.emit(event_name, original)
    await dispatcher.close()
    assert result == {"name": "returned" if partial else "changed", "metadata": {"tag": "kept"}}
    assert original == {"name": "original", "metadata": {"tag": "kept"}}


@pytest.mark.parametrize("event_name", [RUN_BEFORE_START, TRIAL_BEFORE_START])
async def test_inline_emit_validates_without_subscribers(tmp_path, event_name):
    run = Run(name="hook")
    dispatcher = EventDispatcher(run, _registry(), {}, HookContext(run.id, run.name, tmp_path))
    original = {"name": "original", "metadata": {}}
    result = await dispatcher.emit(event_name, original)
    assert result == original and result is not original
    with pytest.raises(TypeError, match="requires a mapping"):
        await dispatcher.emit(event_name)
    with pytest.raises(ValueError, match="unsupported fields"):
        await dispatcher.emit(event_name, {**original, "parameters": {"concurrency": 10}})
    await dispatcher.close()


@pytest.mark.parametrize("event_name", [RUN_BEFORE_START, TRIAL_BEFORE_START])
async def test_inline_emit_rejects_non_mapping_hook_result(tmp_path, event_name):
    class Invalid:
        async def handle(self, event, payload, ctx):
            return "invalid"

    run = Run(name="hook")
    dispatcher = EventDispatcher(
        run, _registry(invalid=lambda settings: Invalid()),
        {"events": {event_name: [{"hook": "invalid"}]}},
        HookContext(run.id, run.name, tmp_path),
    )
    with pytest.raises(TypeError, match="must return a mapping"):
        await dispatcher.emit(event_name, {"name": "run", "metadata": {}})
    await dispatcher.close()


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


@pytest.mark.parametrize("event_name", sorted(EVENT_NAMES - {RUN_BEFORE_START, TRIAL_BEFORE_START}))
def test_fact_hook_cannot_be_inline(tmp_path, event_name) -> None:
    class Hook:
        def __init__(self, settings):
            pass

    run = Run(name="hook")
    with pytest.raises(ValueError, match="must be background"):
        EventDispatcher(
            run, _registry(hook=Hook),
            {"events": {event_name: [{"hook": "hook", "mode": "inline"}]}},
            HookContext(run.id, run.name, tmp_path),
        )


@pytest.mark.parametrize("event_name", [
    "stream.chunk.received", "session.before_start", "turn.before_execute", "request.before_send",
])
@pytest.mark.parametrize("mode", [None, "inline", "background"])
def test_retired_hook_event_cannot_be_configured(tmp_path, event_name, mode) -> None:
    class Hook:
        def __init__(self, settings):
            del settings

    run = Run(name="hook")
    subscription = {"hook": "hook"}
    if mode is not None:
        subscription["mode"] = mode
    with pytest.raises(ValueError, match="unknown hook event"):
        EventDispatcher(
            run,
            _registry(hook=Hook),
            {"events": {event_name: [subscription]}},
            HookContext(run.id, run.name, tmp_path),
        )


@pytest.mark.parametrize("event_name", [RUN_BEFORE_START, TRIAL_BEFORE_START])
async def test_interceptor_failure_stops_the_chain(tmp_path, event_name) -> None:
    calls = []

    class Broken:
        def __init__(self, settings):
            pass

        async def handle(self, event, payload, ctx):
            calls.append(event.name)
            raise RuntimeError("interceptor failed")

    run = Run(name="hook")
    dispatcher = EventDispatcher(
        run,
        _registry(broken=Broken),
        {"events": {event_name: [{"hook": "broken"}, {"hook": "broken"}]}},
        HookContext(run.id, run.name, tmp_path),
    )
    with pytest.raises(RuntimeError, match="interceptor failed"):
        await dispatcher.emit(event_name, {"name": "run", "metadata": {}})
    await dispatcher.close()
    assert calls == [event_name]
    assert run.handler_failure_count == 1


@pytest.mark.parametrize("event_name", [RUN_BEFORE_START, TRIAL_BEFORE_START])
@pytest.mark.parametrize("field", ["status", "parameters", "id"])
async def test_interceptor_rejects_undeclared_fields(tmp_path, event_name, field) -> None:
    class Invalid:
        def __init__(self, settings):
            pass

        async def handle(self, event, payload, ctx):
            return {**payload, field: "forbidden"}

    run = Run(name="hook")
    dispatcher = EventDispatcher(
        run,
        _registry(invalid=Invalid),
        {"events": {
            event_name: [{"hook": "invalid"}],
        }},
        HookContext(run.id, run.name, tmp_path),
    )
    with pytest.raises(ValueError, match="unsupported fields"):
        await dispatcher.emit(
            event_name,
            {"name": "run", "metadata": {}},
        )
    await dispatcher.close()


@pytest.mark.parametrize("event_name", [RUN_BEFORE_START, TRIAL_BEFORE_START])
def test_interceptors_cannot_be_background(tmp_path, event_name):
    run = Run(name="hook")
    with pytest.raises(ValueError, match="must be inline"):
        EventDispatcher(
            run, _registry(),
            {"events": {event_name: [{"hook": "unused", "mode": "background"}]}},
            HookContext(run.id, run.name, tmp_path),
        )


@pytest.mark.parametrize("event_name", ["session.started", "turn.started", "request.started"])
async def test_execution_observers_are_background_and_read_only(tmp_path, event_name):
    gate = asyncio.Event()
    observed = []

    class Observer:
        async def handle(self, event, payload, ctx):
            await gate.wait()
            with pytest.raises(TypeError):
                payload["metadata"]["tag"] = "changed"
            observed.append(payload["metadata"]["tag"])
            return {"metadata": {"tag": "ignored"}}

    run = Run(name="hook")
    dispatcher = EventDispatcher(
        run, _registry(observer=lambda settings: Observer()),
        {"events": {event_name: [{"hook": "observer"}]}},
        HookContext(run.id, run.name, tmp_path),
    )
    payload = {"metadata": {"tag": "original"}}
    result = await asyncio.wait_for(dispatcher.emit(event_name, payload), 1)
    assert result is payload
    assert observed == []
    payload["metadata"]["tag"] = "later"
    gate.set()
    await dispatcher.close()
    assert observed == ["original"]
    assert payload["metadata"]["tag"] == "later"
