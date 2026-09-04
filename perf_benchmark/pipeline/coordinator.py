from __future__ import annotations

import logging
import sys
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any, Iterable, cast

from perf_benchmark.core.lifecycle import (
    EXECUTOR_BOUND,
    EXPORTER_OUTPUT_COMPLETED,
    RUN_BEFORE_START,
    RUN_CANCELLED,
    RUN_COMPLETED,
    RUN_FAILED,
    RUN_PREPARING,
    RUN_STARTED,
    SAVER_ARTIFACT_CREATED,
    SAVER_TRANSACTION_COMMITTED,
    SAVER_TRANSACTION_ROLLED_BACK,
    SAVER_TRANSACTION_STARTED,
)
from perf_benchmark.core.logging import configure_logging, shutdown_logging
from perf_benchmark.core.models import Run, require_metadata
from perf_benchmark.pipeline.hooks import (
    HookContext,
    HookRegistry,
    create_registry as create_hook_registry,
    load_configured as load_configured_hooks,
)
from perf_benchmark.runtime.events import EventDispatcher
from perf_benchmark.pipeline.context import RunContext
from perf_benchmark.pipeline.payloads import BlobStore
from perf_benchmark.pipeline.contracts.executor import ExecutorPlugin
from perf_benchmark.pipeline.contracts.exporter import ExporterPlugin, ExportResult
from perf_benchmark.pipeline.contracts.metrics import MetricsPlugin
from perf_benchmark.pipeline.contracts.saver import SaverPlugin
from perf_benchmark.pipeline.contracts.scheduler import SchedulerPlugin
from perf_benchmark.pipeline.registry import StageRegistry
from perf_benchmark.pipeline.resources import own
from perf_benchmark.pipeline.metrics import MetricsRuntime
from perf_benchmark.pipeline.saver import SaverRuntime
from perf_benchmark.pipeline.streaming import PreparedCorpus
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
            data={"plugin": self.ctx.binding(stage).name},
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
            "plugin": self.ctx.binding(stage).name,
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
        bindings = self.registry.bind_pipeline(config["pipeline"])
        configure_logging(config.get("logging"))
        resources = AsyncExitStack()
        resources.callback(shutdown_logging)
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
            own(resources, dispatcher.close)
            before = await dispatcher.emit(
                RUN_BEFORE_START,
                {
                    "name": run.name,
                    "metadata": dict(run.metadata),
                },
                stage="coordinator",
            )
            if (
                not isinstance(before, dict)
                or not isinstance(before["name"], str)
                or not before["name"]
            ):
                raise TypeError("run.before_start requires a non-empty name")
            run.name = before["name"]
            run.metadata = require_metadata(before["metadata"], event=RUN_BEFORE_START)
            ctx = RunContext(
                bindings,
                root,
                dispatcher,
                cancellation or CancellationToken(),
                BlobStore(),
            )
        except BaseException:
            await resources.__aexit__(*sys.exc_info())
            raise
        stages = _StageLifecycle(ctx)
        streaming_input = PreparedCorpus(ctx.payloads)
        own(resources, streaming_input.close)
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
            await streaming_input.prepare(
                run,
                ctx,
                stages,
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
                ctx.binding("executor").plugin,
            )
            await dispatcher.emit(
                EXECUTOR_BOUND,
                stage="executor",
                data={
                    "plugin": type(executor_plugin).__name__,
                },
            )

            await stages.start("saver")
            saver_plugin = cast(
                SaverPlugin,
                ctx.binding("saver").plugin,
            )
            await dispatcher.emit(
                SAVER_TRANSACTION_STARTED,
                stage="saver",
                data={"plugin": ctx.binding("saver").name},
            )
            sink = await SaverRuntime.create(saver_plugin, run, ctx.saver_context())
            await dispatcher.emit(
                SAVER_ARTIFACT_CREATED,
                stage="saver",
                data={
                    "kind": sink.artifact.kind,
                    "location": sink.artifact.location,
                },
            )

            close_sink = own(resources, sink.close)

            await stages.start("metrics")
            metrics_plugin = cast(MetricsPlugin, ctx.binding("metrics").plugin)
            metrics_runtime = await MetricsRuntime.create(
                metrics_plugin,
                ctx.metrics_context(),
                publish_results=sink.write_results,
            )
            close_metrics = own(resources, metrics_runtime.close)

            await stages.start("scheduler")
            trials = TrialController(
                run,
                streaming_input,
                executor_plugin,
                metrics_runtime,
                sink,
                ctx,
            )
            if not ctx.cancellation.is_cancelled():
                scheduler_plugin = cast(
                    SchedulerPlugin,
                    ctx.binding("scheduler").plugin,
                )
                await scheduler_plugin.schedule(
                    trials,
                    ctx.scheduler_context(),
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
            await close_metrics()
            await stages.complete("metrics", status=run.status)
            results = await sink.finalize(run)
            await dispatcher.emit(
                SAVER_TRANSACTION_COMMITTED,
                stage="saver",
                data={"location": sink.artifact.location},
            )
            await stages.complete("saver", status=run.status)

            await stages.start("exporter")
            exporter_plugin = cast(
                ExporterPlugin,
                ctx.binding("exporter").plugin,
            )
            exported = await exporter_plugin.export(
                run.id,
                results,
                ctx.exporter_context(),
            )
            if not isinstance(exported, ExportResult):
                raise TypeError("exporter must return ExportResult")
            for output in exported.outputs:
                run.artifacts[output.kind] = output.location
                await dispatcher.emit(
                    EXPORTER_OUTPUT_COMPLETED,
                    stage="exporter",
                    data={
                        "kind": output.kind,
                        "location": output.location,
                        "format": output.format,
                    },
                )
            await stages.complete("exporter", status=run.status)
            await close_sink()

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
            if sink is not None:
                try:
                    await sink.finalize(run)
                    await dispatcher.emit(
                        SAVER_TRANSACTION_COMMITTED,
                        stage="saver",
                        data={"location": sink.artifact.location},
                    )
                    await stages.complete("saver", status="partial")
                except BaseException:
                    try:
                        await dispatcher.emit(
                            SAVER_TRANSACTION_ROLLED_BACK,
                            stage="saver",
                            data={"location": sink.artifact.location},
                        )
                    except Exception:
                        logger.exception("saver rollback hook failed")
                    logger.exception("partial result finalization failed")
            elif stages.states.get("saver") == "started":
                try:
                    await dispatcher.emit(
                        SAVER_TRANSACTION_ROLLED_BACK,
                        stage="saver",
                        data={"plugin": ctx.binding("saver").name},
                    )
                except Exception:
                    logger.exception("saver rollback hook failed")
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
            await resources.__aexit__(*sys.exc_info())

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
        if "streaming" in config:
            raise ValueError("streaming configuration is not supported")


__all__ = ["Coordinator"]
