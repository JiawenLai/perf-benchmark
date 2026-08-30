from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Iterable

from perf_benchmark.core.lifecycle import (
    RUN_CANCELLED,
    RUN_COMPLETED,
    RUN_FAILED,
    RUN_STARTED,
)
from perf_benchmark.core.logging import configure_logging
from perf_benchmark.core.models import Run, Trial
from perf_benchmark.hooks import HookRegistry, create_registry as create_hook_registry
from perf_benchmark.hooks.contracts import HookContext
from perf_benchmark.hooks.discovery import load_configured as load_configured_hooks
from perf_benchmark.hooks.dispatcher import EventDispatcher
from perf_benchmark.pipeline.context import RunContext
from perf_benchmark.pipeline.execution import ExecutionEngine
from perf_benchmark.pipeline.registry import StageRegistry
from perf_benchmark.pipeline.streaming import StreamingInput, streaming_settings
from perf_benchmark.plugins import create_registry as create_stage_registry
from perf_benchmark.plugins.discovery import load_configured as load_configured_plugins
from perf_benchmark.runtime.cancellation import CancellationToken

logger = logging.getLogger("perf_benchmark.coordinator")
_DATA_STAGES = ("loader", "normalization", "selector")


class _StageLifecycle:
    def __init__(self, ctx: RunContext) -> None:
        self.ctx = ctx
        self.states: dict[str, str] = {}

    async def start(self, stage: str) -> None:
        self.states[stage] = "started"
        await self.ctx.events.emit(
            f"{stage}.started",
            stage=stage,
            data={"plugin": self.ctx.stage(stage).plugin},
        )

    async def complete(self, stage: str, *, status: str = "succeeded") -> None:
        await self._terminal(stage, "completed", status=status)

    async def cancel(self, stage: str) -> None:
        await self._terminal(
            stage,
            "cancelled",
            status="cancelled",
            error=self.ctx.cancellation.reason,
        )

    async def fail(self, stage: str, error: BaseException) -> None:
        await self._terminal(
            stage,
            "failed",
            status="failed",
            error=f"{type(error).__name__}: {error}",
        )

    async def complete_open(self) -> None:
        for stage in _DATA_STAGES:
            await self.complete(stage)

    async def cancel_open(self) -> None:
        for stage in _DATA_STAGES:
            await self.cancel(stage)

    async def fail_open(
        self,
        error: BaseException,
        *,
        stages: Iterable[str] | None = None,
    ) -> None:
        for stage in stages or StageRegistry.STAGES:
            await self.fail(stage, error)

    async def _terminal(
        self,
        stage: str,
        outcome: str,
        *,
        status: str,
        error: str | None = None,
    ) -> None:
        if self.states.get(stage) != "started":
            return
        self.states[stage] = outcome
        data = {"plugin": self.ctx.stage(stage).plugin, "status": status}
        if error is not None:
            data["error"] = error
        await self.ctx.events.emit(f"{stage}.{outcome}", stage=stage, data=data)


