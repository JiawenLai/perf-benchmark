from __future__ import annotations

import logging
import hashlib
import json
from contextlib import AsyncExitStack, asynccontextmanager
from copy import deepcopy
from types import MappingProxyType

from perf_benchmark.core.lifecycle import TRIAL_BEFORE_START, TRIAL_COMPLETED, TRIAL_STARTED
from perf_benchmark.core.models import Trial, require_metadata
from perf_benchmark.pipeline.context import RunContext
from perf_benchmark.pipeline.contracts.stages import TrialExecution, TrialSpec
from perf_benchmark.pipeline.execution import ExecutionEngine
from perf_benchmark.pipeline.hooks import require_request_parameters
from perf_benchmark.pipeline.resources import own

logger = logging.getLogger(__name__)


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
    async def open(self, spec: TrialSpec, policy=None):
        if self.active:
            raise RuntimeError("only one Trial may execute at a time")
        if self.ctx.cancellation.is_cancelled():
            raise RuntimeError("cannot open Trial after cancellation")
        if not spec.name:
            raise ValueError("TrialSpec.name must not be empty")
        ready_capacity = spec.parameters.get("ready_capacity")
        if not isinstance(ready_capacity, int) or isinstance(ready_capacity, bool) or ready_capacity <= 0:
            raise ValueError("TrialSpec.parameters.ready_capacity must be positive")
        self.active = True
        ordinal = len(self.run.trial_ids)
        trial = Trial(
            id=f"{self.run.id}:trial-{ordinal + 1}",
            name=spec.name,
            ordinal=ordinal,
            parameters=dict(spec.parameters),
            metadata=dict(spec.metadata),
        )
        if trial.parameters.get("stop") is None:
            trial.parameters["stop"] = {
                "session_count": self.streaming_input.session_count,
            }
            trial.parameters["stop_source"] = "selector"
        metrics = close_engine = close_metrics = close_stream = None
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
                                trial.parameters.get("request_parameters", {})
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
                    request_parameters = require_request_parameters(payload["request_parameters"])
                    if request_parameters or "request_parameters" in trial.parameters:
                        trial.parameters["request_parameters"] = request_parameters
                    scheduler = self.ctx.config["pipeline"]["scheduler"]
                    trial.metadata["scheduler_plugin"] = scheduler["plugin"]
                    trial.metadata["scheduler_fingerprint"] = hashlib.sha256(
                        json.dumps(scheduler, sort_keys=True, separators=(",", ":")).encode()
                    ).hexdigest()
                    self.run.register_trial(trial)
                    stop = trial.parameters["stop"]
                    sessions = self.streaming_input.session_stream(
                        trial,
                        session_count=stop.get("session_count"),
                        on_exhausted=trial.parameters.get("on_exhausted", "error"),
                    )
                    close_stream = own(resources, sessions.aclose)
                    metrics = await self.metrics_runtime.open_trial(trial)
                    close_metrics = own(resources, metrics.close)
                    trial_ctx = self.ctx.for_trial(self.run, trial, metrics)
                    runtime = await self.executor_plugin.create_runtime(
                        trial, self.ctx.stage("executor")
                    )
                    engine = ExecutionEngine(
                        self.run,
                        runtime,
                        metrics,
                        self.sink,
                        trial_ctx,
                        policy,
                        self.ctx.stage("scheduler"),
                    )
                    close_engine = own(resources, engine.close)
                    ready = await engine.open()
                    if ready:
                        engine.open_ready_window(ready_capacity)
                    if ready:
                        trial.start()
                        await self.sink.write_trial(trial)
                        await self.ctx.events.emit(
                            TRIAL_STARTED,
                            stage="scheduler",
                            trial_id=trial.id,
                            data={
                                "name": trial.name,
                                "parameters": MappingProxyType(dict(trial.parameters)),
                            },
                        )
                    yield TrialExecution(trial, sessions, engine)
                except BaseException as exc:
                    error = exc
                    raise
                finally:
                    if trial.run_id is not None:
                        await self._finish(
                            trial, metrics, (close_stream, close_engine), close_metrics, error
                        )
        finally:
            self.active = False

    async def _finish(self, trial, metrics, execution_resources, close_metrics, error):
        failure = error
        # Stop preparation before closing the runtime it uses.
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
        if metrics is not None:
            try:
                points = await metrics.finalize(trial)
                await self.sink.write_metric_points(points)
            except BaseException as exc:
                failure = failure or exc
            finally:
                try:
                    await close_metrics()
                except BaseException as exc:
                    failure = failure or exc
        if failure is not None:
            trial.finish(failure_reason=f"{type(failure).__name__}: {failure}")
        try:
            await self.sink.write_trial(trial)
            await self.sink.flush()
            self.run.observe_trial(trial)
            await self.ctx.events.emit(
                TRIAL_COMPLETED,
                stage="scheduler",
                trial_id=trial.id,
                data={
                    "status": trial.status,
                    "name": trial.name,
                    "parameters": dict(trial.parameters),
                    "sessions": trial.session_count,
                    "turns": trial.turn_count,
                },
            )
        except BaseException as exc:
            failure = failure or exc
        if failure is not None and error is None:
            raise failure
        if failure is not None:
            logger.error("trial failed trial_id=%s error=%s", trial.id, type(failure).__name__)


__all__ = ["TrialController"]
