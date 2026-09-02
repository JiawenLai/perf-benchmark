import asyncio

from perf_benchmark.core.models import Run, Session, Turn
from perf_benchmark.pipeline.execution import ExecutionEngine
from perf_benchmark.pipeline.contracts import TurnExecutionResult
from perf_benchmark.pipeline.payloads import PayloadRef


class Metrics:
    def __init__(self):
        self.completed = []

    def attach_response(self, trace):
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
    stage_context,
) -> None:
    calls = []

    class Runtime:
        async def prepare(self, run, ctx):
            calls.append("prepare")

        async def prepare_turn(self, session, turn, live_history, ctx):
            assert live_history == {}
            calls.append(f"prepare-{turn.id}")
            return object()

        async def execute_turn(self, session, turn, prepared, ctx):
            calls.append(turn.id)
            return TurnExecutionResult(b'{"role":"assistant","content":"ok"}', 2)

        async def close(self):
            calls.append("close")

    run = Run(name="engine")
    run_ctx = stage_context(
        "scheduler", {"concurrency": 1}, run
    ).run
    trial = run_ctx.trial
    trial.parameters["concurrency"] = 1
    trial.start()
    metrics = Metrics()
    sink = Sink()
    run_ctx.measurements = metrics
    ctx = run_ctx.for_trial(run, trial)
    engine = ExecutionEngine(run, Runtime(), metrics, sink, ctx)
    session = Session(
        id="session",
        trial_id=trial.id,
        turns=[Turn(
            id="turn",
            request_payload_ref=PayloadRef(
                0, 1
            ),
        )],
    )
    session.link()

    assert await engine.open()
    engine.open_ready_window(1)
    await engine.prepare_session(session)
    await engine.run(session)
    await engine.close("completed")

    assert calls == ["prepare", "prepare-turn", "turn", "close"]
    assert metrics.completed == ["turn"]
    assert session.status == "succeeded"
    assert trial.status == "succeeded"
    assert not hasattr(session.turns[0], "response_messages")
    assert not hasattr(session.turns[0], "response_payload_ref")


async def test_execution_engine_releases_live_history_after_session(
    stage_context,
) -> None:
    histories = []

    class Runtime:
        async def prepare(self, run, ctx):
            pass

        async def prepare_turn(self, session, turn, live_history, ctx):
            histories.append(live_history)
            if turn.ordinal:
                assert live_history == {
                    "first": b'{"role":"assistant","content":"answer"}'
                }
            return object()

        async def execute_turn(self, session, turn, prepared, ctx):
            continuation = (
                b'{"role":"assistant","content":"answer"}'
                if turn.ordinal == 0
                else None
            )
            return TurnExecutionResult(continuation, 6)

        async def close(self):
            pass

    run = Run(name="live-history")
    run_ctx = stage_context("scheduler", {"concurrency": 1}, run).run
    trial = run_ctx.trial
    trial.parameters["concurrency"] = 1
    trial.start()
    engine = ExecutionEngine(
        run,
        Runtime(),
        Metrics(),
        Sink(),
        run_ctx.for_trial(run, trial),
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
    stage_context,
) -> None:
    calls = []

    class Runtime:
        async def prepare(self, run, ctx):
            calls.append("prepare")

        async def close(self):
            calls.append("close")

    run = Run(name="cancel")
    run_ctx = stage_context(
        "scheduler", {"concurrency": 1}, run
    ).run
    trial = run_ctx.trial
    trial.parameters["concurrency"] = 1
    trial.start()
    run_ctx.cancellation.cancel("stop")
    engine = ExecutionEngine(
        run,
        Runtime(),
        Metrics(),
        Sink(),
        run_ctx.for_trial(run, trial),
    )

    assert not await engine.open()
    await engine.close("cancelled")

    assert calls == ["close"]
    assert trial.status == "cancelled"
    assert trial.error == "stop"


async def test_execution_engine_bounds_ready_requests_to_concurrency(
    stage_context,
) -> None:
    class Runtime:
        async def prepare_turn(self, session, turn, live_history, ctx):
            return object()

    run = Run(name="ready-window")
    run_ctx = stage_context("scheduler", {"concurrency": 2}, run).run
    engine = ExecutionEngine(
        run,
        Runtime(),
        Metrics(),
        Sink(),
        run_ctx.for_trial(run, run_ctx.trial),
    )
    sessions = [
        Session(
            id=f"session-{index}",
            turns=[Turn(
                id=f"turn-{index}",
                request_payload_ref=PayloadRef(index, 1),
            )],
        )
        for index in range(3)
    ]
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
