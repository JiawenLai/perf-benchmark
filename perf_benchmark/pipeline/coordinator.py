from __future__ import annotations

from contextlib import AsyncExitStack
import logging
from pathlib import Path
from typing import cast

from perf_benchmark.core.logging import configure_logging, shutdown_logging
from perf_benchmark.core.models import Run, require_metadata
from perf_benchmark.core.observation import ObservationSettings
from perf_benchmark.core.validation import random_seed
from perf_benchmark.pipeline.context import RunContext
from perf_benchmark.pipeline.contracts import (
    ExecutorPlugin, ExporterPlugin, ExportResult, MetricsPlugin, SaverPlugin, SchedulerPlugin,
)
from perf_benchmark.pipeline.hooks import (
    HookContext, HookRegistry, create_registry as create_hook_registry,
    load_configured as load_configured_hooks,
)
from perf_benchmark.pipeline.metrics import MetricsRuntime
from perf_benchmark.pipeline.payloads import BlobStore
from perf_benchmark.pipeline.registry import StageRegistry
from perf_benchmark.pipeline.resources import own
from perf_benchmark.pipeline.saver import SaverRuntime
from perf_benchmark.pipeline.streaming import PreparedCorpus
from perf_benchmark.pipeline.trials import TrialController
from perf_benchmark.plugins import create_registry as create_stage_registry
from perf_benchmark.runtime.cancellation import CancellationToken
from perf_benchmark.runtime.events import EventDispatcher
from perf_benchmark.runtime.observation import ObservationRuntime

logger = logging.getLogger("perf_benchmark.coordinator")
_DATA_STAGES = ("loader", "normalization", "selector")


class _StageLifecycle:
    """Own terminal exclusivity and the common lifecycle event envelope."""

    def __init__(self, ctx: RunContext):
        self.ctx = ctx
        self.states: dict[str, str] = {}

    async def emit(self, event: str, **data):
        stage = event.split(".")[0]
        await self.ctx.events.emit(
            event, stage="coordinator" if stage == "run" else stage, data=data,
        )

    async def start(self, stage: str):
        self.states[stage] = "started"
        binding = self.ctx.binding(stage)
        await self.emit(f"{stage}.started", plugin=binding.name)
        return binding.plugin

    async def complete(self, stage: str, *, status: str = "succeeded"):
        await self._terminal(stage, "completed", status=status)

    async def cancel(self, stage: str):
        await self._terminal(stage, "cancelled", status="cancelled", error=self.ctx.cancellation.reason)

    async def complete_open(self):
        for stage in _DATA_STAGES:
            await self.complete(stage)

    async def cancel_open(self):
        for stage in _DATA_STAGES:
            await self.cancel(stage)

    async def fail_open(self, error: BaseException, *, stages=None):
        for stage in stages or StageRegistry.STAGES:
            await self._terminal(stage, "failed", status="failed", error=f"{type(error).__name__}: {error}")

    async def _terminal(self, stage, outcome, **data):
        if self.states.get(stage) == "started":
            self.states[stage] = outcome
            await self.emit(f"{stage}.{outcome}", plugin=self.ctx.binding(stage).name, **data)


class _Results:
    """One result cluster shared by success and partial-result finalization."""

    sink: SaverRuntime | None
    metrics: MetricsRuntime | None
    metrics_finalized: bool

    def __init__(self, stages):
        self.stages = stages
        self.sink = self.metrics = None
        self.metrics_finalized = False

    async def finalize_metrics(self, run):
        if self.metrics is not None and not self.metrics_finalized:
            assert self.sink is not None
            points = await self.metrics.finalize(run)
            await self.sink.write_metric_points(points)
            self.metrics_finalized = True

    async def finalize_saver(self, run, status):
        assert self.sink is not None
        reader = await self.sink.finalize(run)
        await self.stages.emit("saver.transaction.committed", location=self.sink.artifact.location)
        await self.stages.complete("saver", status=status)
        return reader

    async def preserve_partial(self, run):
        try:
            await self.finalize_metrics(run)
        except BaseException:
            logger.exception("partial metrics finalization failed")
        try:
            if self.sink is not None:
                await self.finalize_saver(run, "partial")
                return
        except BaseException:
            logger.exception("partial result finalization failed")
        if self.stages.states.get("saver") == "started":
            try:
                data = ({"location": self.sink.artifact.location} if self.sink else
                        {"plugin": self.stages.ctx.binding("saver").name})
                await self.stages.emit("saver.transaction.rolled_back", **data)
            except Exception:
                logger.exception("saver rollback hook failed")