class Coordinator:
    def __init__(
        self,
        registry: StageRegistry | None = None,
        hook_registry: HookRegistry | None = None,
    ) -> None:
        self.registry = registry or create_stage_registry()
        self.hook_registry = hook_registry or create_hook_registry()

    async def execute(
        self,
        config: dict[str, Any],
        *,
        base_dir: Path | None = None,
        cancellation: CancellationToken | None = None,
    ) -> Run:
        self._validate(config)
        configure_logging(config.get("logging"))
        root = base_dir or Path.cwd()
        load_configured_plugins(self.registry, config.get("plugins", {}), root)
        load_configured_hooks(self.hook_registry, config.get("hooks", {}), root)
        run = Run(name=str(config.get("name", "run")))
        trial_name = str(config.get("trial_id", "trial-1"))
        trial = Trial(id=f"{run.id}:{trial_name}")
        run.register_trial(trial)
        dispatcher = EventDispatcher(
            run,
            self.hook_registry,
            config.get("hooks", {}),
            HookContext(run.id, run.name, root),
        )
        ctx = RunContext(
            run.id,
            run.name,
            config,
            root,
            dispatcher,
            cancellation or CancellationToken(),
            trial,
        )
        stages = _StageLifecycle(ctx)
        streaming_input = None
        metrics = sink = engine = None
        run.start()
        try:
            await dispatcher.emit(
                RUN_STARTED, stage="coordinator", data={"name": run.name}
            )
            streaming_input = await StreamingInput.open(
                run,
                ctx,
                stages,
                self._create("loader", ctx),
                self._create("normalization", ctx),
                self._create("selector", ctx),
            )

            await stages.start("executor")
            executor = self._create("executor", ctx)
            runtime = await executor.bind(run, ctx.stage("executor"))

            await stages.start("metrics")
            metrics = await self._create("metrics", ctx).bind(
                run, ctx.stage("metrics")
            )
            ctx.measurements = metrics

            await stages.start("saver")
            sink = await self._create("saver", ctx).open(
                run, ctx.stage("saver")
            )

            engine = ExecutionEngine(run, runtime, metrics, sink, ctx)
            await stages.start("scheduler")
            ready = await engine.open()
            if ready:
                await self._create("scheduler", ctx).schedule(
                    streaming_input.sessions(), engine, ctx.stage("scheduler")
                )

            cancelled = ctx.cancellation.is_cancelled()
            outcome = "cancelled" if cancelled else "completed"
            await streaming_input.close(outcome)
            await engine.close(outcome)
            if cancelled:
                await stages.cancel("scheduler")
                await stages.cancel("executor")
            else:
                await stages.complete("scheduler", status=trial.status)
                await stages.complete("executor", status=trial.status)

            run.finish(trial)
            await metrics.finalize(run)
            await stages.complete("metrics", status=run.status)
            results = await sink.finalize(run)
            await stages.complete("saver", status=run.status)

            await stages.start("exporter")
            await self._create("exporter", ctx).export(
                run.id, results, ctx.stage("exporter")
            )
            await stages.complete("exporter", status=run.status)

            terminal = (
                RUN_CANCELLED if run.status == "cancelled"
                else RUN_FAILED if run.status == "failed"
                else RUN_COMPLETED
            )
            await dispatcher.emit(
                terminal, stage="coordinator", data={"status": run.status}
            )
            return run
        except BaseException as exc:
            run.fail(f"{type(exc).__name__}: {exc}")
            logger.exception("run failed run_id=%s", run.id)
            if streaming_input is not None and not streaming_input.closed:
                try:
                    await streaming_input.close("failed", exc)
                except BaseException:
                    logger.exception("stream cleanup failed")
            if engine is not None and not engine.closed:
                try:
                    await engine.close("failed", exc)
                except BaseException:
                    logger.exception("execution cleanup failed")
            if metrics is not None and stages.states.get("metrics") == "started":
                try:
                    await metrics.finalize(run)
                    await stages.complete("metrics", status="partial")
                except BaseException:
                    logger.exception("partial metrics finalization failed")
            if sink is not None and stages.states.get("saver") == "started":
                try:
                    await sink.finalize(run)
                    await stages.complete("saver", status="partial")
                except BaseException:
                    logger.exception("partial result finalization failed")
            await stages.fail_open(exc)
            try:
                await dispatcher.emit(
                    RUN_FAILED,
                    stage="coordinator",
                    data={"status": run.status, "error": run.error},
                )
            except Exception:
                logger.exception("run.failed hook failed")
            raise
        finally:
            if engine is not None and not engine.closed:
                try:
                    await engine.close(
                        "failed", RuntimeError("coordinator closed")
                    )
                except BaseException:
                    logger.exception("runtime close failed")
            if streaming_input is not None and not streaming_input.closed:
                try:
                    await streaming_input.close(
                        "cancelled"
                        if ctx.cancellation.is_cancelled()
                        else "failed"
                    )
                except BaseException:
                    logger.exception("stream close failed")
            if metrics is not None:
                try:
                    await metrics.close()
                except BaseException:
                    logger.exception("metrics close failed")
            if sink is not None:
                try:
                    await sink.close()
                except BaseException:
                    logger.exception("sink close failed")
            await dispatcher.close()

    def _create(self, stage: str, ctx: RunContext):
        stage_ctx = ctx.stage(stage)
        return self.registry.create(
            stage, stage_ctx.plugin, stage_ctx.settings
        )

    @staticmethod
    def _validate(config: dict[str, Any]) -> None:
        pipeline = config.get("pipeline")
        if not isinstance(pipeline, dict):
            raise ValueError("pipeline must be an object")
        for stage in StageRegistry.STAGES:
            binding = pipeline.get(stage)
            if not isinstance(binding, dict) or not binding.get("plugin"):
                raise ValueError(f"pipeline.{stage}.plugin is required")
            if not isinstance(binding.get("settings", {}), dict):
                raise ValueError(
                    f"pipeline.{stage}.settings must be an object"
                )
        streaming_settings(config)


__all__ = ["Coordinator"]
