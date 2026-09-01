from perf_benchmark.core.models import Run, Session, Turn
from perf_benchmark.pipeline.execution import ExecutionEngine
from perf_benchmark.pipeline.contracts import TurnExecutionResult
from perf_benchmark.pipeline.payloads import PayloadRef


class Metrics:
    def __init__(self):
        self.completed = []

    async def record(self, fact):
        pass

    async def record_turn(self, turn):
        self.completed.append(turn.id)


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

        async def prepare_turn(self, session, turn, ctx):
            calls.append(f"prepare-{turn.id}")
            return object()

        async def execute_turn(self, session, turn, prepared, ctx):
            calls.append(turn.id)
            return TurnExecutionResult(None, 2)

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
                "request:0:1", 1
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
