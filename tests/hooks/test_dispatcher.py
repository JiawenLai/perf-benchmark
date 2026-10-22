import asyncio

import pytest

from perf_benchmark.core.lifecycle import (
    EVENT_NAMES,
    RUN_BEFORE_START,
    TRIAL_BEFORE_START,
)
from perf_benchmark.core.models import Run
from perf_benchmark.hooks.deadline import RELEASE_GRACE_SECONDS, _abandoned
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


def _background(tmp_path, hook, config):
    run = Run(name="hook")
    dispatcher = EventDispatcher(
        run, _registry(hook=hook), config, HookContext(run.id, run.name, tmp_path),
    )
    return run, dispatcher


class _Never:
    def __init__(self, settings):
        del settings

    async def handle(self, event, payload, ctx):
        del event, payload, ctx
        await asyncio.Event().wait()


def _timeout_failure(run):
    failures = [item for item in run.diagnostics if item["name"] == "handler.failed"]
    assert len(failures) == 1
    assert failures[0]["data"]["hook"] == "hook"
    assert "TimeoutError" in failures[0]["data"]["error"]
    assert "hook" in failures[0]["data"]["error"]
    return failures[0]


async def test_never_returning_hook_times_out(tmp_path) -> None:
    started = asyncio.Event()

    class Hook(_Never):
        async def handle(self, event, payload, ctx):
            started.set()
            await super().handle(event, payload, ctx)

    run, dispatcher = _background(
        tmp_path, Hook, {"timeout_seconds": 0.05, "events": {"turn.completed": [{"hook": "hook"}]}},
    )
    await dispatcher.emit("turn.completed")
    await started.wait()
    await asyncio.wait_for(dispatcher.barrier(), 1)
    assert run.handler_failure_count == 1
    _timeout_failure(run)
    assert not dispatcher._workers[0].task.done()
    await dispatcher.close()
    assert run.handler_failure_count == 1
    assert asyncio.all_tasks() == {asyncio.current_task()}


async def test_worker_processes_the_next_event_after_a_timeout(tmp_path) -> None:
    started = asyncio.Event()
    finished = asyncio.Event()
    seen = []

    class Hook:
        def __init__(self, settings):
            del settings

        async def handle(self, event, payload, ctx):
            del event, ctx
            seen.append(payload["n"])
            if payload["n"] == 1:
                started.set()
                await asyncio.Event().wait()
            finished.set()

    run, dispatcher = _background(
        tmp_path, Hook, {
            "timeout_seconds": 30,
            "events": {"turn.completed": [{"hook": "hook", "timeout_seconds": 0.05}]},
        },
    )
    await dispatcher.emit("turn.completed", {"n": 1})
    await started.wait()
    await dispatcher.emit("turn.completed", {"n": 2})
    await asyncio.wait_for(finished.wait(), 1)
    assert seen == [1, 2]
    assert run.handler_failure_count == 1
    _timeout_failure(run)
    assert not dispatcher._workers[0].task.done()
    await dispatcher.close()
    assert run.handler_failure_count == 1


