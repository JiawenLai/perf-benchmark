from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from perf_benchmark.core.errors import StageError
from perf_benchmark.core.lifecycle import EXECUTOR_BOUND, RUN_CANCELLED, RUN_COMPLETED, RUN_FAILED, RUN_STARTED
from perf_benchmark.core.logging import configure_logging
from perf_benchmark.core.models import Run
from perf_benchmark.hooks import HookRegistry, create_registry as create_hook_registry
from perf_benchmark.hooks.contracts import HookContext
from perf_benchmark.hooks.discovery import load_configured as load_configured_hooks
from perf_benchmark.hooks.dispatcher import EventDispatcher
from perf_benchmark.pipeline.context import RunContext
from perf_benchmark.pipeline.registry import StageRegistry
from perf_benchmark.plugins import create_registry as create_stage_registry
from perf_benchmark.plugins.discovery import load_configured as load_configured_plugins
from perf_benchmark.runtime.cancellation import CancellationToken

logger = logging.getLogger("perf_benchmark.coordinator")


class Coordinator:
    def __init__(self, registry: StageRegistry | None = None, hook_registry: HookRegistry | None = None) -> None:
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
        dispatcher = EventDispatcher(
            run,
            self.hook_registry,
            config.get("hooks", {}),
            HookContext(run.id, run.name, root),
        )
        ctx = RunContext(run.name, config, root, dispatcher, cancellation or CancellationToken())
        logger.info("run starting run_id=%s name=%s base_dir=%s", run.id, run.name, root)
        run.start()
        await dispatcher.emit(RUN_STARTED, stage="coordinator", data={"name": run.name})
        await dispatcher.barrier("coordinator")
        try:
            run = await self._run_stage("loader", "load", run, ctx)
            run = await self._run_stage("normalization", "normalize", run, ctx, link=True)
            run = await self._run_stage("selector", "select", run, ctx, link=True)
            await self._bind_executor(run, ctx)
            run = await self._run_stage("scheduler", "schedule", run, ctx)
            run.finish()
            run = await self._run_stage("metrics", "calculate", run, ctx)
            run = await self._run_stage("saver", "save", run, ctx)
            run = await self._run_stage("exporter", "export", run, ctx)
        except Exception as exc:
            run.fail(f"{type(exc).__name__}: {exc}")
            logger.exception("run failed run_id=%s error=%s", run.id, run.error)
            await self._safe_terminal(dispatcher, RUN_FAILED, {"status": run.status, "error": run.error})
            raise
        terminal = RUN_CANCELLED if run.status == "cancelled" else RUN_FAILED if run.status == "failed" else RUN_COMPLETED
        await dispatcher.emit(terminal, stage="coordinator", data={"status": run.status})
        await dispatcher.barrier("coordinator")
        logger.info(
            "run finished run_id=%s status=%s trials=%d sessions=%d turns=%d artifacts=%d",
            run.id, run.status, len(run.trials), len(run.sessions), len(run.turns), len(run.artifacts),
        )
        return run

    async def _run_stage(
        self,
        stage: str,
        method: str,
        run: Run,
        ctx: RunContext,
        *,
        link: bool = False,
    ) -> Run:
        stage_ctx = ctx.stage(stage)
        await ctx.events.emit(f"{stage}.started", stage=stage, data={"plugin": stage_ctx.plugin})
        try:
            plugin = self.registry.create(stage, stage_ctx.plugin, stage_ctx.settings)
            result = await getattr(plugin, method)(run, stage_ctx)
            if result is not run:
                raise TypeError("plugin must return the input Run")
            if link:
                run.link()
            await ctx.events.barrier(stage)
        except Exception as exc:
            await self._safe_stage_failure(ctx.events, stage, exc)
            raise StageError(stage, str(exc)) from exc
        await ctx.events.emit(f"{stage}.completed", stage=stage, data={"plugin": stage_ctx.plugin})
        await ctx.events.barrier(stage)
        return run

    async def _bind_executor(self, run: Run, ctx: RunContext) -> None:
        stage = "executor"
        stage_ctx = ctx.stage(stage)
        await ctx.events.emit("executor.started", stage=stage, data={"plugin": stage_ctx.plugin})
        try:
            plugin = self.registry.create(stage, stage_ctx.plugin, stage_ctx.settings)
            factory = await plugin.bind(run, stage_ctx)
            if not callable(factory):
                raise TypeError("plugin must return a runtime factory")
            ctx.executor_factory = factory
            await ctx.events.emit(EXECUTOR_BOUND, stage=stage, data={"plugin": stage_ctx.plugin})
            await ctx.events.barrier(stage)
        except Exception as exc:
            await self._safe_stage_failure(ctx.events, stage, exc)
            raise StageError(stage, str(exc)) from exc
        await ctx.events.emit("executor.completed", stage=stage, data={"plugin": stage_ctx.plugin})
        await ctx.events.barrier(stage)

    @staticmethod
    async def _safe_stage_failure(events: EventDispatcher, stage: str, error: Exception) -> None:
        try:
            await events.emit(f"{stage}.failed", stage=stage, data={"error": f"{type(error).__name__}: {error}"})
            await events.barrier(stage)
        except Exception:
            logger.exception("stage failure handler failed stage=%s", stage)

    @staticmethod
    async def _safe_terminal(events: EventDispatcher, name: str, data: dict[str, Any]) -> None:
        try:
            await events.emit(name, stage="coordinator", data=data)
            await events.barrier("coordinator")
        except Exception:
            logger.exception("terminal event handler failed event=%s", name)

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
