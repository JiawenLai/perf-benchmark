"""Every catalog metric has a configurable formal Results API query path."""

import asyncio
import json
from dataclasses import replace
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from perf_benchmark.app.results import create_app
from perf_benchmark.core.models import Trial
from perf_benchmark.pipeline.contracts.facts import (
    LoadProfile, RampHoldPlan, RepetitionPlan, ResourceLimits, TrialFact, TrialSchedulingFact,
)
from perf_benchmark.pipeline.results.measurement import OccupancyFact
from perf_benchmark.plugins.metrics.standard.backend import StandardMetricsBackend
from perf_benchmark.plugins.metrics.standard.catalog import METRIC_CATALOG
from perf_benchmark.plugins.metrics.standard.windows import WINDOW_ORDER
from tests.metrics.test_groups import fact as turn_fact
from tests.observation.test_results_service import BASE, MONO, iso, store as store


def test_overview_has_catalog_independent_formal_table():
    dashboard = json.loads((Path(__file__).parents[2] / "deploy/observation/overview.json").read_text())
    def panels(items):
        for item in items:
            yield item
            yield from panels(item.get("panels", ()))

    all_panels = tuple(panels(dashboard["panels"]))
    assert len({panel["id"] for panel in all_panels}) == len(all_panels)
    table = next(panel for panel in all_panels if panel.get("title") == "指标目录结果 · 数值、单位与可用性")
    target, = table["targets"]
    assert target["url"].endswith("/api/runs/${run:percentencode}/metrics")
    assert {p["key"]: p["value"] for p in target["url_options"]["params"]} == {
        "window": "${result_window:raw}"}
    assert {column["selector"] for column in target["columns"]} >= {
        "scope", "scope_id", "metric", "statistic", "value", "unit", "availability", "reason", "source", "state"}
    assert METRIC_CATALOG  # The table contains no fixed metric whitelist.


def test_overview_quality_tables_use_distinct_formal_routes_and_bounded_details():
    dashboard = json.loads((Path(__file__).parents[2] / "deploy/observation/overview.json").read_text())
    panels = {panel["id"]: panel for panel in dashboard["panels"]}
    assert panels[194]["type"] == "row"
    summary = panels[195]["targets"][0]
    details = panels[196]["targets"][0]
    assert summary["url"].endswith("/response-quality")
    assert details["url"].endswith("/response-quality-details")
    assert {column["selector"] for column in summary["columns"]} >= {
        "expected_count", "recorded_count", "complete_count", "pass_count", "fail_count",
        "inconclusive_count", "not_applicable_count", "error_count", "missing_count",
        "unmatched_count", "reason_counts"}
    assert {column["selector"] for column in details["columns"]} >= {
        "attempt_no", "checker_id", "status", "complete", "matched", "reason_codes"}
    assert {item["key"]: item["value"] for item in details["url_options"]["params"]} == {
        "trial": "${trial:raw}", "page_size": "1000"}
    phase = panels[197]["targets"][0]
    assert phase["url"].endswith("/response-quality")
    assert phase["root_selector"] == "$"
    assert {column["selector"] for column in phase["columns"]} >= {
        "enabled", "phase", "quality_state.pending", "quality_state.errors"}


def test_access_table_tracks_catalog_statistics_and_units():
    document = (Path(__file__).parents[2] / "docs/grafana-metric-access.md").read_text()
    entries = {}
    for line in document.splitlines():
        if not line.startswith("| `"):
            continue
        cells = [cell.strip().strip("`") for cell in line.split("|")[1:-1]]
        entries[cells[0]] = (cells[1], cells[2])
    assert entries == {
        name: (", ".join(definition.statistics), definition.unit)
        for name, definition in METRIC_CATALOG.items()
    }


