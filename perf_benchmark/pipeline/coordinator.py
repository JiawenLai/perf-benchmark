from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
import logging
from pathlib import Path
from typing import Any

from perf_benchmark.core.lifecycle import (
    PLUGIN_CLOSED, PLUGIN_CREATED, RUN_CANCELLED, RUN_COMPLETED,
    RUN_FAILED, RUN_STARTED,
)
from perf_benchmark.core.logging import configure_logging
from perf_benchmark.core.models import Run, Trial
from perf_benchmark.hooks import HookRegistry, create_registry as create_hook_registry
from perf_benchmark.hooks.contracts import HookContext
from perf_benchmark.hooks.discovery import load_configured as load_configured_hooks
from perf_benchmark.hooks.dispatcher import EventDispatcher
from perf_benchmark.pipeline.context import RunContext
from perf_benchmark.pipeline.registry import StageRegistry
from perf_benchmark.pipeline.streaming import decode_sessions, streaming_settings
from perf_benchmark.plugins import create_registry as create_stage_registry
from perf_benchmark.plugins.discovery import load_configured as load_configured_plugins
from perf_benchmark.runtime.cancellation import CancellationToken

logger = logging.getLogger("perf_benchmark.coordinator")


class _ManagedRuntime:
    def __init__(self, runtime) -> None:
        self.runtime = runtime
        self.closed = False

    async def prepare(self, run, ctx) -> None:
        await self.runtime.prepare(run, ctx)

    async def execute_turn(self, session, turn, ctx):
        return await self.runtime.execute_turn(session, turn, ctx)

    async def close(self) -> None:
        if not self.closed:
            await self.runtime.close()
            self.closed = True


class _StageLifecycle:
    def __init__(self, ctx: RunContext) -> None:
        self.ctx = ctx
        self.states: dict[str, str] = {}

    async def start(self, stage: str) -> None:
        plugin = self.ctx.stage(stage).plugin
        self.states[stage] = "started"
        await self.ctx.events.emit(f"{stage}.started", stage=stage, data={"plugin": plugin})
        await self.ctx.events.emit(
            PLUGIN_CREATED, stage=stage, data={"stage": stage, "plugin": plugin}
        )

    async def complete(self, stage: str, *, status: str = "succeeded") -> None:
        if self.states.get(stage) != "started":
            return
        self.states[stage] = "completed"
        plugin = self.ctx.stage(stage).plugin
        await self.ctx.events.emit(
            f"{stage}.completed", stage=stage,
            data={"plugin": plugin, "status": status},
        )
        await self.ctx.events.emit(
            PLUGIN_CLOSED, stage=stage, data={"stage": stage, "plugin": plugin}
        )

    async def fail(self, stage: str, error: BaseException) -> None:
        if self.states.get(stage) != "started":
            return
        self.states[stage] = "failed"
        plugin = self.ctx.stage(stage).plugin
        await self.ctx.events.emit(
            f"{stage}.failed", stage=stage,
            data={"plugin": plugin, "error": f"{type(error).__name__}: {error}"},
        )
        await self.ctx.events.emit(
            PLUGIN_CLOSED, stage=stage, data={"stage": stage, "plugin": plugin}
        )

    async def fail_open(self, error: BaseException) -> None:
        for stage in StageRegistry.STAGES:
            await self.fail(stage, error)

    def stream(self, stage: str, source: AsyncIterator):
        async def managed():
            try:
                async for item in source:
                    yield item
            except BaseException as exc:
                await self.fail(stage, exc)
                raise
            else:
                await self.complete(stage)
        return managed()


