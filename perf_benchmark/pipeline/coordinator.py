from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Iterable, cast

from perf_benchmark.core.lifecycle import (
    EXECUTOR_BOUND,
    RUN_BEFORE_START,
    RUN_CANCELLED,
    RUN_COMPLETED,
    RUN_FAILED,
    RUN_PREPARING,
    RUN_STARTED,
)
from perf_benchmark.core.logging import configure_logging, shutdown_logging
from perf_benchmark.core.models import Run
from perf_benchmark.hooks import (
    HookRegistry,
    create_registry as create_hook_registry,
)
from perf_benchmark.hooks.contracts import HookContext
from perf_benchmark.hooks.discovery import (
    load_configured as load_configured_hooks,
)
from perf_benchmark.hooks.dispatcher import EventDispatcher
from perf_benchmark.pipeline.context import RunContext
from perf_benchmark.pipeline.payloads import PayloadStore
from perf_benchmark.pipeline.contracts import (
    ExecutorPlugin,
    ExporterPlugin,
    MetricsPlugin,
    SaverPlugin,
    SchedulerPlugin,
)
from perf_benchmark.pipeline.registry import StageRegistry
from perf_benchmark.pipeline.streaming import (
    StreamingInput,
    streaming_settings,
)
from perf_benchmark.pipeline.trials import TrialController
from perf_benchmark.plugins import (
    create_registry as create_stage_registry,
)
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

    async def complete(
        self,
        stage: str,
        *,
        status: str = "succeeded",
    ) -> None:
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
        data = {
            "plugin": self.ctx.stage(stage).plugin,
            "status": status,
        }
        if error is not None:
            data["error"] = error
        await self.ctx.events.emit(
            f"{stage}.{outcome}",
            stage=stage,
            data=data,
        )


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
        try:
            root = base_dir or Path.cwd()
            load_configured_hooks(
                self.hook_registry,
                config.get("hooks", {}),
                root,
            )
            run = Run(name=str(config.get("name", "run")))
            dispatcher = EventDispatcher(
                run,
                self.hook_registry,
                config.get("hooks", {}),
                HookContext(run.id, run.name, root),
            )
            before = await dispatcher.intercept(
                RUN_BEFORE_START,
                {
                    "name": run.name,
                    "metadata": dict(run.metadata),
                },
                stage="coordinator",
            )
        except BaseException:
            shutdown_logging()
            raise
        if (
            not isinstance(before["name"], str)
            or not before["name"]
            or not isinstance(before["metadata"], dict)
        ):
            raise TypeError(
                "run.before_start requires non-empty name and metadata object"
            )
        run.name = before["name"]
        run.metadata = dict(before["metadata"])
        ctx = RunContext(
            run.id,
            run.name,
            config,
            root,
            dispatcher,
            cancellation or CancellationToken(),
            PayloadStore(streaming_settings(config)[2]),
        )
        stages = _StageLifecycle(ctx)
        streaming_input = None
        sink = None
        metrics_runtime = None
        metrics_finalized = False
        try:
            run.prepare()
            await dispatcher.emit(
                RUN_PREPARING,
                stage="coordinator",
                data={"name": run.name},
            )
            streaming_input = await StreamingInput.open(
                run,
                ctx,
                stages,
                self._create("loader", ctx),
                self._create("normalization", ctx),
                self._create("selector", ctx),
            )
            if ctx.cancellation.is_cancelled():
                run.finish(ctx.cancellation.reason)
            else:
                run.start()
                await dispatcher.emit(
                    RUN_STARTED,
                    stage="coordinator",
                    data={"name": run.name},
                )

            await stages.start("executor")
            executor_plugin = cast(
                ExecutorPlugin,
                self._create("executor", ctx),
            )
            executor_factory = await executor_plugin.bind(
                run, ctx.stage("executor")
            )
            await dispatcher.emit(
                EXECUTOR_BOUND,
                stage="executor",
                data={
                    "factory": type(executor_factory).__name__,
                },
            )

            await stages.start("metrics")
            metrics_plugin = cast(
                MetricsPlugin,
                self._create("metrics", ctx),
            )
            metrics_runtime = await metrics_plugin.bind(
                run,
                ctx.stage("metrics"),
            )

            await stages.start("saver")
            saver_plugin = cast(
                SaverPlugin,
                self._create("saver", ctx),
            )
            sink = await saver_plugin.open(
                run,
                ctx.stage("saver"),
            )

            await stages.start("scheduler")
            trials = TrialController(
                run,
                streaming_input,
                executor_factory,
                metrics_runtime,
                sink,
                ctx,
            )
            if not ctx.cancellation.is_cancelled():
                scheduler_plugin = cast(
                    SchedulerPlugin,
                    self._create("scheduler", ctx),
                )
                await scheduler_plugin.schedule(
                    trials,
                    ctx.stage("scheduler"),
                )

            if ctx.cancellation.is_cancelled():
                await stages.cancel("scheduler")
                await stages.cancel("executor")
                run.finish(ctx.cancellation.reason)
            else:
                run.finish()
                await stages.complete(
                    "scheduler",
                    status=run.status,
                )
                await stages.complete(
                    "executor",
                    status=run.status,
                )

            metric_points = await metrics_runtime.finalize(run)
            await sink.write_metric_points(metric_points)
            metrics_finalized = True
            await metrics_runtime.close()
            await stages.complete("metrics", status=run.status)
            results = await sink.finalize(run)
            await stages.complete("saver", status=run.status)

            await stages.start("exporter")
            exporter_plugin = cast(
                ExporterPlugin,
                self._create("exporter", ctx),
            )
            await exporter_plugin.export(
                run.id,
                results,
                ctx.stage("exporter"),
            )
            await stages.complete("exporter", status=run.status)

            terminal = (
                RUN_CANCELLED
                if run.status == "cancelled"
                else RUN_FAILED
                if run.status == "failed"
                else RUN_COMPLETED
            )
            await dispatcher.emit(
                terminal,
                stage="coordinator",
                data={"status": run.status},
            )
            return run
        except BaseException as exc:
            run.fail(f"{type(exc).__name__}: {exc}")
            logger.exception("run failed run_id=%s", run.id)
            if metrics_runtime is not None and not metrics_finalized:
                try:
                    points = await metrics_runtime.finalize(run)
                    if sink is not None:
                        await sink.write_metric_points(points)
                    metrics_finalized = True
                except BaseException:
                    logger.exception("partial metrics finalization failed")
            if sink is not None and stages.states.get("saver") == "started":
                try:
                    await sink.finalize(run)
                    await stages.complete("saver", status="partial")
                except BaseException:
                    logger.exception(
                        "partial result finalization failed"
                    )
            await stages.fail_open(exc)
            try:
                await dispatcher.emit(
                    RUN_FAILED,
                    stage="coordinator",
                    data={
                        "status": run.status,
                        "error": run.error,
                    },
                )
            except Exception:
                logger.exception("run.failed hook failed")
            raise
        finally:
            if streaming_input is not None:
                try:
                    await streaming_input.close()
                except BaseException:
                    logger.exception("streaming input close failed")
            try:
                await ctx.payloads.close()
            except BaseException:
                logger.exception("payload store close failed")
            if sink is not None:
                try:
                    await sink.close()
                except BaseException:
                    logger.exception("sink close failed")
            if metrics_runtime is not None:
                try:
                    await metrics_runtime.close()
                except BaseException:
                    logger.exception("metrics runtime close failed")
            try:
                await dispatcher.close()
            finally:
                shutdown_logging()

    def _create(self, stage: str, ctx: RunContext):
        stage_ctx = ctx.stage(stage)
        return self.registry.create(
            stage,
            stage_ctx.plugin,
            stage_ctx.settings,
        )

    @staticmethod
    def _validate(config: dict[str, Any]) -> None:
        if "plugins" in config:
            raise ValueError(
                "plugins configuration is not supported; "
                "register Stage Plugins in perf_benchmark.plugins"
            )
        pipeline = config.get("pipeline")
        if not isinstance(pipeline, dict):
            raise ValueError("pipeline must be an object")
        for stage in StageRegistry.STAGES:
            binding = pipeline.get(stage)
            if not isinstance(binding, dict) or not binding.get("plugin"):
                raise ValueError(
                    f"pipeline.{stage}.plugin is required"
                )
            if not isinstance(binding.get("settings", {}), dict):
                raise ValueError(
                    f"pipeline.{stage}.settings must be an object"
                )
        streaming_settings(config)
        removed = {
            "dataset_cache",
            "dataset_cache_directory",
            "dataset_cache_max_bytes",
        }.intersection(config.get("streaming", {}))
        if removed:
            raise ValueError(
                "unsupported streaming settings: " + ", ".join(sorted(removed))
            )


__all__ = ["Coordinator"]
