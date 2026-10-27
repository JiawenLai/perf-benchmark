"""Finite source DAG replay through complete Session runners and bounded admission."""
import asyncio
from time import perf_counter_ns

from perf_benchmark.core.validation import positive_int, positive_number
from perf_benchmark.pipeline.contracts import (
    GraphCoverage, LoadProfile, ResourceLimits, StopPlan, TrialPlan, TrialSchedulingFact,
)
from perf_benchmark.pipeline.contracts.scheduler import SchedulerPlugin
from perf_benchmark.plugins import register_plugin
from perf_benchmark.pipeline.scheduling.causal import CausalStrategy, run_graph


def parse_settings(settings):
    if set(settings) - {"max_active_sessions", "max_concurrency", "max_pending_requests", "time_scale"}:
        raise ValueError("causal replay accepts resource limits and time_scale only; no retries or cycling")
    parsed = dict(settings)
    for key in ("max_active_sessions", "max_concurrency"):
        positive_int(parsed.get(key), key)
    positive_int(parsed.setdefault("max_pending_requests", parsed["max_concurrency"]), "max_pending_requests")
    positive_number(parsed.setdefault("time_scale", 1.0), "time_scale")
    return parsed


@register_plugin(stage="scheduler", name="trace-causal", settings_parser=parse_settings,
                 description="Source dependency replay with atomic graph reservations")
class TraceCausalScheduler(SchedulerPlugin):
    def __init__(self, settings):
        self.settings = settings

    async def schedule(self, trials, ctx):
        settings = self.settings
        limit, concurrency = settings["max_active_sessions"], settings["max_concurrency"]
        plan = TrialPlan("trace-causal", StopPlan(), ResourceLimits(concurrency, limit, settings["max_pending_requests"]),
                         LoadProfile("trace-causal", max_active_sessions=limit, max_concurrency=concurrency, arrival_distribution="timeline"))
        strategy = CausalStrategy(plan, settings, ctx.seed)
        async with trials.open(plan, strategy) as execution:
            strategy.start_clock(perf_counter_ns())
            await self._run(execution, strategy, ctx)

    async def _run(self, execution, strategy, ctx):
        runner, settings = execution.runner, self.settings
        limit, scale = settings["max_active_sessions"], settings["time_scale"]
        active, coverage = {}, []
        reserved = admitted = completed = 0
        origin, first_root = perf_counter_ns(), None
        reason = "source_exhausted"

        def finished(fact, count):
            nonlocal completed
            coverage.append(fact)
            completed += count

        async def reap():
            nonlocal reserved
            done, _ = await asyncio.wait(active, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                reserved -= active.pop(task)
                runner.record_queue("reserved_sessions", reserved)
                await task

        async def submit(sessions):
            nonlocal reserved, admitted, first_root
            if not sessions:
                return
            if ctx.cancellation.is_cancelled():
                coverage.append(GraphCoverage(sessions[0].turns[0].causal.graph_id, sum(len(s.turns) for s in sessions),
                                              0, 0, sum(len(s.turns) for s in sessions), ctx.cancellation.reason))
                await asyncio.sleep(0)
                return
            node = sessions[0].turns[0].causal
            if len(sessions) > limit:
                raise ValueError("one graph exceeds max_active_sessions")
            if first_root is None:
                first_root = node.root_ns
            due = origin + round((node.root_ns-first_root)/scale)
            while reserved + len(sessions) > limit:
                await reap()
            if ctx.cancellation.is_cancelled():
                coverage.append(GraphCoverage(node.graph_id, sum(len(s.turns) for s in sessions),
                                              0, 0, sum(len(s.turns) for s in sessions), ctx.cancellation.reason))
                return
            reserved += len(sessions)
            admitted += len(sessions)
            runner.record_queue("reserved_sessions", reserved)
            active[asyncio.create_task(run_graph(runner, strategy, sessions, due, scale, ctx.cancellation, finished))] = len(sessions)

        buffered, graph_id = [], None
        try:
            async for session in execution.sessions:
                node = session.turns[0].causal
                if node is None or any(turn.causal is None or turn.causal.graph_id != node.graph_id for turn in session.turns):
                    raise ValueError("causal Session must belong to exactly one source graph")
                if graph_id is not None and graph_id != node.graph_id:
                    await submit(buffered)
                    buffered = []
                graph_id = node.graph_id
                buffered.append(session)
            await submit(buffered)
            while active:
                await reap()
        finally:
            if active:
                for task in active:
                    task.cancel()
                await asyncio.gather(*active, return_exceptions=True)
            runner.record_queue("reserved_sessions", 0)
            runner.record_scheduling(TrialSchedulingFact(
                offered_sessions=admitted, admitted_sessions=completed, completed_sessions=completed,
                offered_attempts=strategy.attempts.offered, admitted_attempts=strategy.attempts.admitted,
                completed_attempts=strategy.attempts.completed, offering_started_ns=origin,
                request_offering_finished_ns=strategy.attempts.last_offered_ns,
                termination_reason=ctx.cancellation.reason if ctx.cancellation.is_cancelled() else reason, demand_exhausted=not ctx.cancellation.is_cancelled(),
                graph_coverage=tuple(coverage)))
