import asyncio
import pytest

from perf_benchmark.core.models import Run, Session, Turn
from perf_benchmark.pipeline.execution import ExecutionEngine
from perf_benchmark.runtime.attempt import AttemptResult
from perf_benchmark.plugins.scheduler._closed_loop import SessionScheduler
from perf_benchmark.pipeline.payloads import PayloadRef


class Metrics:
    def __init__(self):
        self.completed = []

    def attach_response(self, trace):
        pass

    def record_attempt(self, turn, result):
        pass

    def record_turn(self, turn):
        self.completed.append(turn.id)

    def record_session(self, session):
        pass

    def record_occupancy(self, kind, at_ns, value):
        pass


class Sink:
    def __init__(self):
        self.sessions = []

    async def write_session(self, session):
        self.sessions.append((session.id, session.status))


async def test_execution_engine_owns_runtime_and_domain_lifecycle(
    trial_context,
    stage_context,
) -> None:
    calls = []

    class Runtime:
        async def release(self, prepared):
            pass

        async def close_session(self, session):
            pass

        async def prepare(self, run, ctx):
            calls.append("prepare")

        async def prepare_attempt(self, session, turn, live_history, ctx, attempt):
            assert live_history == {}
            calls.append(f"prepare-{turn.id}")
            return object()

        async def execute_attempt(self, session, turn, prepared, ctx, attempt, signal):
            calls.append(turn.id)
            return AttemptResult(
                turn.id, attempt, continuation_payload=b'{"role":"assistant","content":"ok"}'
            )

        async def close(self):
            calls.append("close")

    run = Run(name="engine")
    run_ctx = trial_context("scheduler", {"concurrency": 1}, run)
    trial = run_ctx.trial
    trial.parameters["concurrency"] = 1
    trial.start()
    metrics = Metrics()
    sink = Sink()
    run_ctx.measurements = metrics
    ctx = run_ctx
    engine = ExecutionEngine(
        run, Runtime(), metrics, sink, ctx, SessionScheduler(), stage_context("scheduler")
    )
    session = Session(
        id="session",
        trial_id=trial.id,
        turns=[
            Turn(
                id="turn",
                request_payload_ref=PayloadRef(0, 1),
            )
        ],
    )
    session.link()

    assert await engine.open()
    engine.open_ready_window(1)
    await engine.prepare_session(session)
    await engine.run(session)
    await engine.close()

    assert calls == ["prepare", "prepare-turn", "turn", "close"]
    assert metrics.completed == ["turn"]
    assert session.status == "succeeded"
    assert trial.succeeded_turns == 1


async def test_execution_engine_releases_live_history_after_session(
    trial_context,
    stage_context,
) -> None:
    histories = []

    class Runtime:
        async def release(self, prepared):
            pass

        async def close_session(self, session):
            pass

        async def prepare(self, run, ctx):
            pass

        async def prepare_attempt(self, session, turn, live_history, ctx, attempt):
            histories.append(live_history)
            if turn.ordinal:
                assert live_history == {"first": b'{"role":"assistant","content":"answer"}'}
            return object()

        async def execute_attempt(self, session, turn, prepared, ctx, attempt, signal):
            continuation = b'{"role":"assistant","content":"answer"}' if turn.ordinal == 0 else None
            return AttemptResult(turn.id, attempt, continuation_payload=continuation)

        async def close(self):
            pass

    run = Run(name="live-history")
    run_ctx = trial_context("scheduler", {"concurrency": 1}, run)
    trial = run_ctx.trial
    trial.parameters["concurrency"] = 1
    trial.start()
    engine = ExecutionEngine(
        run,
        Runtime(),
        Metrics(),
        Sink(),
        run_ctx,
        SessionScheduler(),
        stage_context("scheduler"),
    )
    session = Session(
        id="session",
        turns=[
            Turn(id="first", ordinal=0, request_payload_ref=PayloadRef(0, 1)),
            Turn(id="second", ordinal=1, request_payload_ref=PayloadRef(1, 1)),
        ],
    )
    session.link()

    assert await engine.open()
    engine.open_ready_window(1)
    await engine.prepare_session(session)
    await engine.run(session)

    assert histories[0] == {}
    assert histories[1] == {}


async def test_execution_engine_skips_prepare_when_already_cancelled(
    trial_context,
    stage_context,
) -> None:
    calls = []

    class Runtime:
        async def release(self, prepared):
            pass

        async def close_session(self, session):
            pass

        async def prepare(self, run, ctx):
            calls.append("prepare")

        async def close(self):
            calls.append("close")

    run = Run(name="cancel")
    run_ctx = trial_context("scheduler", {"concurrency": 1}, run)
    trial = run_ctx.trial
    trial.parameters["concurrency"] = 1
    trial.start()
    run_ctx.cancellation.cancel("stop")
    engine = ExecutionEngine(
        run,
        Runtime(),
        Metrics(),
        Sink(),
        run_ctx,
        SessionScheduler(),
        stage_context("scheduler"),
    )

    assert not await engine.open()
    await engine.close()

    assert calls == ["close"]


