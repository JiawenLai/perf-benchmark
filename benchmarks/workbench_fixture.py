"""Deterministic synthetic browser data, never historical performance evidence.

Reuse the storage benchmark's body-free request facts and the production
MetricsRuntime -> SaverRuntime -> SQLiteSaver path. The fixture has its own
fixed reference clock so the real seven-day retention rule remains testable.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from contextlib import AsyncExitStack, ExitStack, contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import patch

from benchmarks.sqlite_parquet_comparison import fixture_events, namespace
from perf_benchmark.app.results import monitor, observation, projections
from perf_benchmark.core.models import Run, Session, Trial
from perf_benchmark.pipeline.context import MetricsContext, SaverContext
from perf_benchmark.pipeline.contracts.facts import (
    LoadProfile,
    RepetitionPlan,
    ResourceLimits,
    TrialFact,
    TrialSchedulingFact,
)
from perf_benchmark.pipeline.results.measurement import AttemptFact, SessionFact, TurnFact
from perf_benchmark.pipeline.results.metrics import MetricsRuntime
from perf_benchmark.pipeline.results.saver import SaverRuntime
from perf_benchmark.plugins.exporter.html.render import plain
from perf_benchmark.plugins.metrics.standard import StandardMetrics
from perf_benchmark.plugins.saver.sqlite import SQLiteSaver, archive
from perf_benchmark.runtime.cancellation import CancellationToken


RUN_ID = "edges-64"
TRIAL_ID = RUN_ID + ":trial"
REQUEST_COUNT = 64
SEED = 1
MONOTONIC_NS = 1_000_000_000
STARTED_AT = "2026-09-29T00:00:00+00:00"
FINISHED_AT = "2026-09-29T00:00:00.212600+00:00"
REFERENCE_NOW = datetime.fromisoformat("2026-09-30T00:00:00+00:00")


@contextmanager
def browser_fixture_environment(root: Path):
    """Scope the clock and all coordination files to this synthetic server.

    Production retention code still compares finish + seven days against a
    clock. Only the test clock is fixed; no TTL or reader validation is changed.
    Frozen performance datasets never enter this context.
    """
    coordination = root / "_coordination"
    coordination.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        stack.enter_context(patch.object(archive, "_sealing_root", lambda: coordination))
        stack.enter_context(patch.object(archive, "utc_now", lambda: REFERENCE_NOW))
        for module in (projections, observation, monitor):
            stack.enter_context(patch.object(module, "time", lambda: REFERENCE_NOW.timestamp()))
        yield


async def build_browser_fixture(root: Path):
    """Create one fresh fixture directory; existing output is never overwritten."""
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=False)
    with browser_fixture_environment(root):
        return await _build(root)


async def _build(root):
    directory = root / RUN_ID
    directory.mkdir()
    path = directory / "results.db"
    events = tuple(
        namespace(event, RUN_ID) for event in fixture_events(REQUEST_COUNT, "prepared", "edges")
    )
    turns = tuple(event for event in events if type(event) is TurnFact)
    attempts = tuple(event for event in events if isinstance(event, AttemptFact))
    sessions = tuple(event for event in events if isinstance(event, SessionFact))
    counts = Counter(event.status for event in turns)
    last_ns = max(event.turn_completed_ns for event in turns)
    assert datetime.fromisoformat(STARTED_AT) + timedelta(
        microseconds=(last_ns - MONOTONIC_NS) // 1000
    ) == datetime.fromisoformat(FINISHED_AT)
    provenance = {
        "kind": "synthetic-browser-fixture",
        "generator": "benchmarks.workbench_fixture",
        "version": 1,
        "seed": SEED,
        "run_id": RUN_ID,
        "trial_id": TRIAL_ID,
        "turns": len(turns),
        "attempts": len(attempts),
        "turn_statuses": dict(counts),
        "started_at": STARTED_AT,
        "finished_at": FINISHED_AT,
        "reference_now": REFERENCE_NOW.isoformat(),
        "purpose": "Browser behavior only; not performance or serving qualification.",
    }
    run = Run(
        id=RUN_ID, name=RUN_ID, status="running", created_at=STARTED_AT, started_at=STARTED_AT
    )
    trial = Trial(
        id=TRIAL_ID, name="synthetic browser fixture", status="running", started_at=STARTED_AT
    )
    run.register_trial(trial)
    run.measurements.lifecycle.started_ns = trial.measurements.lifecycle.started_ns = MONOTONIC_NS
    token = CancellationToken()
    async with AsyncExitStack() as stack:
        saver = await SaverRuntime.create(
            SQLiteSaver({"path": str(path)}), run, SaverContext(directory, token)
        )
        stack.push_async_callback(saver.close)
        metrics = await MetricsRuntime.create(
            StandardMetrics({}),
            MetricsContext(token, SEED),
            publish_results=saver.write_results,
            wait_for_results=saver.wait_for_headroom,
        )
        stack.push_async_callback(metrics.close)
        collector = await metrics.open_trial(trial)
        await saver.write_trial(trial)
        await saver.flush()
        for offset in range(0, len(events), 100):
            await collector.wait_for_headroom()
            batch = events[offset : offset + 100]
            for event in batch:
                if isinstance(event, Session):
                    await saver.write_session(event)
            metrics.writer.submit_many(
                tuple(event for event in batch if not isinstance(event, Session))
            )
        trial.session_count = len(sessions)
        trial.turn_count = len(turns)
        trial.succeeded_turns = counts["succeeded"]
        trial.failed_turns = counts["failed"]
        trial.cancelled_turns = counts["cancelled"]
        trial.failed_sessions = sum(event.status == "failed" for event in sessions)
        trial.cancelled_sessions = sum(event.status == "cancelled" for event in sessions)
        trial.status = "failed"
        trial.error = "synthetic fixture includes failed requests"
        trial.finished_at = FINISHED_AT
        trial.measurements.lifecycle.completed_ns = last_ns
        fact = TrialFact(
            TRIAL_ID,
            trial.status,
            LoadProfile("closed_loop", target_concurrency=1000),
            ResourceLimits(1000, 1000, 1000),
            None,
            RepetitionPlan(),
            TrialSchedulingFact(
                offered_sessions=len(sessions),
                admitted_sessions=len(sessions),
                completed_sessions=len(sessions),
                offered_attempts=len(attempts),
                admitted_attempts=len(attempts),
                completed_attempts=len(attempts),
                offering_started_ns=MONOTONIC_NS,
                request_offering_finished_ns=MONOTONIC_NS + REQUEST_COUNT * 200_000,
                session_offering_finished_ns=MONOTONIC_NS + REQUEST_COUNT * 200_000,
                demand_exhausted=True,
            ),
            execution_status=trial.status,
        )
        try:
            report = await collector.finalize(trial, fact)
            await saver.write_metric_points((*report.points, *report.groups))
            await saver.write_trial(trial, replace(fact, validity=report.validity))
        finally:
            await collector.close()
        run.observe_trial(trial)
        run.status, run.error = trial.status, trial.error
        run.finished_at = FINISHED_AT
        run.measurements.lifecycle.completed_ns = last_ns
        await saver.write_metric_points(await metrics.finalize(run))
        await saver.write_run_measurement("browser_fixture", provenance)
        # Synthetic lifecycle facts exercise the real stages endpoint and UI.
        # These fixed intervals are not measured stage-performance evidence.
        stages = {}
        for stage, plugin, begin_ms, finish_ms, status in (
            ("loader", "local", 0, 20, "completed"),
            ("normalization", "openai", 5, 30, "completed"),
            ("selector", "all", 20, 40, "completed"),
            ("executor", "openai_chat", 40, 200, "failed"),
            ("scheduler", "closed_loop", 40, 205, "completed"),
            ("metrics", "standard", 0, 208, "completed"),
            ("saver", "sqlite", 0, 211, "completed"),
            ("exporter", "html", 211, 212, "completed"),
        ):
            origin = datetime.fromisoformat(STARTED_AT)
            stages[stage] = {
                "plugin": plugin,
                "status": status,
                "started_at": (origin + timedelta(milliseconds=begin_ms)).isoformat(),
                "completed_at": (origin + timedelta(milliseconds=finish_ms)).isoformat(),
                "duration_s": (finish_ms - begin_ms) / 1000,
                "started_ns": MONOTONIC_NS + begin_ms * 1_000_000,
                "completed_ns": MONOTONIC_NS + finish_ms * 1_000_000,
            }
        await saver.write_run_measurement("stages", stages)
        observation_settings = {"enabled": False, "trace_mode": "benchmark", "targets": {}}
        await saver.write_run_measurement("observation_mode", observation_settings)
        await saver.write_run_measurement(
            "observation",
            {
                "clock": {
                    "monotonic_ns": MONOTONIC_NS,
                    "unix_ns": int(datetime.fromisoformat(STARTED_AT).timestamp()) * 1_000_000_000,
                    "uncertainty_ns": 0,
                },
                "settings": observation_settings,
            },
        )
        await saver.finalize(run)

    # Read the finished artifact using the same public Reader used by Workbench.
    def fingerprint():
        reader = SQLiteSaver.open_reader(str(path))
        records = tuple(reader.iter_summary_records(RUN_ID))
        requests = reader.request_page(RUN_ID, limit=1000)
        attempt_rows = reader.request_page(RUN_ID, scope="attempt", limit=1000)
        encoded = json.dumps(
            plain((records, requests, attempt_rows)), sort_keys=True, separators=(",", ":")
        )
        return sha256(encoded.encode()).hexdigest()

    manifest = {**provenance, "formal_results_sha256": await asyncio.to_thread(fingerprint)}
    (root / "browser-fixture.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return manifest
