"""Deterministic native-boundary faults against the real Python lifecycle."""

import asyncio
import threading

import pytest

from perf_benchmark.core.models import Session, Turn
from perf_benchmark.pipeline.contracts.executor import AttemptInput, AttemptPlan
from perf_benchmark.plugins.executor.openai_chat import OpenAIChatExecutor, validate
from perf_benchmark.runtime.attempt import AttemptSignal
from perf_benchmark.runtime.cancellation import CancellationToken
from perf_benchmark.runtime.http.native_result import NativeResult
from perf_benchmark.runtime.http.rust_executor import RustHttpExecutorRuntime


class ControlledAttempt:
    """Native awaitables separated at result, start notification, and settlement."""

    def __init__(self):
        loop = asyncio.get_running_loop()
        self.result_future = loop.create_future()
        self.started_future = loop.create_future()
        self.result_requested = asyncio.Event()
        self.started_requested = asyncio.Event()
        self.cancel_received = asyncio.Event()
        self.settlement_requested = asyncio.Event()
        self.allow_settlement = asyncio.Event()
        self.settled_done = False
        self.cancel_calls = self.settlement_calls = 0

    def result(self):
        self.result_requested.set()
        return self.result_future

    async def started(self):
        self.started_requested.set()
        return await self.started_future

    def cancel(self):
        self.cancel_calls += 1
        if not self.result_future.done():
            self.result_future.set_result(NativeResult(
                status="cancelled", error="cancelled", error_origin="client",
                retryable=False, started_ns=None, completed_ns=200,
                http_status=None, samples=(), usage={}, output_chars=0,
                finish_reason=None, incomplete_reason=None, response_error=None,
                response_error_code=None, continuation=None, continuation_valid=False,
                output_kind="text", trigger_ns=None, decision_ns=None, applied_ns=None,
            ))
        self.cancel_received.set()

    async def settled(self):
        self.settlement_calls += 1
        self.settlement_requested.set()
        await self.allow_settlement.wait()
        self.settled_done = True


class ControlledTrial:
    def __init__(self, attempt=None):
        self.attempt = attempt
        self.close_started = asyncio.Event()
        self.session_future = asyncio.get_running_loop().create_future()
        self.closed = False
        self.close_calls = 0
        self.closed_sessions = []

    def submit(self, body, command, *, cancelled):
        assert command["notify_start"] is True
        assert cancelled is False
        return self.attempt

    def close_session(self, session_id):
        self.closed_sessions.append(session_id)
        return self.session_future

    def close(self):
        self.close_calls += 1
        self.closed = True
        self.close_started.set()
        result = asyncio.get_running_loop().create_future()
        result.set_result(None)
        return result


async def _prepared_runtime(trial_context):
    ctx = trial_context("executor")
    payload = ctx.payloads.append(b'{"messages":[{"role":"user","content":"hi"}]}')
    ctx.payloads.seal()
    turn = Turn(id="turn", request_payload_ref=payload, requested_output_tokens=2)
    session = Session(id="session", turns=[turn])
    plugin = OpenAIChatExecutor(validate({"base_url": "http://localhost", "model": "test"}))
    runtime = RustHttpExecutorRuntime(plugin, plugin.settings, ctx.cancellation, "openai-chat")
    value = AttemptInput.capture(session, turn, {}, attempt=1, payloads=ctx.payloads)
    return ctx, runtime, await runtime.prepare_attempt(value)