async def test_close_returns_when_a_hook_swallows_cancellation(tmp_path) -> None:
    timeout = 0.05
    stop = asyncio.Event()

    class Swallow:
        def __init__(self, settings):
            del settings

        async def handle(self, event, payload, ctx):
            del event, ctx
            if payload["n"] == 2:
                return
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await stop.wait()

    run, dispatcher = _background(
        tmp_path, Swallow,
        {"timeout_seconds": timeout, "events": {"turn.completed": [{"hook": "hook"}]}},
    )
    await dispatcher.emit("turn.completed", {"n": 1})
    await dispatcher.emit("turn.completed", {"n": 2})
    try:
        await asyncio.wait_for(
            dispatcher.close(), timeout + RELEASE_GRACE_SECONDS + 0.25,
        )
    finally:
        stop.set()
    await asyncio.sleep(0)
    assert run.handler_failure_count == 1
    _timeout_failure(run)
    leftover = [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
    if leftover:
        await asyncio.wait(leftover, timeout=1)


async def test_caller_cancelled_during_release_grace_propagates(tmp_path) -> None:
    timeout = 0.05
    in_grace = asyncio.Event()
    stop = asyncio.Event()

    class Swallow:
        def __init__(self, settings):
            del settings

        async def handle(self, event, payload, ctx):
            del event, ctx
            if payload["n"] == 1:
                return
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                in_grace.set()
                await stop.wait()

    run, dispatcher = _background(
        tmp_path, Swallow,
        {"timeout_seconds": timeout, "events": {"turn.completed": [{"hook": "hook"}]}},
    )
    await dispatcher.emit("turn.completed", {"n": 1})
    await dispatcher.barrier()
    worker = dispatcher._workers[0].task
    worker.cancel()
    await asyncio.wait_for(asyncio.wait({worker}), 1)
    assert worker.done()
    await dispatcher.emit("turn.completed", {"n": 2})
    close_task = asyncio.create_task(dispatcher.close())
    try:
        await asyncio.wait_for(in_grace.wait(), timeout + 0.5)
        close_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(close_task, RELEASE_GRACE_SECONDS + 0.5)
        assert run.handler_failure_count == 1
        _timeout_failure(run)
    finally:
        stop.set()
    await asyncio.sleep(0)


async def test_hook_cleanup_after_cancel_is_not_a_second_failure(tmp_path) -> None:
    timeout = 0.05
    finished = asyncio.Event()

    class Cleanup:
        def __init__(self, settings):
            del settings

        async def handle(self, event, payload, ctx):
            del event, payload, ctx
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await asyncio.sleep(0.2)
                finished.set()

    run, dispatcher = _background(
        tmp_path, Cleanup,
        {"timeout_seconds": timeout, "events": {"turn.completed": [{"hook": "hook"}]}},
    )
    await dispatcher.emit("turn.completed")
    await asyncio.wait_for(dispatcher.close(), timeout + 0.2 + 0.3)
    assert finished.is_set()
    assert run.handler_failure_count == 1
    _timeout_failure(run)
    assert asyncio.all_tasks() == {asyncio.current_task()}


def test_abandoned_hook_does_not_warn_when_the_loop_closes(tmp_path, caplog) -> None:
    import gc
    import logging
    import warnings

    class Swallow:
        def __init__(self, settings):
            del settings

        async def handle(self, event, payload, ctx):
            del event, payload, ctx
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await asyncio.Event().wait()

    async def scenario():
        run, dispatcher = _background(
            tmp_path, Swallow,
            {"timeout_seconds": 0.05, "events": {"turn.completed": [{"hook": "hook"}]}},
        )
        await dispatcher.emit("turn.completed")
        await dispatcher.close()
        assert run.handler_failure_count == 1
        pending = [
            task for task in asyncio.all_tasks()
            if task is not asyncio.current_task() and not task.done()
        ]
        assert pending == []
        assert any(not task.done() for task in _abandoned)

    caplog.set_level(logging.ERROR, logger="asyncio")
    loop = asyncio.new_event_loop()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            loop.run_until_complete(scenario())
            gc.collect()
            loop.close()
            gc.collect()
    finally:
        if not loop.is_closed():
            loop.close()
    assert "Task was destroyed but it is pending" not in caplog.text


async def test_close_is_bounded_when_a_hook_never_returns(tmp_path) -> None:
    run, dispatcher = _background(
        tmp_path, _Never, {"timeout_seconds": 0.05, "events": {"turn.completed": [{"hook": "hook"}]}},
    )
    await dispatcher.emit("turn.completed")
    await asyncio.wait_for(dispatcher.close(), 1)
    assert run.handler_failure_count == 1
    _timeout_failure(run)
    assert asyncio.all_tasks() == {asyncio.current_task()}


async def test_repeated_worker_cancellation_does_not_bypass_hook_timeout(tmp_path) -> None:
    started = asyncio.Event()

    class Hook(_Never):
        async def handle(self, event, payload, ctx):
            started.set()
            await super().handle(event, payload, ctx)

    run, dispatcher = _background(
        tmp_path, Hook, {"timeout_seconds": 0.05, "events": {"turn.completed": [{"hook": "hook"}]}},
    )
    await dispatcher.emit("turn.completed")
    await started.wait()
    worker = dispatcher._workers[0].task
    for _ in range(5):
        worker.cancel()
    resumed = asyncio.Event()
    asyncio.get_running_loop().call_soon(resumed.set)
    await resumed.wait()
    assert not worker.done()
    await asyncio.wait_for(dispatcher.close(), 1)
    assert run.handler_failure_count == 1
    _timeout_failure(run)
    assert asyncio.all_tasks() == {asyncio.current_task()}


async def test_abandon_drains_a_dead_worker_within_the_hook_timeout(tmp_path) -> None:
    first = asyncio.Event()

    class Hook:
        def __init__(self, settings):
            del settings

        async def handle(self, event, payload, ctx):
            del event, ctx
            if payload["n"] == 1:
                first.set()
                return
            await asyncio.Event().wait()

    run, dispatcher = _background(
        tmp_path, Hook, {"timeout_seconds": 0.05, "events": {"turn.completed": [{"hook": "hook"}]}},
    )
    await dispatcher.emit("turn.completed", {"n": 1})
    await first.wait()
    # task_done runs before the worker blocks on the next get, so barrier
    # returns only after that hook has left _invoke.
    await dispatcher.barrier()
    worker = dispatcher._workers[0].task
    worker.cancel()
    await asyncio.wait_for(asyncio.wait({worker}), 1)
    assert worker.done()
    await dispatcher.emit("turn.completed", {"n": 2})
    await asyncio.wait_for(dispatcher.close(), 1)
    assert run.handler_failure_count == 1
    _timeout_failure(run)
    assert asyncio.all_tasks() == {asyncio.current_task()}


async def test_worker_cancellation_lets_a_running_hook_finish(tmp_path) -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    class Hook:
        def __init__(self, settings):
            del settings

        async def handle(self, event, payload, ctx):
            del event, payload, ctx
            started.set()
            await release.wait()
            raise RuntimeError("broken")

    run, dispatcher = _background(
        tmp_path, Hook, {"events": {"turn.completed": [{"hook": "hook"}]}},
    )
    await dispatcher.emit("turn.completed")
    await started.wait()
    worker = dispatcher._workers[0].task
    worker.cancel()
    worker.cancel()
    release.set()
    await asyncio.wait_for(dispatcher.close(), 1)
    assert run.handler_failure_count == 1
    failure = run.diagnostics[-1]
    assert failure["name"] == "handler.failed"
    assert failure["data"]["hook"] == "hook"
    assert "RuntimeError" in failure["data"]["error"]
    assert "TimeoutError" not in failure["data"]["error"]
    assert asyncio.all_tasks() == {asyncio.current_task()}


async def test_cancelled_hook_counts_as_a_failure(tmp_path) -> None:
    class Hook:
        def __init__(self, settings):
            del settings

        async def handle(self, event, payload, ctx):
            del event, payload, ctx
            raise asyncio.CancelledError("stopped")

    run, dispatcher = _background(
        tmp_path, Hook, {"events": {"turn.completed": [{"hook": "hook"}]}},
    )
    await dispatcher.emit("turn.completed")
    await asyncio.wait_for(dispatcher.barrier(), 1)
    assert run.handler_failure_count == 1
    failure = run.diagnostics[-1]
    assert failure["data"]["hook"] == "hook"
    assert "CancelledError" in failure["data"]["error"]
    assert not dispatcher._workers[0].task.done()
    await dispatcher.close()
    assert run.handler_failure_count == 1
    assert asyncio.all_tasks() == {asyncio.current_task()}


@pytest.mark.parametrize(
    "value", [0, 0.0, -1, -0.01, "slow", float("nan"), float("inf"), float("-inf")],
)
def test_hook_timeout_rejects_values_that_are_not_finite_and_positive(tmp_path, value) -> None:
    run = Run(name="hook")
    with pytest.raises(ValueError, match="timeout_seconds"):
        EventDispatcher(
            run, _registry(), {"timeout_seconds": value}, HookContext(run.id, run.name, tmp_path),
        )


@pytest.mark.parametrize("value", [0, -1, "slow"])
def test_hook_entry_timeout_rejects_values_that_are_not_finite_and_positive(tmp_path, value) -> None:
    with pytest.raises(ValueError, match=r"hooks.events.turn.completed\[0\].timeout_seconds"):
        _background(
            tmp_path, _Never, {"events": {"turn.completed": [{"hook": "hook", "timeout_seconds": value}]}},
        )


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_hook_entry_timeout_rejects_non_finite_values(tmp_path, value) -> None:
    with pytest.raises(ValueError, match=r"hooks.events.turn.completed\[0\].timeout_seconds"):
        _background(
            tmp_path, _Never,
            {"events": {"turn.completed": [{"hook": "hook", "timeout_seconds": value}]}},
        )


@pytest.mark.parametrize("value", [True, False])
def test_hook_timeout_rejects_booleans_globally_and_per_binding(tmp_path, value) -> None:
    run = Run(name="hook")
    with pytest.raises(ValueError, match="hooks.timeout_seconds"):
        EventDispatcher(
            run, _registry(), {"timeout_seconds": value}, HookContext(run.id, run.name, tmp_path),
        )
    with pytest.raises(ValueError, match=r"hooks.events.turn.completed\[0\].timeout_seconds"):
        _background(
            tmp_path, _Never,
            {"events": {"turn.completed": [{"hook": "hook", "timeout_seconds": value}]}},
        )


def test_hook_timeout_defaults_to_30_seconds_and_entries_can_override_it(tmp_path) -> None:
    class Hook:
        def __init__(self, settings):
            del settings

    dispatcher = EventDispatcher(
        Run(name="hook"), _registry(hook=Hook), {"events": {
            "turn.completed": [{"hook": "hook"}],
            "session.completed": [{"hook": "hook", "timeout_seconds": 2.5}],
        }}, HookContext("run", "hook", tmp_path),
    )
    assert [worker.timeout for worker in dispatcher._workers] == [30.0, 2.5]
