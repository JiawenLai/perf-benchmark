import asyncio

from perf_benchmark.core.models import Run, Session, Turn
from perf_benchmark.plugins.builtin.scheduler.closed_loop import ClosedLoopScheduler


async def _sessions(count):
    for index in range(count):
        yield Session(id=f"s{index}", turns=[Turn(
            id=f"t{index}", request_messages=[{"role": "user", "content": "q"}],
        )])


class Metrics:
    async def record(self, fact):
        pass

    async def complete_turn(self, turn):
        turn.metrics["e2e"] = {
            "unit": "ms", "availability": "available", "unavailable_reason": None,
            "source": "mock", "statistics": {"value": 1.0},
        }


class Sink:
    def __init__(self):
        self.sessions = []
        self.turns = []

    async def write_trial(self, trial):
        pass

    async def write_session(self, session):
        if session.status != "running":
            self.sessions.append(session.id)

    async def write_turn(self, turn):
        self.turns.append(turn.id)


async def test_closed_loop_bounds_concurrency_and_persists_incrementally(stage_context) -> None:
    active = maximum = 0
    calls = []

    class Runtime:
        async def prepare(self, run, ctx):
            calls.append("prepare")

        async def execute_turn(self, session, turn, ctx):
            nonlocal active, maximum
            active += 1
            maximum = max(maximum, active)
            await asyncio.sleep(0.01)
            active -= 1
            return [{"role": "assistant", "content": turn.id}]

        async def close(self):
            calls.append("close")

    run = Run(name="scheduler")
    ctx = stage_context("scheduler", {"concurrency": 2}, run)
    metrics, sink = Metrics(), Sink()
    ctx.run.measurements = metrics

    await ClosedLoopScheduler().schedule(
        run, _sessions(5), Runtime(), metrics, sink, ctx
    )

    assert maximum == 2
    assert calls == ["prepare", "close"]
    assert len(sink.turns) == len(sink.sessions) == 5
    assert ctx.run.trial.session_count == 5
