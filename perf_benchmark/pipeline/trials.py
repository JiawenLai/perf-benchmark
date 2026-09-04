from __future__ import annotations

from contextlib import AsyncExitStack, asynccontextmanager
from copy import deepcopy
from dataclasses import asdict, replace
import hashlib
import json
import logging
from types import MappingProxyType

from perf_benchmark.core.lifecycle import (
    METRICS_CALCULATED,
    TRIAL_BEFORE_START,
    TRIAL_COMPLETED,
    TRIAL_STARTED,
)
from perf_benchmark.core.models import Trial, require_metadata
from perf_benchmark.pipeline.context import RunContext
from perf_benchmark.pipeline.contracts.facts import TrialFact, TrialSchedulingFact
from perf_benchmark.pipeline.contracts.scheduler import (
    EffectiveTrial,
    StopPlan,
    TrialExecution,
    TrialPlan,
    TurnStrategy,
)
from perf_benchmark.pipeline.execution import ExecutionEngine
from perf_benchmark.pipeline.hooks import require_request_parameters
from perf_benchmark.pipeline.resources import own

logger = logging.getLogger(__name__)


def _mutable(value):
    if isinstance(value, dict):
        return {str(key): _mutable(item) for key, item in value.items()}
    if hasattr(value, "items"):
        return {str(key): _mutable(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_mutable(item) for item in value]
    return value


def _plan_parameters(plan: TrialPlan, *, stop_source: str) -> dict:
    stop = (
        {"session_count": plan.stop.session_count}
        if plan.stop.session_count is not None
        else {"duration_s": plan.stop.duration_s}
    )
    return {
        "stop": stop,
        "stop_source": stop_source,
        "on_exhausted": plan.stop.on_exhausted,
        "load_profile": asdict(plan.load_profile),
        "resource_limits": asdict(plan.resources),
        "comparison": asdict(plan.comparison) if plan.comparison is not None else None,
        "repetition": asdict(plan.repetition),
        "request_parameters": _mutable(plan.request_parameters),
    }


class TrialController:
    def __init__(
        self, run, streaming_input, executor_plugin, metrics_runtime, sink, ctx: RunContext
    ):
        self.run = run
        self.streaming_input = streaming_input
        self.executor_plugin = executor_plugin
        self.metrics_runtime = metrics_runtime
        self.sink = sink
        self.ctx = ctx
        self.active = False

    @asynccontextmanager
    async def open(self, plan: TrialPlan, strategy: TurnStrategy):
        if self.active:
            raise RuntimeError("only one Trial may execute at a time")
        if self.ctx.cancellation.is_cancelled():
            raise RuntimeError("cannot open Trial after cancellation")
        self.active = True
        stop_source = "scheduler"
        if plan.stop.session_count is None and plan.stop.duration_s is None:
            plan = replace(
                plan,
                stop=StopPlan(
                    session_count=self.streaming_input.session_count,
                    on_exhausted="error",
                ),
            )
            stop_source = "selector"
        ordinal = len(self.run.trial_ids)
        trial = Trial(
            id=f"{self.run.id}:trial-{ordinal + 1}",
            name=plan.name,
            ordinal=ordinal,
            parameters=_plan_parameters(plan, stop_source=stop_source),
            metadata=_mutable(plan.metadata),
        )
        metrics = close_engine = close_metrics = close_stream = engine = None
        error = None
        try:
            async with AsyncExitStack() as resources:
                try:
                    payload = await self.ctx.events.emit(
                        TRIAL_BEFORE_START,
                        {
                            "name": trial.name,
                            "metadata": dict(trial.metadata),
                            "request_parameters": deepcopy(
                                trial.parameters["request_parameters"]
                            ),
                        },
                        stage="scheduler",
                        trial_id=trial.id,
                    )
                    if (
                        not isinstance(payload, dict)
                        or not isinstance(payload["name"], str)
                        or not payload["name"]
                    ):
                        raise TypeError("trial.before_start requires a non-empty name")
                    trial.name = payload["name"]
                    trial.metadata = require_metadata(
                        payload["metadata"], event=TRIAL_BEFORE_START
                    )
                    request_parameters = require_request_parameters(
                        payload["request_parameters"]
                    )
                    trial.parameters["request_parameters"] = request_parameters
                    scheduler = self.ctx.binding("scheduler")
                    trial.metadata["scheduler_plugin"] = scheduler.name
                    trial.metadata["scheduler_fingerprint"] = hashlib.sha256(
                        json.dumps(
                            {
                                "plugin": scheduler.name,
                                "settings": _mutable(scheduler.settings),
                            },
                            sort_keys=True,
                            separators=(",", ":"),
                        ).encode()
                    ).hexdigest()
                    effective = EffectiveTrial(
                        trial.id,
                        trial.name,
                        plan,
                        request_parameters,
                        trial.metadata,
                    )
                    self.run.register_trial(trial)
                    sessions = self.streaming_input.session_stream(
                        trial,
                        session_count=plan.stop.session_count,
                        on_exhausted=plan.stop.on_exhausted,
                    )
                    close_stream = own(resources, sessions.aclose)
                    metrics = await self.metrics_runtime.open_trial(trial)
                    close_metrics = own(resources, metrics.close)
                    trial_ctx = self.ctx.for_trial(self.run, trial, metrics)
                    runtime = await self.executor_plugin.create_runtime(
                        effective.executor_trial(),
                        self.ctx.executor_context(),
                    )
                    engine = ExecutionEngine(
                        self.run,
                        runtime,
                        metrics,
                        self.sink,
                        trial_ctx,
                        strategy,
                    )
                    close_engine = own(resources, engine.close)
                    ready = await engine.open()
                    if ready:
                        engine.open_ready_window(plan.resources.ready_capacity)
                        trial.start()
                        await self.sink.write_trial(trial)
                        await self.ctx.events.emit(
                            TRIAL_STARTED,
                            stage="scheduler",
                            trial_id=trial.id,
                            data={
                                "name": trial.name,
                                "parameters": MappingProxyType(
                                    deepcopy(trial.parameters)
                                ),
                            },
                        )
                    yield TrialExecution(sessions, engine)
                except BaseException as exc:
                    error = exc
                    raise
                finally:
                    if trial.run_id is not None:
                        await self._finish(
                            trial,
                            plan,
                            engine,
                            metrics,
                            (close_stream, close_engine),
                            close_metrics,
                            error,
                        )
        finally:
            self.active = False

    async def _finish(
        self,
        trial,
        plan,
        engine,
        metrics,
        execution_resources,
        close_metrics,
        error,
    ):
        failure = error
        for close in execution_resources:
            if close is not None:
                try:
                    await close()
                except BaseException as exc:
                    failure = failure or exc
        trial.finish(
            failure_reason=f"{type(failure).__name__}: {failure}" if failure else None,
            cancellation_reason=(
                self.ctx.cancellation.reason
                if failure is None and self.ctx.cancellation.is_cancelled()
                else None
            ),
        )
        scheduling = (
            engine.scheduling_fact
            if engine is not None and engine.scheduling_fact is not None
            else TrialSchedulingFact(
                termination_reason=(
                    self.ctx.cancellation.reason
                    if self.ctx.cancellation.is_cancelled()
                    else "trial_setup_failed"
                    if failure is not None
                    else "scheduler_returned_without_facts"
                )
            )
        )
        fact = self._fact(trial, plan, scheduling)
        if metrics is not None:
            try:
                points = await metrics.finalize(trial, fact)
                await self.sink.write_metric_points(points)
                await self.ctx.events.emit(
                    METRICS_CALCULATED,
                    stage="metrics",
                    trial_id=trial.id,
                    data={
                        "metrics": len({point.metric for point in points}),
                        "windows": len(trial.measurements.metric_windows),
                        "points": len(points),
                    },
                )
            except BaseException as exc:
                failure = failure or exc
            finally:
                try:
                    await close_metrics()
                except BaseException as exc:
                    failure = failure or exc
        if failure is not None:
            trial.finish(failure_reason=f"{type(failure).__name__}: {failure}")
            fact = self._fact(trial, plan, scheduling)
        try:
            await self.sink.write_trial(trial, fact)
            await self.sink.flush()
            self.run.observe_trial(trial)
            await self.ctx.events.emit(
                TRIAL_COMPLETED,
                stage="scheduler",
                trial_id=trial.id,
                data={
                    "status": trial.status,
                    "name": trial.name,
                    "parameters": deepcopy(trial.parameters),
                    "sessions": trial.session_count,
                    "turns": trial.turn_count,
                },
            )
        except BaseException as exc:
            failure = failure or exc
        if failure is not None and error is None:
            raise failure
        if failure is not None:
            logger.error(
                "trial failed trial_id=%s error=%s",
                trial.id,
                type(failure).__name__,
            )

    @staticmethod
    def _fact(trial, plan, scheduling) -> TrialFact:
        return TrialFact(
            trial.id,
            trial.status,
            plan.load_profile,
            plan.resources,
            plan.comparison,
            plan.repetition,
            scheduling,
        )


__all__ = ["TrialController"]