def _trial_reports(complete, unobserved):
    second = 1_000_000_000
    backend = StandardMetricsBackend({"steady": {"min_ratio": .95, "min_duration_s": 2.}}, seed=0)
    backend.open()
    try:
        turns = []
        for index, offset in enumerate((0, 7, 16, 22, 31, 42)):
            start = MONO + offset * second
            turns.append(replace(
                turn_fact(f"matrix-{index}", start=start, cached=2),
                trial_id=complete.id, offered_ns=start, admitted_ns=start, first_ns=start + second // 10,
                last_ns=start + second // 2, response_completed_ns=start + second,
            ))
        backend.consume((*turns, OccupancyFact(complete.id, "in_flight", MONO, 1),
                         OccupancyFact(complete.id, "in_flight", MONO + 43 * second, 0)))
        fixed_load = LoadProfile("fixture", target_concurrency=1, max_concurrency=1, load=RampHoldPlan(5, 35))
        complete_scheduling = TrialSchedulingFact(
            offering_started_ns=MONO, offering_stopped_ns=MONO + 40 * second, load_completed=True,
        )
        return (
            backend.finalize_trial(TrialFact(complete.id, "succeeded", fixed_load, ResourceLimits(1, 1, 1),
                                             None, RepetitionPlan(), complete_scheduling)),
            backend.finalize_trial(TrialFact(unobserved.id, "cancelled", LoadProfile("fixture"),
                                             ResourceLimits(1, 1, 1), None, RepetitionPlan(), TrialSchedulingFact())),
        )
    finally:
        backend.close()


async def test_formal_metric_matrix_preserves_every_catalog_statistic_and_window_state(store):
    root, _, sink, run, complete = store
    unobserved = Trial(id=f"{run.id}:unobserved", run_id=run.id, ordinal=1, status="running")
    await sink.write_trial(unobserved)
    await sink.flush()
    expected_keys = {(name, statistic) for name, definition in METRIC_CATALOG.items()
                     for statistic in definition.statistics}

    async with TestClient(TestServer(create_app(root))) as client:
        async def read(operation, trial, **params):
            response = await client.get(f"/api/runs/{run.id}/{operation}", params={"trial": trial.id, **params})
            assert response.status == 200, await response.text()
            return await response.json()

        assert (await read("windows", unobserved))["items"] == []
        for window in WINDOW_ORDER:
            waiting = await read("metrics", unobserved, window=window)
            assert waiting["state"] == "in_progress" and waiting["items"] == []
            waiting_table = await read("statistics", unobserved, window=window)
            assert waiting_table["summary"][0]["data_state"] == "not_recorded"

        reports = await asyncio.to_thread(_trial_reports, complete, unobserved)
        complete.status = "succeeded"
        unobserved.status = "cancelled"
        for trial, report in zip((complete, unobserved), reports, strict=True):
            trial.measurements.metric_windows = report.windows
            await sink.write_trial(trial)
            await sink.write_metric_points(report.points)
        assert (await read("metrics", complete, window="overall"))["state"] == "in_progress"
        run.status = "succeeded"
        run.finished_at = iso(BASE + 44_000)
        await sink.finalize(run)

        for trial, report in zip((complete, unobserved), reports, strict=True):
            windows = {row["window"]: row for row in (await read("windows", trial))["items"]}
            assert set(windows) == set(WINDOW_ORDER)
            for window in WINDOW_ORDER:
                expected = {(p.metric, p.statistic): p for p in report.points if p.window == window}
                assert set(expected) == expected_keys
                data = await read("metrics", trial, window=window)
                assert data["state"] == "final" and data["summary"][0]["label"] == "最终结果"
                rows = {(row["metric"], row["statistic"]): row for row in data["items"]}
                assert len(data["items"]) == len(rows) == len(expected)
                assert set(rows) == set(expected)
                for key, point in expected.items():
                    assert rows[key] == {
                        "scope": "trial", "scope_id": trial.id, "name": trial.name, "state": "final",
                        "metric": point.metric, "statistic": point.statistic, "value": point.value,
                        "unit": point.unit, "availability": point.availability, "reason": point.unavailable_reason,
                        "source": point.source, "formula_version": point.formula_version,
                    }
                if trial is complete:
                    assert windows[window]["availability"] == "available"
                    assert rows["ttft", "p99"]["value"] == .1
                    assert rows["workload_completion_per_gpu", "value"]["reason"] == "gpu_count_not_configured"
                else:
                    reason = "load_not_configured" if window == "hold" else "measurement_window_unavailable"
                    assert windows[window]["unavailable_reason"] == reason
                    assert all(row["availability"] == "unavailable" and row["reason"] == reason
                               and row["value"] is None for row in rows.values())