class Coordinator:
    def __init__(
        self,
        registry: StageRegistry | None = None,
        hook_registry: HookRegistry | None = None,
    ) -> None:
        self.registry = registry or create_stage_registry()
        self.hook_registry = hook_registry or create_hook_registry()

    async def execute(
        self, config: dict[str, Any], *, base_dir: Path | None = None,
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
            run, self.hook_registry, config.get("hooks", {}),
            HookContext(run.id, run.name, root),
        )
        ctx = RunContext(
            run.id, run.name, config, root, dispatcher,
            cancellation or CancellationToken(), trial,
        )
        stages = _StageLifecycle(ctx)
        resources = AsyncExitStack()
        await resources.__aenter__()
        metrics = sink = None
        run.start()
        try:
            await dispatcher.emit(RUN_STARTED, stage="coordinator", data={"name": run.name})

            await stages.start("loader")
            loader = self._create("loader", ctx)
            source = await loader.open(run, ctx.stage("loader"))
            resources.push_async_callback(source.close)
            raw = stages.stream("loader", source.batches())

            await stages.start("normalization")
            normalizer = self._create("normalization", ctx)
            normalized = stages.stream(
                "normalization",
                normalizer.transform(raw, run, ctx.stage("normalization")),
            )

            await stages.start("selector")
            selector = self._create("selector", ctx)
            selected = stages.stream(
                "selector", selector.select(normalized, run, ctx.stage("selector"))
            )

            await stages.start("executor")
            executor = self._create("executor", ctx)
            runtime = _ManagedRuntime(await executor.bind(run, ctx.stage("executor")))
            resources.push_async_callback(runtime.close)
            await stages.complete("executor")

            await stages.start("metrics")
            metrics_plugin = self._create("metrics", ctx)
            metrics = await metrics_plugin.bind(run, ctx.stage("metrics"))
            resources.push_async_callback(metrics.close)
            ctx.measurements = metrics

            await stages.start("saver")
            saver = self._create("saver", ctx)
            sink = await saver.open(run, ctx.stage("saver"))
            resources.push_async_callback(sink.close)

            await stages.start("scheduler")
            scheduler = self._create("scheduler", ctx)
            await scheduler.schedule(
                run, decode_sessions(selected, trial.id), runtime,
                metrics, sink, ctx.stage("scheduler"),
            )
            await stages.complete("scheduler")
            for stage in ("loader", "normalization", "selector"):
                await stages.complete(stage, status=trial.status)

            run.finish(trial)
            await metrics.finalize(run)
            await stages.complete("metrics")
            results = await sink.finalize(run)
            await stages.complete("saver")

            await stages.start("exporter")
            exporter = self._create("exporter", ctx)
            await exporter.export(run, results, ctx.stage("exporter"))
            await stages.complete("exporter")

            terminal = (
                RUN_CANCELLED if run.status == "cancelled"
                else RUN_FAILED if run.status == "failed"
                else RUN_COMPLETED
            )
            await dispatcher.emit(terminal, stage="coordinator", data={"status": run.status})
            return run
        except BaseException as exc:
            run.fail(f"{type(exc).__name__}: {exc}")
            logger.exception("run failed run_id=%s", run.id)
            if metrics is not None and stages.states.get("metrics") == "started":
                try:
                    await metrics.finalize(run)
                    await stages.complete("metrics", status="partial")
                except Exception:
                    logger.exception("partial metrics finalization failed")
            if sink is not None and stages.states.get("saver") == "started":
                try:
                    await sink.finalize(run)
                    await stages.complete("saver", status="partial")
                except Exception:
                    logger.exception("partial result finalization failed")
            await stages.fail_open(exc)
            try:
                await dispatcher.emit(
                    RUN_FAILED, stage="coordinator",
                    data={"status": run.status, "error": run.error},
                )
            except Exception:
                logger.exception("run.failed interceptor failed")
            raise
        finally:
            await resources.aclose()
            await dispatcher.close()

    def _create(self, stage: str, ctx: RunContext):
        stage_ctx = ctx.stage(stage)
        return self.registry.create(stage, stage_ctx.plugin, stage_ctx.settings)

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
                raise ValueError(f"pipeline.{stage}.settings must be an object")
        streaming_settings(config)


__all__ = ["Coordinator"]
