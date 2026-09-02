from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager
from types import MappingProxyType

from perf_benchmark.core.lifecycle import (
    TRIAL_BEFORE_START,
    TRIAL_COMPLETED,
    TRIAL_STARTED,
)
from perf_benchmark.core.models import Run, Session, Trial
from perf_benchmark.pipeline.context import RunContext
from perf_benchmark.pipeline.contracts import (
    TrialExecution,
    SessionStream,
    TrialSpec,
)
from perf_benchmark.pipeline.execution import ExecutionEngine
from perf_benchmark.pipeline.streaming import _PreparedSessionStream

logger = logging.getLogger("perf_benchmark.pipeline.trials")


class TrialController:
    def __init__(
        self,
        run: Run,
        streaming_input,
        executor_factory,
        metrics_runtime,
        sink,
        ctx: RunContext,
    ) -> None:
        self.run = run
        self.streaming_input = streaming_input
        self.executor_factory = executor_factory
        self.metrics_runtime = metrics_runtime
        self.sink = sink
        self.ctx = ctx
        self.active = False

    def open(self, spec: TrialSpec) -> AbstractAsyncContextManager[TrialExecution]:
        return _TrialScope(self, spec)


class _TrialScope:
    def __init__(self, controller: TrialController, spec: TrialSpec) -> None:
        self.controller = controller
        self.spec = spec
        self.trial = None
        self.metrics = None
        self.engine = None
        self.sessions: tuple[Session, ...] = ()
        self.entered = False
        self.observed = False

    async def __aenter__(self) -> TrialExecution:
        owner = self.controller
        if owner.active:
            raise RuntimeError("only one Trial may execute at a time")
        if owner.ctx.cancellation.is_cancelled():
            raise RuntimeError("cannot open Trial after cancellation")
        if not self.spec.name:
            raise ValueError("TrialSpec.name must not be empty")
        concurrency = self.spec.parameters.get("concurrency")
        if (
            not isinstance(concurrency, int)
            or isinstance(concurrency, bool)
            or concurrency <= 0
        ):
            raise ValueError("TrialSpec.parameters.concurrency must be positive")
        owner.active = True
        ordinal = len(owner.run.trial_ids)
        trial = Trial(
            id=f"{owner.run.id}:trial-{ordinal + 1}",
            name=self.spec.name,
            ordinal=ordinal,
            parameters=dict(self.spec.parameters),
            metadata=dict(self.spec.metadata),
        )
        self.trial = trial
        try:
            payload = await owner.ctx.events.intercept(
                TRIAL_BEFORE_START,
                {
                    "name": trial.name,
                    "metadata": dict(trial.metadata),
                },
                stage="scheduler",
                trial_id=trial.id,
            )
            if (
                not isinstance(payload["name"], str)
                or not payload["name"]
                or not isinstance(payload["metadata"], dict)
            ):
                raise TypeError(
                    "trial.before_start requires non-empty name and metadata object"
                )
            trial.name = payload["name"]
            trial.metadata = dict(payload["metadata"])
            owner.run.register_trial(trial)
            owner.ctx.trial = trial
            self.sessions = owner.streaming_input.materialize_sessions(trial)
            trial_ctx = owner.ctx.for_trial(owner.run, trial)
            self.metrics = await owner.metrics_runtime.open_trial(trial)
            owner.ctx.measurements = self.metrics
            runtime = await owner.executor_factory.create(
                trial,
                trial_ctx,
            )
            self.engine = ExecutionEngine(
                owner.run,
                runtime,
                self.metrics,
                owner.sink,
                trial_ctx,
            )
            ready = await self.engine.open()
            if ready:
                self.engine.open_ready_window(concurrency)
            sessions: SessionStream = (
                await _PreparedSessionStream.open(
                    iter(self.sessions),
                    self.engine.prepare_session,
                    concurrency,
                )
                if ready
                else _empty_sessions()
            )
            if ready:
                trial.start()
                await owner.sink.write_trial(trial)
                await owner.ctx.events.emit(
                    TRIAL_STARTED,
                    stage="scheduler",
                    trial_id=trial.id,
                    data={
                        "name": trial.name,
                        "parameters": MappingProxyType(
                            dict(trial.parameters)
                        ),
                    },
                )
            self.entered = True
            return TrialExecution(trial, sessions, self.engine)
        except BaseException as exc:
            await self._finish("failed", exc)
            raise

    async def __aexit__(self, exc_type, exc, traceback) -> bool:
        outcome = (
            "failed"
            if exc is not None
            else "cancelled"
            if self.controller.ctx.cancellation.is_cancelled()
            else "completed"
        )
        await self._finish(outcome, exc)
        return False

    async def _finish(
        self,
        outcome: str,
        error: BaseException | None,
    ) -> None:
        owner = self.controller
        if self.observed:
            return
        cleanup_error = None
        try:
            if self.engine is not None and not self.engine.closed:
                try:
                    await self.engine.close(outcome, error)
                except BaseException as exc:
                    cleanup_error = exc
                    if self.trial is not None:
                        self.trial.finish(
                            failure_reason=f"{type(exc).__name__}: {exc}"
                        )
            elif self.trial is not None and self.trial.status == "running":
                if outcome == "cancelled":
                    self.trial.finish(
                        cancellation_reason=owner.ctx.cancellation.reason
                    )
                elif outcome == "failed":
                    self.trial.finish(
                        failure_reason=(
                            f"{type(error).__name__}: {error}"
                            if error is not None
                            else "trial setup failed"
                        )
                    )
                else:
                    self.trial.finish()

            if self.metrics is not None and self.trial is not None:
                try:
                    points = await self.metrics.finalize(self.trial)
                    async for batch in self.metrics.iter_turn_results(
                        self.trial.id
                    ):
                        await owner.sink.write_turn_batch(batch)
                    await owner.sink.write_metric_points(points)
                    await self.metrics.release_trial(self.trial.id)
                except BaseException as exc:
                    cleanup_error = cleanup_error or exc
                    self.trial.finish(
                        failure_reason=f"{type(exc).__name__}: {exc}"
                    )
                finally:
                    await self.metrics.close()

            if self.trial is not None:
                await owner.sink.write_trial(self.trial)
                owner.run.observe_trial(self.trial)
                await owner.ctx.events.emit(
                    TRIAL_COMPLETED,
                    stage="scheduler",
                    trial_id=self.trial.id,
                    data={
                        "status": self.trial.status,
                        "name": self.trial.name,
                        "parameters": dict(self.trial.parameters),
                        "sessions": self.trial.session_count,
                        "turns": self.trial.turn_count,
                    },
                )
                self.observed = True
        finally:
            self.sessions = ()
            owner.ctx.measurements = None
            owner.ctx.trial = None
            owner.active = False
        if cleanup_error is not None and error is None:
            raise cleanup_error
        if cleanup_error is not None:
            logger.error(
                "trial cleanup failed trial_id=%s",
                self.trial.id if self.trial else None,
            )


async def _empty_sessions() -> AsyncIterator[Session]:
    if False:
        yield None


__all__ = ["TrialController"]
