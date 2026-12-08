from __future__ import annotations

from contextlib import AsyncExitStack
import logging

from perf_benchmark.core.errors import ResultArchiveError
import asyncio
from pathlib import Path
from time import perf_counter_ns
from typing import cast

from perf_benchmark.core.logging import configure_logging, shutdown_logging
from perf_benchmark.core.models import Run, StageMeasurements, now, require_metadata
from perf_benchmark.core.observation import ObservationSettings
from perf_benchmark.core.response_quality import QualitySettings
from perf_benchmark.core.validation import random_seed
from perf_benchmark.pipeline.context import (
    ExecutorContext, ExporterContext, MetricsContext, RunContext, SaverContext, SchedulerContext,)
from perf_benchmark.pipeline.contracts import (
    ExecutorPlugin, ExporterPlugin, ExportResult, MetricsPlugin, SaverPlugin, SchedulerPlugin,)
from perf_benchmark.pipeline.hooks import (
    HookContext, HookRegistry, create_registry as create_hook_registry,
    load_configured as load_configured_hooks,)
from perf_benchmark.pipeline.results.inspection import InspectionRun, inspection_bindings
from perf_benchmark.pipeline.results.metrics import MetricsRuntime
from perf_benchmark.pipeline.preparation.payloads import BlobStore
from perf_benchmark.pipeline.registry import StageRegistry
from perf_benchmark.pipeline.resources import finish_task, own
from perf_benchmark.pipeline.results.saver import SaverRuntime
from perf_benchmark.pipeline.preparation.streaming import PreparedCorpus
from perf_benchmark.pipeline.preparation.tool_content import dataset_mode
from perf_benchmark.pipeline.execution.trials import TrialController
from perf_benchmark.pipeline.contracts.preparation import TrialPreparation
from perf_benchmark.plugins import create_registry as create_stage_registry
from perf_benchmark.runtime.cancellation import CancellationToken
from perf_benchmark.runtime.events import EventDispatcher
from perf_benchmark.runtime.observation import ObservationRuntime

logger = logging.getLogger("perf_benchmark.coordinator")


class _StageLifecycle:
    """Own terminal exclusivity and the common lifecycle event envelope."""

    def __init__(self, ctx: RunContext, timings):
        self.ctx = ctx
        self.timings = timings
        self.sink: SaverRuntime | None = None

    async def emit(self, event: str, *, at_ns=None, **data):
        stage = event.split(".")[0]
        await self.ctx.events.emit(
            event, stage="coordinator" if stage == "run" else stage, data=data, at_ns=at_ns,)

    async def publish(self):
        if self.sink is not None:
            await self.sink.write_run_measurement("stages", self.timings)

    async def start(self, stage: str):
        binding = self.ctx.binding(stage)
        timing = self.timings[stage] = StageMeasurements(
            plugin=binding.name, started_ns=perf_counter_ns(), started_at=now(),)
        await self.publish()
        await self.emit(f"{stage}.started", plugin=binding.name, at_ns=timing.started_ns)
        return binding.plugin

    async def finish(self, *stages, outcome="completed", **data):
        data.setdefault("status", "succeeded" if outcome == "completed" else outcome)
        if outcome == "cancelled":
            data.setdefault("error", self.ctx.cancellation.reason)
        for stage in stages:
            timing = self.timings.get(stage)
            if timing is not None and timing.status == "started":
                timing.status = outcome
                timing.completed_ns, timing.completed_at = perf_counter_ns(), now()
                assert timing.started_ns is not None
                timing.duration_s = (timing.completed_ns - timing.started_ns) / 1e9
                await self.publish()
                await self.emit(f"{stage}.{outcome}", plugin=timing.plugin, at_ns=timing.completed_ns,
                                duration_s=timing.duration_s, **data)