class Coordinator:
    def __init__(self, registry: StageRegistry | None = None, hook_registry: HookRegistry | None = None):
        self.registry = registry or create_stage_registry()
        self.hook_registry = hook_registry or create_hook_registry()

    async def execute(self, config: dict, *, base_dir: Path | None = None,
                      cancellation: CancellationToken | None = None) -> Run:
        self._validate(config)
        seed = random_seed(config.get("seed", 0))
        bindings = self.registry.bind_pipeline(config["pipeline"])
        cast(SchedulerPlugin, bindings["scheduler"].plugin).validate_metrics(bindings["metrics"].plugin)
        observation = ObservationRuntime(ObservationSettings.parse(config.get("observation", {})))
        ObservationRuntime.validate(observation.settings)
        if observation.settings.enabled:
            cast(ExecutorPlugin, bindings["executor"].plugin).validate_observation()
        configure_logging(config.get("logging"))
        async with AsyncExitStack() as resources:
            resources.callback(shutdown_logging)
            root = base_dir or Path.cwd()
            load_configured_hooks(self.hook_registry, config.get("hooks", {}), root)
            run = Run(name=str(config.get("name", "run")))
            dispatcher = EventDispatcher(
                run, self.hook_registry, config.get("hooks", {}), HookContext(run.id, run.name, root),
            )
            own(resources, dispatcher.close)
            own(resources, observation.close)
            if observation.settings.enabled:
                dispatcher.add_observer("observation", observation, ("run.completed", "run.failed", "run.cancelled"))
            before = await dispatcher.emit(
                "run.before_start", {"name": run.name, "metadata": dict(run.metadata)}, stage="coordinator",
            )
            if not isinstance(before, dict) or not isinstance(before["name"], str) or not before["name"]:
                raise TypeError("run.before_start requires a non-empty name")
            run.name = before["name"]
            run.metadata = require_metadata(before["metadata"], event="run.before_start")
            run.metadata["seed"] = seed
            ctx = RunContext(bindings, root, dispatcher, cancellation or CancellationToken(),
                             BlobStore(), observation.settings, seed)
            corpus = PreparedCorpus(ctx.payloads)
            own(resources, corpus.close)
            stages = _StageLifecycle(ctx)
            results = _Results(stages)
            try:
                run.prepare()
                await stages.emit("run.preparing", name=run.name)
                await corpus.prepare(run, ctx, stages)
                if ctx.cancellation.is_cancelled():
                    run.finish(ctx.cancellation.reason)
                else:
                    run.start()
                    await stages.emit("run.started", name=run.name)

                executor = cast(ExecutorPlugin, await stages.start("executor"))
                await stages.emit("executor.bound", plugin=type(executor).__name__)
                saver = cast(SaverPlugin, await stages.start("saver"))
                await stages.emit("saver.transaction.started", plugin=ctx.binding("saver").name)
                sink = results.sink = await SaverRuntime.create(saver, run, ctx.saver_context())
                close_sink = own(resources, sink.close)
                await stages.emit("saver.artifact.created", kind=sink.artifact.kind, location=sink.artifact.location)
                await observation.start(sink, config["pipeline"]["saver"], run)

                metrics_plugin = cast(MetricsPlugin, await stages.start("metrics"))
                metrics = results.metrics = await MetricsRuntime.create(
                    metrics_plugin, ctx.metrics_context(), publish_results=sink.write_results,
                )
                close_metrics = own(resources, metrics.close)
                if observation.settings.enabled:
                    observation.watch("metrics", metrics.enable_diagnostics())
                scheduler = cast(SchedulerPlugin, await stages.start("scheduler"))
                trials = TrialController(run, corpus, executor, metrics, sink, ctx)
                if not ctx.cancellation.is_cancelled():
                    await scheduler.schedule(trials, ctx.scheduler_context())
                run.finish(ctx.cancellation.reason if ctx.cancellation.is_cancelled() else None)
                for stage in ("scheduler", "executor"):
                    if ctx.cancellation.is_cancelled():
                        await stages.cancel(stage)
                    else:
                        await stages.complete(stage, status=run.status)

                await results.finalize_metrics(run)
                await close_metrics()
                await stages.complete("metrics", status=run.status)
                reader = await results.finalize_saver(run, run.status)
                exporter = cast(ExporterPlugin, await stages.start("exporter"))
                exported = await exporter.export(run.id, reader, ctx.exporter_context())
                if not isinstance(exported, ExportResult):
                    raise TypeError("exporter must return ExportResult")
                for output in exported.outputs:
                    run.artifacts[output.kind] = output.location
                    await stages.emit("exporter.output.completed", kind=output.kind,
                                      location=output.location, format=output.format)
                await stages.complete("exporter", status=run.status)
                await close_sink()
                terminal = "completed" if run.status == "succeeded" else run.status
                await stages.emit(f"run.{terminal}", status=run.status)
                return run
            except BaseException as exc:
                run.fail(f"{type(exc).__name__}: {exc}")
                logger.exception("run failed run_id=%s", run.id)
                await results.preserve_partial(run)
                await stages.fail_open(exc)
                try:
                    await stages.emit("run.failed", status=run.status, error=run.error)
                except Exception:
                    logger.exception("run.failed hook failed")
                raise

    @staticmethod
    def _validate(config: dict) -> None:
        if "plugins" in config:
            raise ValueError("plugins configuration is not supported; register Stage Plugins in perf_benchmark.plugins")
        if not isinstance(config.get("pipeline"), dict):
            raise ValueError("pipeline must be an object")
        if "streaming" in config:
            raise ValueError("streaming configuration is not supported")