@pytest.mark.parametrize("started_ns", [None, 100], ids=["never-started", "started"])
async def test_repeated_cancellation_joins_start_and_settlement_before_body_release(
    trial_context, started_ns,
):
    # Break caught: returning on cancellation before notification/settlement, or
    # starting a second release while the first one still owns native buffers.
    ctx, runtime, prepared = await _prepared_runtime(trial_context)
    handle = ControlledAttempt()
    native = runtime.native = ControlledTrial(handle)
    signal = AttemptSignal(AttemptPlan())
    notifications = []

    def started(at):
        notifications.append(at)
        execution.cancel()

    signal.started_callback = started
    execution = asyncio.create_task(runtime.execute_attempt(prepared, signal))
    views = [part for part in prepared.body.segments if isinstance(part, memoryview)]
    try:
        async with asyncio.timeout(3):
            await handle.result_requested.wait()
            await handle.started_requested.wait()
            execution.cancel()
            await handle.cancel_received.wait()
            # cancel() resolves the native result synchronously, so execute is
            # now joining the still-pending notification when this waiter runs.
            assert not execution.done()
            assert views and all(len(view) > 0 for view in views)
            handle.started_future.set_result(started_ns)
            await handle.settlement_requested.wait()
            first_release = await runtime.release(prepared)
            assert first_release is await runtime.release(prepared)
            assert first_release is not None and not first_release.done()
            assert not execution.done()
            assert all(len(view) > 0 for view in views)
            execution.cancel()
            handle.allow_settlement.set()
            result = await execution

        assert result.status == "cancelled"
        assert result.request.response_completed_ns == 200
        assert notifications == ([] if started_ns is None else [100])
        assert handle.cancel_calls == 1
        assert handle.settlement_calls == 1 and handle.settled_done
        assert signal.closed and prepared.release_done
        assert prepared.native_attempt is None
        for view in views:
            with pytest.raises(ValueError, match="released memoryview"):
                len(view)
        assert await runtime.release(prepared) is None
        await runtime.close()
        await runtime.close()
        assert native.closed and native.close_calls == 1
        assert not ctx.cancellation.is_cancelled()
    finally:
        # Also unblock result() if cancellation forwarding is the regression.
        handle.cancel()
        if not handle.started_future.done():
            handle.started_future.set_result(None)
        handle.allow_settlement.set()
        async with asyncio.timeout(3):
            await asyncio.gather(execution, return_exceptions=True)
            await runtime.close()
            await ctx.events.close()


async def test_trial_close_waits_for_session_cleanup_and_surfaces_its_failure():
    # Break caught: detached cleanup failures disappear, do not cancel the Run,
    # or close returns before already registered cleanup has completed.
    cancellation = CancellationToken()
    runtime = RustHttpExecutorRuntime(None, {}, cancellation, "openai-chat")
    native = runtime.native = ControlledTrial()
    await runtime.close_session("session")
    closing = asyncio.create_task(runtime.close())
    failure = RuntimeError("session transport cleanup failed")
    try:
        async with asyncio.timeout(3):
            await native.close_started.wait()
            assert not closing.done()
            assert not cancellation.is_cancelled()
            native.session_future.set_exception(failure)
            with pytest.raises(RuntimeError) as raised:
                await closing
        assert raised.value is failure
        assert cancellation.is_cancelled()
        assert cancellation.reason == "native cleanup failure"
        assert native.closed_sessions == ["session"]
        with pytest.raises(RuntimeError) as repeated:
            await runtime.close()
        assert repeated.value is failure
        assert native.close_calls == 1
    finally:
        if not native.session_future.done():
            native.session_future.set_result(None)
        await asyncio.gather(closing, return_exceptions=True)


@pytest.mark.parametrize("close_before_bind", [False, True], ids=["late-bind", "closed"])
@pytest.mark.parametrize("bind_before_callback", [False, True], ids=["callback-first", "bind-first"])
async def test_worker_trigger_before_binding_is_applied_once_unless_signal_closed(
    close_before_bind, bind_before_callback,
):
    # Break caught: a worker cancellation arriving before bind is lost, applied
    # twice by its queued callback, or applied after the owner closed the signal.
    signal = AttemptSignal(AttemptPlan())
    started, complete = asyncio.Event(), asyncio.Event()

    async def operation():
        started.set()
        await complete.wait()
        return "completed"

    task = asyncio.create_task(operation())
    try:
        async with asyncio.timeout(3):
            await started.wait()
            if bind_before_callback:
                # Keep the event loop here until trigger has queued its callback,
                # so bind runs before the queued _apply can run on the loop.
                worker = threading.Thread(target=signal.trigger, args=("deadline", 100), daemon=True)
                worker.start()
                worker.join(timeout=3)
                assert not worker.is_alive(), "worker trigger did not return"
            else:
                # Also retain the path where an unbound callback runs first.
                await asyncio.to_thread(signal.trigger, "deadline", 100)
            if close_before_bind:
                signal.close()
            signal.bind(task.cancel)
            signal.trigger("duplicate", 200, action="fail")
            if close_before_bind:
                complete.set()
                assert await task == "completed"
                assert task.cancelling() == 0
                assert signal.applied_ns is None
            else:
                with pytest.raises(asyncio.CancelledError):
                    await task
                assert task.cancelling() == 1
                assert signal.applied_ns >= signal.decision_ns
            assert signal.reason == "deadline"
            assert signal.trigger_ns == 100
            assert signal.origin == "scenario"
            assert signal.action == "cancel"
    finally:
        signal.close()
        complete.set()
        await asyncio.gather(task, return_exceptions=True)