class _Results:
    """One result cluster shared by success and partial-result finalization."""

    def __init__(self, stages: _StageLifecycle, observation: ObservationRuntime):
        self.stages, self.observation = stages, observation
        self.sink: SaverRuntime | None = None
        self.metrics: MetricsRuntime | None = None
        self.metrics_finalized = False
        self.close_metrics = None
        self.close_quality = None
        self.close_inspection = None
        self.drain_inspection = None

    async def finalize_metrics(self, run):
        if self.close_inspection is not None and self.drain_inspection is None:
            self.drain_inspection = asyncio.create_task(self.close_inspection())
        if self.metrics is not None and not self.metrics_finalized:
            assert self.sink is not None
            points = await self.metrics.finalize(run)
            await self.sink.write_metric_points(points)
            self.metrics_finalized = True

    async def finalize_saver(self, run, status):
        assert self.sink is not None
        if self.drain_inspection is not None:
            await finish_task(self.drain_inspection)
        reader = await self.sink.finalize(run)
        await self.stages.emit("saver.transaction.committed", location=self.sink.artifact.location)
        await self.stages.finish("saver", status=status)
        await self.sink.flush()
        await self.observation.close(cancellation=self.stages.ctx.cancellation)
        if self.observation.settings.enabled:
            await self.sink.write_run_measurement('observation_summary', {
                'output_messages_sent': self.observation.outputs_sent,
                'output_messages_dropped': self.observation.outputs_dropped,
                'observer': self.observation.summary,
                'availability': 'observed' if self.observation.summary is not None else 'unknown',})
            await self.sink.flush()
        return reader

    async def _rollback_saver(self):
        if "saver" not in self.stages.timings or self.stages.timings["saver"].status != "started":
            return
        try:
            data = ({"location": self.sink.artifact.location} if self.sink else
                    {"plugin": self.stages.ctx.binding("saver").name})
            await self.stages.emit("saver.transaction.rolled_back", **data)
        except Exception:
            logger.exception("saver rollback hook failed")

    async def preserve_partial(self, run):
        metrics_error = None
        try:
            await _finish_shielded(
                asyncio.create_task(self.finalize_metrics(run)), self.stages.ctx.cancellation,)
        except BaseException as exc:
            logger.exception("partial metrics finalization failed")
            metrics_error = exc
        if self.close_metrics is not None:
            try:
                await _finish_shielded(asyncio.create_task(self.close_metrics()), self.stages.ctx.cancellation)
            except BaseException:
                # own() retains this failed close for exit-stack unwind, which
                # preserves the primary error or raises when none is in flight.
                logger.exception("partial metrics close failed")
        if self.sink is not None:
            if self.close_quality is not None:
                try:
                    await _finish_shielded(asyncio.create_task(self.close_quality()), self.stages.ctx.cancellation)
                except BaseException as exc:
                    metrics_error = metrics_error or exc
            try:
                await _finish_shielded(
                    asyncio.create_task(self.finalize_saver(run, "partial")), self.stages.ctx.cancellation,
                )
            except BaseException as exc:
                if isinstance(exc, Exception):
                    logger.exception("partial result finalization failed")
                await self._rollback_saver()
                raise
            if isinstance(metrics_error, Exception):
                raise metrics_error
            return
        await self._rollback_saver()
        if metrics_error is not None:
            raise metrics_error


async def _finish_shielded(task, cancellation):
    """Wait until task finishes. Once the benchmark token is set, our Task.cancel must not cancel it."""
    current = asyncio.current_task()
    try:
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                if not cancellation.is_cancelled():
                    break
                if current is not None:
                    while current.cancelling():
                        current.uncancel()
        if task.done():
            return task.result()
    finally:
        if not task.done():
            if current is not None:
                while current.cancelling():
                    current.uncancel()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    raise asyncio.CancelledError