async def test_execution_engine_bounds_ready_requests_to_concurrency(
    trial_context,
    stage_context,
) -> None:
    class Runtime:
        async def prepare(self, run, ctx):
            pass

        async def close(self):
            pass

        async def release(self, prepared):
            pass

        async def close_session(self, session):
            pass

        async def prepare_attempt(self, session, turn, live_history, ctx, attempt):
            return object()

    run = Run(name="ready-window")
    run_ctx = trial_context("scheduler", {"concurrency": 2}, run)
    engine = ExecutionEngine(
        run,
        Runtime(),
        Metrics(),
        Sink(),
        run_ctx,
        SessionScheduler(),
        stage_context("scheduler"),
    )
    sessions = [
        Session(
            id=f"session-{index}",
            turns=[
                Turn(
                    id=f"turn-{index}",
                    request_payload_ref=PayloadRef(index, 1),
                )
            ],
        )
        for index in range(3)
    ]
    await engine.open()
    engine.open_ready_window(2)

    await engine.prepare_session(sessions[0])
    await engine.prepare_session(sessions[1])
    blocked = asyncio.create_task(engine.prepare_session(sessions[2]))
    await asyncio.sleep(0)

    assert len(engine.ready_turns) == 2
    assert not blocked.done()
    engine._take_ready(sessions[0].turns[0])
    await blocked
    assert len(engine.ready_turns) == 2

    await engine.close()


@pytest.mark.parametrize("phase", ["prepare", "admission", "active", "retry", "retry_admission"])
@pytest.mark.parametrize("global_cancel", [True, False])
async def test_cancellation_closes_each_phase_without_running_remaining_turns(
    phase,
    global_cancel,
    trial_context,
    stage_context,
):
    from perf_benchmark.runtime.attempt import AttemptResult

    entered = asyncio.Event()
    released = []
    controls = []

    class Runtime:
        async def prepare(self, run, ctx):
            pass

        async def prepare_attempt(self, session, turn, history, ctx, attempt):
            if phase == "prepare":
                entered.set()
                await asyncio.Event().wait()
            return object()

        async def execute_attempt(self, session, turn, prepared, ctx, attempt, signal):
            if phase == "active":
                signal.bind(asyncio.current_task().cancel)
                entered.set()
                await asyncio.Event().wait()
            result = AttemptResult(
                turn.id, attempt, status="failed", error="transient", retryable=True
            )
            result.request.started_ns, result.request.http_status = 100, 503
            result.usage = {"completion_tokens": 7}
            return result

        async def release(self, prepared):
            if prepared not in released:
                released.append(prepared)

        async def close_session(self, session):
            pass

        async def close(self):
            pass

    class Policy(SessionScheduler):
        async def admit_attempt(self, turn, attempt, ctx):
            if phase == "admission" or (phase == "retry_admission" and attempt == 2):
                entered.set()
                await asyncio.Event().wait()

        async def run_turn(self, turn, control, ctx):
            controls.append(control)
            result = await control.send()
            if phase == "retry":
                entered.set()
                result = await control.retry(60)
            elif phase == "retry_admission":
                result = await control.retry(0)
            return result

    class Capture(Metrics):
        def __init__(self):
            super().__init__()
            self.attempts = []

        def record_attempt(self, turn, result):
            self.attempts.append((result.attempt, result.status))

    ctx = trial_context("scheduler")
    metrics, sink = Capture(), Sink()
    engine = ExecutionEngine(
        ctx.domain_run, Runtime(), metrics, sink, ctx, Policy(), stage_context("scheduler")
    )
    turns = [
        Turn(id=f"turn-{i}", ordinal=i, request_payload_ref=PayloadRef(i, 1)) for i in range(2)
    ]
    session = Session(turns=turns)
    session.link()
    await engine.open()
    engine.open_ready_window(1)
    try:
        if phase == "prepare":
            task = asyncio.create_task(engine.prepare_session(session))
        else:
            await engine.prepare_session(session)
            task = asyncio.create_task(engine.run(session))
        await asyncio.wait_for(entered.wait(), 1)
        if global_cancel:
            ctx.cancellation.cancel("stop")
            await asyncio.wait_for(task, 1)
        elif phase == "prepare":
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            await engine.cancel(session, "stop")
            await asyncio.wait_for(task, 1)
        assert turns[1].status == "pending"
        assert engine.in_flight == engine.active_sessions == 0
        assert metrics.completed == ([] if phase == "prepare" else ["turn-0"])
        assert len(metrics.attempts) == (0 if phase in {"prepare", "admission"} else 1)
        if phase in {"retry", "retry_admission"}:
            assert turns[0].status == "cancelled"
            assert turns[0].measurements.request.http_status == 503
            assert turns[0].measurements.request.started_ns == 100
            assert turns[0].measurements.request.attempts == 1
            assert turns[0].usage == {"completion_tokens": 7}
        if controls:
            with pytest.raises(RuntimeError):
                await controls[0].send()
            with pytest.raises(RuntimeError):
                await controls[0].retry(0)
    finally:
        await engine.close()
