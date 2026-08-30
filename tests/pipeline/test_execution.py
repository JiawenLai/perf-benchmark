from perf_benchmark.core.models import Run, Session, Turn
from perf_benchmark.pipeline.execution import ExecutionEngine


class Metrics:
    def __init__(self):
        self.completed = []

    async def record(self, fact):
        pass

    async def complete_turn(self, turn):
        self.completed.append(turn.id)


class Sink:
    def __init__(self):
        self.turns = []
        self.sessions = []
        self.trials = []

    async def write_turn(self, turn):
        self.turns.append((turn.id, turn.status))

    async def write_session(self, session):
        self.sessions.append((session.id, session.status))

    async def write_trial(self, trial):
        self.trials.append((trial.id, trial.status))


async def test_execution_engine_owns_runtime_and_domain_lifecycle(
    stage_context,
) -> None:
    calls = []

    class Runtime:
        async def prepare(self, run, ctx):
            calls.append("prepare")

        async def execute_turn(self, session, turn, ctx):
            calls.append(turn.id)
            return [{"role": "assistant", "content": "ok"}]

        async def close(self):
            calls.append("close")

    run = Run(name="engine")
    ctx = stage_context("scheduler", {"concurrency": 1}, run).run
    metrics = Metrics()
    sink = Sink()
    ctx.measurements = metrics
    engine = ExecutionEngine(run, Runtime(), metrics, sink, ctx)
    session = Session(
        id="session",
        trial_id=ctx.trial.id,
        turns=[Turn(
            id="turn",
            request_messages=[{"role": "user", "content": "q"}],
        )],
    )
    session.link()

    assert await engine.open()
    await engine.run(session)
    await engine.close("completed")

    assert calls == ["prepare", "turn", "close"]
    assert metrics.completed == ["turn"]
    assert session.status == "succeeded"
    assert ctx.trial.status == "succeeded"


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
    ctx = stage_context("scheduler", {"concurrency": 1}, run).run
    ctx.cancellation.cancel("stop")
    engine = ExecutionEngine(run, Runtime(), Metrics(), Sink(), ctx)

    assert not await engine.open()
    await engine.close("cancelled")

    assert calls == ["close"]
    assert ctx.trial.status == "cancelled"
    assert ctx.trial.error == "stop"