class Coordinator:
    def __init__(self, registry: StageRegistry | None = None, hook_registry: HookRegistry | None = None):
        self.registry = registry or create_stage_registry()
        self.hook_registry = hook_registry or create_hook_registry()

    async def execute(self, config: dict, *, base_dir: Path | None = None,
                      cancellation: CancellationToken | None = None,
                      evidence: dict | None = None, preparation: TrialPreparation | None = None,
                      live_display=None, run_id: str | None = None) -> Run:
        self._validate(config)
        tool_content = dataset_mode(config)
        evidence = require_metadata(evidence or {}, event="run.evidence")
        seed = random_seed(config.get("seed", 0))
        quality_settings = QualitySettings.parse(config.get("response_quality", {}), base_dir=base_dir)
        bindings = self.registry.bind_pipeline(config["pipeline"])
        body_store, inspector = inspection_bindings(bindings)
        if inspector is not None and quality_settings.enabled:
            raise ValueError("response-inspector and response_quality require exclusive answer capture")
        cast(SchedulerPlugin, bindings["scheduler"].plugin).validate_metrics(bindings["metrics"].plugin)
        observation = ObservationRuntime(ObservationSettings.parse(config.get("observation", {}), base_dir=base_dir))
        ObservationRuntime.validate(observation.settings)
        if observation.settings.enabled and observation.settings.trace_mode != "benchmark":
            cast(ExecutorPlugin, bindings["executor"].plugin).validate_observation()
        configure_logging(config.get("logging"))
        async with AsyncExitStack() as resources:
            resources.callback(shutdown_logging)
            root = base_dir or Path.cwd()
            load_configured_hooks(self.hook_registry, config.get("hooks", {}), root)
            name = str(config.get("name", "run"))
            run = Run(name=name) if run_id is None else Run(name=name, id=run_id)
            dispatcher = EventDispatcher(
                run, self.hook_registry, config.get("hooks", {}), HookContext(run.id, run.name, root),
            )
            own(resources, dispatcher.close)
            own(resources, observation.close)
            before = await dispatcher.emit(
                "run.before_start", {"name": run.name, "metadata": dict(run.metadata)}, stage="coordinator",
            )
            if not isinstance(before, dict) or not isinstance(before["name"], str) or not before["name"]:
                raise TypeError("run.before_start requires a non-empty name")
            if run_id is not None and before["name"] != name:
                raise ValueError("run.before_start cannot rename a registered task")
            run.name = before["name"]
            run.metadata = require_metadata(before["metadata"], event="run.before_start")
            run.metadata["seed"] = seed
            ctx = RunContext(bindings, root, dispatcher, cancellation or CancellationToken(),
                             BlobStore(), observation.settings, seed, tool_content=tool_content)
            corpus = PreparedCorpus(ctx.payloads)
            own(resources, corpus.close)
            stages = _StageLifecycle(ctx, run.measurements.stages)
            results = _Results(stages, observation)
            try:
                run.prepare()
                await stages.emit("run.preparing", name=run.name)
                _bind_executor_paths(ctx)
                await corpus.prepare(run, ctx, stages)
                run.metadata["tool_content"] = tool_content
                if tool_content == "text":
                    for name in ("converted_tool_calls", "converted_tool_results"):
                        run.metadata[name] = int(run.counts.get(name, 0))
                    send_tokens = run.counts.get("tool_content_send_input_tokens")
                    text_tokens = run.counts.get("tool_content_text_input_tokens")
                    if send_tokens is not None and text_tokens is not None:
                        run.metadata["tool_content_input_token_delta"] = int(send_tokens) - int(text_tokens)
                if not ctx.cancellation.is_cancelled():
                    _reject_verbatim_system_prompt(ctx, corpus)
                if ctx.cancellation.is_cancelled():
                    run.finish(ctx.cancellation.reason)
                else:
                    run.start()
                    await stages.emit("run.started", name=run.name)

                executor = cast(ExecutorPlugin, await stages.start("executor"))
                await stages.emit("executor.bound", plugin=type(executor).__name__)
                saver = cast(SaverPlugin, await stages.start("saver"))
                await stages.emit("saver.transaction.started", plugin=ctx.binding("saver").name)
                sink = results.sink = await SaverRuntime.create(saver, run, SaverContext(ctx.base_dir, ctx.cancellation, observation.committed))
                close_sink = own(resources, sink.close)
                stages.sink = sink
                fingerprints = sorted({t.profile.tokenizer_fingerprint for p in corpus.plans for t in p.turns
                                       if t.profile is not None and t.profile.tokenizer_fingerprint is not None})
                conditions = evidence.get("conditions")
                if isinstance(conditions, dict):
                    from perf_benchmark.app.evidence import fingerprint_condition
                    conditions["tokenizer_fingerprint"] = require_metadata(
                        fingerprint_condition(fingerprints), event="run.conditions")
                    if tool_content == "text":
                        conditions["tool_content"] = require_metadata(
                            {"value": tool_content, "status": "observed"}, event="run.conditions")
                    else:
                        conditions.pop("tool_content", None)
                await sink.write_run_measurement("evidence", evidence)
                tool_record = {"mode": tool_content, "comparable_with_send": tool_content == "send",
                    "converted_tool_calls": int(run.metadata.get("converted_tool_calls", 0)),
                    "converted_tool_results": int(run.metadata.get("converted_tool_results", 0)),}
                if "tool_content_input_token_delta" in run.metadata:
                    tool_record["input_token_delta"] = run.metadata["tool_content_input_token_delta"]
                await sink.write_run_measurement("tool_content", tool_record)
                await sink.write_run_measurement("observation_mode", {"enabled": observation.settings.enabled,
                    "trace_mode": observation.settings.trace_mode, "trace_export": observation.settings.trace_export})
                await sink.write_run_measurement("response_quality", quality_settings.safe_summary())
                if quality_settings.enabled:
                    # The expected checker set must survive a crash before any
                    # request or body can enter the optional quality path.
                    await sink.flush()
                    from perf_benchmark.runtime.response_quality import ResponseQualityRuntime
                    quality = await ResponseQualityRuntime.create(quality_settings, run.id, sink)
                    ctx.quality_capture = quality
                    results.close_quality = own(resources, lambda: quality.close(
                        cancelled=ctx.cancellation.is_cancelled() or run.status in {"failed", "cancelled"},
                        finished_at=run.finished_at))
                await stages.publish()
                await stages.emit("saver.artifact.created", kind=sink.artifact.kind, location=sink.artifact.location)
                await observation.start(sink, config["pipeline"]["saver"], run,
                                        executor=bindings["executor"].name,
                                        snapshot_socket=live_display.socket_path if live_display else None,
                                        prometheus_url=live_display.prometheus_url if live_display else None,
                                        display_pid=live_display.process.pid if live_display else None)

                metrics_plugin = cast(MetricsPlugin, await stages.start("metrics"))
                metrics = results.metrics = await MetricsRuntime.create(
                    metrics_plugin, MetricsContext(ctx.cancellation, ctx.seed, run.id, observation.sampled_output if observation.settings.enabled and observation.settings.trace_mode == "debug" else None), publish_results=sink.write_results, wait_for_results=sink.wait_for_headroom,
                )
                close_metrics = results.close_metrics = own(resources, metrics.close)
                if observation.settings.enabled:
                    observation.watch("metrics", metrics.enable_diagnostics())
                if body_store is not None:
                    if inspector is not None:
                        await stages.start("exporter")
                    inspection = InspectionRun(run.id, sink)
                    results.close_inspection = own(resources, lambda: inspection.close(
                        cancellation=ctx.cancellation, partial=run.status in {"cancelled", "failed"}))
                    await inspection.start(body_store, inspector, ctx.base_dir, bindings["executor"].name)
                    if inspector is not None:
                        ctx.quality_capture = inspection.capture
                scheduler = cast(SchedulerPlugin, await stages.start("scheduler"))
                executor_context = ExecutorContext(
                    ctx.cancellation, ctx.quality_capture,
                    snapshots=await asyncio.to_thread(corpus.snapshot_catalog),
                )
                trials = TrialController(run, corpus, executor, metrics, sink, ctx, executor_context, preparation)
                observation.watch("load", lambda: trials.diagnostics())
                if not ctx.cancellation.is_cancelled():
                    # Shield the workload from Task.cancel. A second cancel during
                    # token shutdown makes the producer drop its stop sentinel and
                    # the worker then blocks forever in queue.get().
                    workload = asyncio.create_task(
                        scheduler.schedule(trials, SchedulerContext(ctx.cancellation, ctx.seed)))
                    await _finish_shielded(workload, ctx.cancellation)
                run.finish(ctx.cancellation.reason if ctx.cancellation.is_cancelled() else None)
                await stages.finish("scheduler", "executor", status=run.status,
                                    outcome="cancelled" if ctx.cancellation.is_cancelled() else "completed")

                await results.finalize_metrics(run)
                await close_metrics()
                await stages.finish("metrics", status=run.status)
                if results.close_quality is not None:
                    await results.close_quality()
                reader = await results.finalize_saver(run, run.status)
                if live_display is not None:
                    try:
                        await live_display.stop()
                    except Exception:
                        logger.exception("TUI shutdown failed; committed benchmark results remain authoritative")
                if inspector is None:
                    await stages.start("exporter")
                exporters = cast(tuple[ExporterPlugin, ...], bindings["exporter"].plugin)
                exporter_ctx = ExporterContext(ctx.base_dir, ctx.cancellation)
                for exporter in exporters:
                    exported = await exporter.export(run.id, reader, exporter_ctx)
                    if not isinstance(exported, ExportResult):
                        raise TypeError("exporter must return ExportResult")
                    for output in exported.outputs:
                        if output.kind in run.artifacts and run.artifacts[output.kind] != output.location:
                            raise ValueError(f"duplicate exporter output kind: {output.kind}")
                        run.artifacts[output.kind] = output.location
                        await stages.emit("exporter.output.completed", kind=output.kind,
                                          location=output.location, format=output.format)
                await stages.finish("exporter", status=run.status)
            except ResultArchiveError:
                logger.exception("result archive delivery failed run_id=%s", run.id)
                raise
            except BaseException as exc:
                if live_display is not None:
                    try:
                        await live_display.stop()
                    except Exception:
                        logger.exception("TUI shutdown failed while preserving benchmark results")
                if isinstance(exc, asyncio.CancelledError) and ctx.cancellation.is_cancelled():
                    run.finish(ctx.cancellation.reason)
                    await results.preserve_partial(run)
                    await stages.finish(*StageRegistry.STAGES, outcome="cancelled", status=run.status)
                    await stages.emit("run.cancelled", status=run.status)
                    return run
                run.fail(f"{type(exc).__name__}: {exc}")
                logger.exception("run failed run_id=%s", run.id)
                await results.preserve_partial(run)
                try:
                    await stages.finish(*StageRegistry.STAGES, outcome="failed", error=run.error)
                    await stages.emit("run.failed", status=run.status, error=run.error)
                except Exception:
                    logger.exception("run.failed hook failed")
                raise

            async def deliver():
                # Closing seals the result. Later cancellation/errors must not
                # re-enter partial finalization or change its terminal facts.
                await close_sink()
                terminal = "completed" if run.status == "succeeded" else run.status
                await stages.emit(f"run.{terminal}", status=run.status)

            delivery = asyncio.create_task(deliver())
            try:
                await finish_task(delivery)
            except asyncio.CancelledError:
                if delivery.cancelled() or not ctx.cancellation.is_cancelled():
                    raise
                current = asyncio.current_task()
                if current is not None:
                    while current.cancelling():
                        current.uncancel()
            return run

    @staticmethod
    def _validate(config: dict) -> None:
        if "plugins" in config:
            raise ValueError("plugins configuration is not supported; register Stage Plugins in perf_benchmark.plugins")
        if not isinstance(config.get("pipeline"), dict):
            raise ValueError("pipeline must be an object")
        if "streaming" in config:
            raise ValueError("streaming configuration is not supported")


def _bind_executor_paths(ctx) -> None:
    bind = getattr(ctx.binding("executor").plugin, "bind_run_paths", None)
    if bind is not None:
        bind(ctx.base_dir)


def _reject_verbatim_system_prompt(ctx, corpus) -> None:
    """Fail load, before run.start, when any verbatim turn would drop a system prompt."""
    check = getattr(ctx.binding("executor").plugin, "validate_loaded_turns", None)
    if check is not None:
        check(turn.context_mode for plan in corpus.plans for turn in plan.turns)
