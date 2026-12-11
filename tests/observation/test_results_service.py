"""Real SQLite/WAL and HTTP tests; fixture values are not model benchmark evidence."""
from perf_benchmark.pipeline.contracts.results import ScalarMetricRecord
from perf_benchmark.pipeline.contracts import RampHoldPlan
from tests.result_records import frozen_record

from perf_benchmark.pipeline.results.saver import SaverRuntime

import asyncio
from datetime import datetime, timezone
import shutil
import sqlite3
from threading import Event, get_ident

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest

from perf_benchmark.app.results import Catalog, ResultsService, create_app, unix_ms
from perf_benchmark.core.models import (
    LifecycleMeasurements, RequestMeasurements, Run, Session, Trial, TurnMeasurements,
)
from perf_benchmark.pipeline.contracts.results import (
    AttemptResultRecord, ComputedResultBatch, TurnResultRecord, GroupedMetricRecord, MetricPoint,
)
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, SQLiteSaver
from perf_benchmark.pipeline.contracts.response_quality import QualityIdentity, ResponseQualityFact


BASE = unix_ms("2020-01-01T23:59:58+00:00")
MONO = 100_000_000_000


def iso(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat()


@pytest.fixture
async def store(tmp_path, stage_context, monkeypatch, request):
    from perf_benchmark.plugins.saver.sqlite import archive
    monkeypatch.setattr(archive, 'utc_now', lambda: datetime.fromtimestamp((BASE + 600000) / 1000, timezone.utc))
    root = tmp_path / "results"
    root.mkdir()
    managed = getattr(request, "param", False)
    run_id = "run-" + "1" * 32 if managed else "run-test"
    run = Run(id=run_id, name="Fixture <script> · 中文", status="running",
              created_at=iso(BASE), preparing_at=iso(BASE), started_at=iso(BASE))
    path = root / "runs" / run_id / "results.sqlite" if managed else root / "test.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    sink = await SaverRuntime.create(SQLiteSaver({"path": str(path)}), run, stage_context("saver", run=run))
    trial = Trial(id=f"{run_id}:trial-1", name="C2", run_id=run.id, status="running", started_at=iso(BASE))
    session = Session(id="session", trial_id=trial.id, turns=[])
    await sink.write_trial(trial)
    await sink.write_session(session)
    await sink.write_run_measurement("observation", {
        "clock": {"monotonic_ns": MONO, "unix_ns": BASE * 1_000_000, "uncertainty_ns": 7},
        "settings": {"enabled": True, "trace_mode": "benchmark", "targets": {
            "engines": [{"address": "shared:8000", "service_name": "inference", "engine": "vllm"}], "gpu": [],
        }},
    })
    turns = []
    for i in range(121):
        start = MONO + i * 2_000_000_000
        end = start + (10_000_000_000 if i == 0 else 1_000_000_000)
        status = "cancelled" if i % 3 == 1 else "failed" if i % 3 == 2 else "succeeded"
        request = RequestMeasurements(attempts=2 if i == 0 else 1, admitted_ns=start, started_ns=start,
                                      result_ready_ns=end, response_completed_ns=end)
        turns.append(frozen_record(TurnResultRecord,
            id=f"turn-{i:03}", session_id=session.id, ordinal=i, status=status, started_at=iso(BASE + i * 2000),
            finished_at=iso(BASE + (end - MONO) // 1_000_000), error="SENSITIVE" if status != "succeeded" else None,
            estimated_input_tokens=100, reference_output_tokens=None, requested_output_tokens=20,
            usage={"prompt_tokens": 102, "completion_tokens": 20, **({"cached_tokens": 0} if i == 0 else {})},
            measurements=TurnMeasurements(LifecycleMeasurements(start, end), request, start,
                                          eligibility_started_ns=start-10, eligibility_finished_ns=start,
                                          eligibility_target_ns=start-5, dependency_ready_ns=start-2),
            metrics={
                "ttft": ScalarMetricRecord("s", "available", None, "transport", {"value": .123}),
                "tpot": ScalarMetricRecord("ms", "available", None, "protocol_output_event+server_usage", {"value": 12.5}),
                "input_tokens": ScalarMetricRecord("tokens", "available", None, "server_usage", {"value": 102}),
                "output_tokens": ScalarMetricRecord("tokens", "available", None, "server_usage", {"value": 20}),
                "itl": ScalarMetricRecord("ms", "unavailable", "insufficient_output_events", None, {"am": None}),
            },
            metadata={"private": "SENSITIVE", "source_order": i // 2,
                      "source_session_id": f"dataset-session-{i // 2}", "source_turn_id": str(i % 2)},
        ))
    attempts = tuple(frozen_record(AttemptResultRecord,
        "turn-000", session.id, attempt, "failed" if attempt == 1 else "succeeded", None, None,
        RequestMeasurements(attempts=attempt, admitted_ns=MONO + attempt, started_ns=MONO + attempt,
                            result_ready_ns=MONO + attempt + 1_000_000_000),
        {}, {}, None, None, None, None, {},
    ) for attempt in (1, 2))
    sink.write_results(ComputedResultBatch(turns=tuple(turns), attempts=attempts))
    await sink.write_metric_points((
        MetricPoint("trial", trial.id, "overall", "ttft", "p99", .987, "s", "fixture", "available", None, "transport"),
        MetricPoint("trial", trial.id, "overall", "ttft", "n", 121, "samples", "fixture", "available", None, "transport"),
        GroupedMetricRecord(trial.id, "overall", (("input_tokens", "0-255"),), "ttft", "s", "fixture", 41, 41, 41, {"p99": .765}, {}),
    ))
    await sink.flush()
    try:
        yield root, path, sink, run, trial
    finally:
        await sink.close()


async def test_scene_overall_uses_committed_turns_until_formal_metrics_exist(store):
    root, _, sink, run, _ = store
    trial = Trial(id=f"{run.id}:live", name="Live", run_id=run.id, status="running", started_at=iso(BASE))
    session = Session(id="live-session", trial_id=trial.id, turns=[])
    await sink.write_trial(trial)
    await sink.write_session(session)
    await sink.flush()

    async with TestClient(TestServer(create_app(root))) as client:
        url = f"/api/runs/{run.id}/metrics"
        scene = {"trial": trial.id, "window": "overall", "preview": "scene"}

        async def read(params):
            response = await client.get(url, params=params)
            assert response.status == 200
            return await response.json()

        assert (await read(scene))["items"] == []
        turns = []
        for ordinal, (status, start, end, events, values) in enumerate((
            ("succeeded", 0, 2, 2, (.11, 8, 10, 2)),
            ("succeeded", 2, 6, 4, (.14, 12, 30, 4)),
            ("failed", 6, 8, 5, (9, 90, 900, 9)),
        )):
            start_ns = MONO + start * 10**9
            end_ns = MONO + end * 10**9
            metrics = {
                name: ScalarMetricRecord(unit, "available", None, "fixture", {statistic: value})
                for (name, unit, statistic), value in zip(
                    (("ttft", "s", "value"), ("tpot", "ms", "value"),
                     ("itl", "ms", "am"), ("e2e", "s", "value")), values,
                )
            }
            turns.append(frozen_record(TurnResultRecord,
                id=f"live-turn-{ordinal}", session_id=session.id, ordinal=ordinal, status=status,
                started_at=iso(BASE + start * 1000), finished_at=iso(BASE + end * 1000), error=None,
                estimated_input_tokens=None, reference_output_tokens=None, requested_output_tokens=None,
                usage={}, measurements=TurnMeasurements(
                    LifecycleMeasurements(start_ns, end_ns),
                    RequestMeasurements(started_ns=start_ns, response_completed_ns=end_ns,
                                        output_event_count=events, response_mode="stream"), start_ns,
                ), metrics=metrics, metadata={},
            ))
        sink.write_results(ComputedResultBatch(turns=tuple(turns)))
        await sink.flush()

        preview = await read(scene)
        assert preview["preview"] is True
        assert all(row["scope_id"] == trial.id for row in preview["items"])
        assert {(row["metric"], row["statistic"]): row["value"] for row in preview["items"]} == {
            ("ttft", "p90"): .14, ("tpot", "am"): 10, ("itl", "am"): 25,
            ("e2e", "am"): 3, ("workload_rps", "value"): .25,
        }
        assert (await read({"trial": trial.id, "window": "overall"}))["items"] == []
        assert (await read({**scene, "window": "last30s"}))["items"] == []

        await sink.write_metric_points((
            MetricPoint("trial", trial.id, "overall", "ttft", "p90", .25, "s",
                        "fixture", "available", None, "transport"),
        ))
        assert (await read(scene))["items"] == preview["items"]
        await sink.write_metric_points(tuple(
            MetricPoint("trial", trial.id, "overall", name, statistic, value, unit,
                        "fixture", "available", None, "transport")
            for name, statistic, value, unit in (
                ("tpot", "am", 11, "ms"), ("itl", "am", 26, "ms"),
                ("e2e", "am", 4, "s"), ("workload_rps", "value", .2, "req/s"),
            )
        ))
        final = await read(scene)
        assert final.get("preview") is not True
        assert {row["metric"]: row["value"] for row in final["items"]} == {
            "ttft": .25, "tpot": 11, "itl": 26, "e2e": 4, "workload_rps": .2,
        }


async def test_http_run_catalog_paging_interval_overlap_and_attempt_separation(store):
    root, _, _, run, trial = store
    async with TestClient(TestServer(create_app(root))) as client:
        response = await client.get("/api/runs?search=中文&status=running")
        assert response.status == 200
        catalog = await response.json()
        assert catalog["total"] == 1
        assert f"from={BASE}" in catalog["items"][0]["run_url"]
        assert "to=now" in catalog["items"][0]["run_url"]
        first = await (await client.get(f"/api/runs/{run.id}/requests")).json()
        assert first["total"] == 121 and len(first["items"]) == 50
        assert first["items"][1]["request"] == "Trial 1 / Session 1 / Turn 2"
        assert first["items"][1]["source_record"] == 1
        assert first["items"][1]["source_session_id"] == "dataset-session-0"
        assert first["items"][1]["source_turn_id"] == "1"
        timing = {item["event"]: item["monotonic_ns"] for item in first["items"][0]["timing"]}
        assert timing["eligibility_started_ns"] == str(MONO-10)
        assert timing["dependency_ready_ns"] == str(MONO-2)
        last = await (await client.get(f"/api/runs/{run.id}/requests?offset=100&page_size=50")).json()
        assert len(last["items"]) == 21 and last["items"][-1]["turn_id"] == "turn-120"
        assert last["pagination"] == [{"total": 121, "offset": 100, "page_size": 50}]
        assert "navigation" not in last
        filtered = await (await client.get(f"/api/runs/{run.id}/requests?status=cancelled&offset=10&page_size=10")).json()
        assert filtered["total"] == 40 and len(filtered["items"]) == 10
        assert filtered["items"][0]["turn_id"] == "turn-031"
        empty = await (await client.get(f"/api/runs/{run.id}/requests?offset=1000")).json()
        assert empty["items"] == [] and empty["pagination"][0]["total"] == 121
        overlap = await (await client.get(f"/api/runs/{run.id}/requests?from={BASE+2000}&to={BASE+4000}")).json()
        assert [row["turn_id"] for row in overlap["items"]] == ["turn-000", "turn-001", "turn-002"]
        assert overlap["items"][0]["start_ms"] == BASE
        assert "SENSITIVE" not in str(overlap)
        cancelled = await (await client.get(f"/api/runs/{run.id}/requests?status=cancelled")).json()
        assert cancelled["total"] == 40
        assert all(row["status"] == "cancelled" for row in cancelled["items"])
        attempts = await (await client.get(f"/api/runs/{run.id}/attempts?turn_id=turn-000")).json()
        assert [row["attempt"] for row in attempts["items"]] == [1, 2]
        assert attempts["total"] == 2
        second = await (await client.get(f"/api/runs/{run.id}/attempts?turn_id=turn-000&offset=1&page_size=1")).json()
        assert [row["attempt"] for row in second["items"]] == [2]
        assert second["pagination"] == [{"total": 2, "offset": 1, "page_size": 1}]
        assert (await client.get(f"/api/runs/{run.id}/requests?trial=other")).status == 404
        assert (await client.get(f"/api/runs/{run.id}/turn?turn_id=missing")).status == 404
        for bounds in ("offset=-1", "page_size=0", "page_size=1001"):
            assert (await client.get(f"/api/runs/{run.id}/requests?{bounds}")).status == 400
        assert (await client.get(f"/api/runs/{run.id}/requests?page_size=1000")).status == 200
        assert (await client.get(f"/api/runs/{run.id}/requests?from=10&to=9")).status == 400
        assert (await client.get(f"/api/runs/{run.id}/requests?from=bad")).status == 400
        assert (await client.post(f"/api/runs/{run.id}", json={"status": "failed"})).status == 405
        assert (await client.get("/api/runs/not-a-path")).status == 404
        trials = await (await client.get(f"/api/runs/{run.id}/trials")).json()
        assert trials["items"][0]["trial_id"] == trial.id
        assert all(trials["items"][0][key] is None for key in (
            "load_profile", "resource_limits", "comparison", "repetition", "validity", "execution_status",
        ))


async def test_response_quality_routes_keep_disabled_pending_and_partial_facts_distinct(store):
    root, _, sink, run, trial = store
    base = f"/api/runs/{run.id}"
    async with TestClient(TestServer(create_app(root))) as client:
        disabled = await (await client.get(base + "/response-quality")).json()
        assert disabled == {"enabled": False, "phase": "disabled", "quality_state": {}, "items": [],
                            "committed_only": True}
        assert (await (await client.get(base)).json())["items"][0]["response_quality_enabled"] is False
        await sink.write_run_measurement("response_quality", {"enabled": True, "checkers": [
            {"checker_id": name, "checker_version": "v1", "config_fingerprint": "a" * 64}
            for name in ("rules", "judge")]})
        await sink.write_run_measurement("response_quality_state", {"phase": "collecting", "pending": 2,
                                                                  "errors": 1})
        await sink.flush()
        pending = await (await client.get(base + "/response-quality")).json()
        assert pending["enabled"] is True and pending["phase"] == "collecting"
        assert pending["quality_state"]["pending"] == 2
        assert [(row["expected_count"], row["recorded_count"], row["missing_count"])
                for row in pending["items"]] == [(2, 0, 2), (2, 0, 2)]
        def fact(checker, attempt_no, status, reason, checked):
            return ResponseQualityFact(QualityIdentity(run.id, trial.id, "session", "turn-000", attempt_no),
                checker, "v1", "a" * 64, status, False, 10, checked, (reason,), 1, 2)
        for value in (fact("rules", 1, "inconclusive", "partial_response", 5),
                      fact("rules", 2, "not_applicable", "no_text", 0),
                      fact("judge", 1, "error", "judge_timeout", 0)):
            await asyncio.wrap_future(sink.write_quality(value))
        summary = await (await client.get(base + "/response-quality?trial=" + trial.id)).json()
        rows = {row["checker_id"]: row for row in summary["items"]}
        assert (rows["rules"]["expected_count"], rows["rules"]["recorded_count"],
                rows["rules"]["inconclusive_count"], rows["rules"]["not_applicable_count"],
                rows["rules"]["complete_count"]) == (2, 2, 1, 1, 0)
        assert (rows["judge"]["error_count"], rows["judge"]["missing_count"]) == (1, 1)
        assert isinstance(rows["rules"]["input_chars"], int)
        details = await (await client.get(base + "/response-quality-details?turn_id=turn-000&page_size=2")).json()
        assert details["total"] == 3 and len(details["items"]) == 2
        assert details["pagination"] == [{"total": 3, "offset": 0, "page_size": 2}]
        assert all(item["matched"] is True for item in details["items"])
        selected = await (await client.get(base + "/response-quality-details?status=error&checker_id=judge")).json()
        assert selected["total"] == 1 and selected["items"][0]["reason_codes"] == ["judge_timeout"]
        for invalid in ("attempt_no=0", "page_size=1001", "status=passed", "extra=1"):
            assert (await client.get(base + "/response-quality-details?" + invalid)).status == 400
        assert (await client.get(base + "/response-quality?trial=absent")).status == 404


@pytest.mark.parametrize("store", [True], indirect=True)
@pytest.mark.parametrize("status", ["cancelled", "failed"])
async def test_stopped_task_lists_committed_turn_outcomes_without_final_run_record(store, monkeypatch, status):
    from perf_benchmark.app.results.service import ResultsService
    from perf_benchmark.app.task_records import write_record
    from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader

    root, path, sink, run, _ = store
    await sink.close()
    write_record(path.parent, {"id": run.id, "name": run.name, "status": status,
                               "submitted_at": iso(BASE), "finished_at": iso(BASE + 600000)})
    reads = []
    run_record = SQLiteResultReader.run_record

    def observe(reader, run_id, *, include_committed_counts=False):
        if include_committed_counts:
            reads.append(run_id)
        return run_record(reader, run_id, include_committed_counts=include_committed_counts)

    monkeypatch.setattr(SQLiteResultReader, "run_record", observe)
    service = ResultsService(root)
    listing = await service.read(lambda: service.catalog.runs({"group": "history"}))
    await service.read(lambda: service.catalog.refresh(force=True))
    detail = await service.read(lambda: service.query(run.id, "run", {}))
    for result in (listing, detail):
        row, = result["items"]
        assert row["status"] == status
        assert row["partial_turn_counts"] is True
        assert (row["succeeded_turns"], row["failed_turns"], row["cancelled_turns"]) == (41, 40, 40)
    assert reads == [run.id]


async def test_run_catalog_groups_and_page_size_are_explicit_and_bounded(store):
    root, _, _, _, _ = store
    async with TestClient(TestServer(create_app(root))) as client:
        active = await (await client.get("/api/runs?group=active&page_size=6")).json()
        assert active["total"] == 1
        assert active["counts"] == {"active": 1, "history": 0, "total": 1}
        assert active["items"][0]["succeeded_turns"] is None
        history = await (await client.get("/api/runs?group=history")).json()
        assert history["items"] == [] and history["total"] == 0
        assert history["counts"] == active["counts"]
        empty = await (await client.get("/api/runs?group=active&search=missing")).json()
        assert empty["total"] == 0 and empty["counts"] == active["counts"]
        for query in ("group=unknown", "page_size=0", "page_size=51", "page_size=bad"):
            assert (await client.get(f"/api/runs?{query}")).status == 400


def test_run_catalog_groups_keep_paging_counts_and_statuses_independent(tmp_path, monkeypatch):
    catalog = Catalog(tmp_path)
    monkeypatch.setattr(catalog, "refresh", lambda: None)
    catalog.rows = tuple(
        {"id": f"run-{i}", "name": "same", "start_ms": i,
         "status": ("created", "preparing", "running", "succeeded", "failed", "cancelled")[i % 6]}
        for i in range(120)
    )
    active = catalog.runs({"group": "active", "page_size": "6", "page": "2"})
    assert active["total"] == 60 and len(active["items"]) == 6
    assert [row["id"] for row in active["items"]] == [f"run-{i}" for i in (104, 103, 102, 98, 97, 96)]
    assert active["counts"] == {"active": 60, "history": 60, "total": 120}
    history = catalog.runs({"group": "history", "status": "failed"})
    assert history["total"] == 20 and all(row["status"] == "failed" for row in history["items"])
    assert history["counts"] == active["counts"]
    assert len(catalog.runs({})["items"]) == 50
    assert catalog.runs({})["items"][0]["id"] == "run-119"


async def test_request_cards_receive_persisted_metrics_and_usage_in_one_page(store, monkeypatch):
    root, _, _, run, _ = store
    calls = []
    original = SQLiteResultReader.request_page

    def record_page(self, *args, **kwargs):
        calls.append(kwargs)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(SQLiteResultReader, "request_page", record_page)
    async with TestClient(TestServer(create_app(root))) as client:
        response = await client.get(f"/api/runs/{run.id}/requests?page_size=6")
        assert response.status == 200
        page = await response.json()
        assert len(calls) == 1 and calls[0]["detail"] is False and calls[0]["limit"] == 6
        first, second = page["items"][:2]
        assert (first["input_tokens"], first["output_tokens"], first["cached_tokens"]) == (102, 20, 0)
        assert second["cached_tokens"] is None
        metrics = {row["metric"]: row for row in first["metrics"]}
        assert (metrics["tpot"]["value"], metrics["tpot"]["unit"]) == (12.5, "ms")
        assert metrics["input_tokens"]["source"] == metrics["output_tokens"]["source"] == "server_usage"
        assert metrics["itl"] == {
            "metric": "itl", "statistic": "am", "value": None, "unit": "ms",
            "availability": "unavailable", "reason": "insufficient_output_events",
            "source": None, "formula_version": None,
        }
        assert first["profile"] == {} and "SENSITIVE" not in str(page)
        detail = await (await client.get(f"/api/runs/{run.id}/turn?turn_id={first['turn_id']}")).json()
        assert first["metrics"] == detail["items"][0]["metrics"]


@pytest.mark.parametrize("mode", ["turn-closed-loop", "turn-open-loop"])
async def test_trials_expose_stored_load_axes_and_validity_without_reading_names(store, mode):
    from dataclasses import asdict

    from perf_benchmark.pipeline.contracts.facts import (
        ComparisonPoint, LoadProfile, RepetitionPlan, ResourceLimits, TrialFact, TrialSchedulingFact,
    )
    from perf_benchmark.pipeline.contracts.sweep import TrialValidity

    root, _, sink, run, trial = store
    closed_loop = mode == "turn-closed-loop"
    profile = (LoadProfile(mode, target_concurrency=4, max_concurrency=4)
               if closed_loop else LoadProfile(mode, target_request_rate=12.5, max_concurrency=4,
                                               load=RampHoldPlan(20, 30)))
    comparison = ComparisonPoint("load-point", "max_concurrency", 4, "requests") if closed_loop else None
    validity = TrialValidity(trial.id, "succeeded", "indeterminate", ("min_duration_s_not_configured",))
    fact = TrialFact(trial.id, "succeeded", profile, ResourceLimits(4, 8, 16), comparison,
                     RepetitionPlan(2, 3), TrialSchedulingFact(), validity=validity, execution_status="succeeded")
    trial.name = "unrelated-name-999"
    trial.status, trial.finished_at = "succeeded", iso(BASE + 600000)
    await sink.write_trial(trial, fact)
    await sink.flush()
    async with TestClient(TestServer(create_app(root))) as client:
        response = await client.get(f"/api/runs/{run.id}/trials")
        assert response.status == 200
        row = (await response.json())["items"][0]
    assert row["load_profile"] == asdict(profile)
    assert row["resource_limits"] == {"ready_capacity": 4, "max_pending_sessions": 8, "max_pending_requests": 16}
    assert row["comparison"] == (asdict(comparison) if comparison else None)
    assert row["repetition"] == {"index": 2, "expected": 3}
    assert row["validity"]["status"] == "indeterminate"
    assert row["validity"]["reasons"] == ["min_duration_s_not_configured"]
    assert row["execution_status"] == "succeeded"
    assert "parameters" not in row and "metadata" not in row


async def test_formal_points_and_groups_do_not_recompute_when_time_range_changes(store):
    root, _, _, run, _ = store
    async with TestClient(TestServer(create_app(root))) as client:
        data = await (await client.get(f"/api/runs/{run.id}/metrics?from=1&to=2")).json()
        values = {row["statistic"]: row for row in data["items"]}
        assert values["p99"]["value"] == .987 and values["p99"]["unit"] == "s"
        assert values["n"]["unit"] == "samples"
        assert all(row["scope"] == "trial" for row in data["items"])
        groups = await (await client.get(f"/api/runs/{run.id}/groups?from=1&to=2")).json()
        assert groups["items"][0]["sample_count"] == 41
        assert '.765' in groups["items"][0]["statistics"]


async def test_restart_terminal_run_retention_and_readonly_wal(store):
    root, path, sink, run, trial = store
    trial.status, trial.finished_at = "cancelled", iso(BASE + 600000)
    run.status, run.finished_at = "cancelled", iso(BASE + 600000)
    await sink.write_trial(trial)
    await sink.finalize(run)
    before = await asyncio.to_thread(path.read_bytes)
    for _ in range(2):
        service = ResultsService(root)
        data = await service.read(lambda: service.query(run.id, "run", {}))
        assert data["items"][0]["status"] == "cancelled"
        assert "to=" + str(BASE + 600000) in data["items"][0]["run_url"]
        assert (await service.read(lambda: service.query(run.id, "requests", {})))["total"] == 121
    assert before == await asyncio.to_thread(path.read_bytes)
    # An uncommitted Trial must not appear through the read-only API.
    def uncommitted():
        with sqlite3.connect(path) as db:
            db.execute("UPDATE trials SET name='not committed' WHERE trial_id=?", (trial.id,))
            assert SQLiteResultReader(path).trials(run.id)[0]["name"] == "C2"
            db.rollback()
    await asyncio.to_thread(uncommitted)


@pytest.mark.parametrize(("error", "expected"), [
    ("HTTP 401: upstream request rejected", "HTTP 401"),
    ("ValueError: unsupported or missing dataset path: /SECRET_DATASET", "数据集路径"),
    ("RuntimeError: Authorization: Bearer SECRET_TOKEN", "RuntimeError"),
    ("SECRET_BODY", "未记录可展示"),
])
async def test_failed_run_reason_from_summary_is_safe_in_list_and_detail(store, error, expected):
    from perf_benchmark.plugins.saver.sqlite import archive
    root, path, sink, run, _ = store
    run.status, run.error, run.finished_at = "failed", error, iso(BASE + 600000)
    await sink.finalize(run)
    await sink.close()
    await asyncio.to_thread(archive.cleanup, str(path) + ".archive",
                            now=datetime.fromtimestamp(BASE / 1000 + 9 * 86400, timezone.utc))
    assert not path.exists()
    async with TestClient(TestServer(create_app(root))) as client:
        listed = (await (await client.get("/api/runs?status=failed")).json())["items"][0]
        detail = (await (await client.get(f"/api/runs/{run.id}")).json())["items"][0]
        assert expected in listed["failure_reason"] == detail["failure_reason"]
        assert "SECRET" not in str([listed, detail])


async def test_catalog_rejects_duplicate_ids_ignores_external_symlinks_and_reports_invalid_files(store, tmp_path):
    root, path, sink, run, _ = store
    await sink.flush()
    def copy_database():
        with sqlite3.connect(path) as source, sqlite3.connect(root / "duplicate.db") as destination:
            source.backup(destination)
    await asyncio.to_thread(copy_database)
    (root / "invalid.db").write_text("not a result database")
    outside = tmp_path / "outside.db"
    shutil.copyfile(path, outside)
    (root / "linked.db").symlink_to(outside)
    catalog = Catalog(root)
    rows = await asyncio.to_thread(catalog.runs, {})
    assert rows["total"] == 2 and rows["duplicate_run_ids"] == [run.id]
    assert rows["errors"] == ({"file": "invalid.db", "error": "DatabaseError"},)
    with pytest.raises(web.HTTPConflict):
        await asyncio.to_thread(catalog.reader, run.id)


async def test_queries_run_off_loop_and_concurrency_is_bounded(tmp_path):
    service = ResultsService(tmp_path)
    main = get_ident()
    release = Event()
    started = []
    def slow():
        started.append(get_ident())
        release.wait(3)
        return 1
    tasks = [asyncio.create_task(service.read(slow)) for _ in range(32)]
    try:
        async with asyncio.timeout(2):
            while len(started) < 4 or service.pending < 32:
                await asyncio.sleep(.01)
        assert len(started) == 4 and main not in started
        with pytest.raises(web.HTTPServiceUnavailable):
            await service.read(slow)
    finally:
        release.set()
        await asyncio.gather(*tasks)
    assert service.pending == 0


def up_bounds(at, *series):
    return {"status": "success", "data": {"resultType": "vector", "result": [
        {"metric": {**labels, "perf_benchmark_projection": f"up:{projection}"}, "value": [at, value]}
        for labels, bounds in series
        for projection, value in zip(("min", "max"), bounds, strict=True)
    ]}}


async def test_external_coverage_missing_and_failed_are_distinct(store, monkeypatch):
    root, _, _, run, _ = store
    import perf_benchmark.app.results.observation as module
    monkeypatch.setattr(module, "time", lambda: BASE / 1000 + 300)
    async def prom(request):
        query = request.query["query"]
        assert 'benchmark_run_id="run-test"' in query and 'observer_replay="0"' in query
        assert query.count("[10001ms]") == 2
        at = float(request.query["time"])
        assert at == (BASE + 10000) / 1000
        labels = {"job": "inference", "instance": "shared:8000", "benchmark_run_id": run.id, "observer_replay": "0"}
        return web.json_response(up_bounds(
            at, (labels, ("0", "0")),
            ({**labels, "benchmark_run_id": "other-run"}, ("1", "1")),
            ({**labels, "observer_replay": "1"}, ("1", "1")),
        ))
    backend = web.Application()
    backend.router.add_get("/api/v1/query", prom)
    async with TestServer(backend) as server, TestClient(TestServer(create_app(root, prometheus_url=str(server.make_url(""))))) as client:
        data = await (await client.get(f"/api/runs/{run.id}/coverage?from={BASE}&to={BASE+10000}")).json()
        states = {row["source"]: row["state"] for row in data["items"]}
        assert states == {"客户端": "无样本", "推理服务": "采集失败", "DCGM": "未配置", "请求 Trace": "Benchmark：仅正式结果"}
        old = await (await client.get(f"/api/runs/{run.id}/coverage?from=0&to=100")).json()
        assert old["items"][1]["state"] == "超出 7 天诊断保留期"


async def test_targets_lists_shared_gpu_by_id_alongside_existing_endpoints(store):
    root, _, sink, run, _ = store
    engine = {"address": "engine:8000", "service_name": "mock-engine"}
    await sink.write_run_measurement("observation", {
        "settings": {"targets": {"shared_gpu": ["lab.dcgm"], "engines": [engine]}},
    })
    await sink.flush()
    async with TestClient(TestServer(create_app(root))) as client:
        response = await client.get(f"/api/runs/{run.id}/targets")
        assert response.status == 200
        assert (await response.json())["items"] == [
            {"kind": "engines", **engine},
            {"kind": "gpu", "scope": "shared_device", "gpu_target_id": "lab.dcgm"},
        ]
        detail = await (await client.get(f"/api/runs/{run.id}")).json()
        assert set(detail["items"][0]["monitoring_target_kinds"]) == {"engines", "shared_gpu"}


@pytest.mark.parametrize(("scenario", "expected", "observed"), [
    ("warm_only", "无样本", 0),
    ("subsecond_healthy", "采集正常", 1),
    ("single_instant", "采集正常", 1),
    ("failure_in_window", "采集失败", 1),
    ("mixed_in_window", "部分采集失败", 1),
    ("missing_bound_target", "部分目标无样本", 1),
    ("failure_with_missing", "采集失败", 1),
    ("instance_conflict", "设备来源不完整或冲突", 1),
    ("missing_instance", "设备来源不完整或冲突", 0),
    ("missing_bound", "无可用数据：诊断后端不可达或响应无效", 0),
    ("invalid_bound", "无可用数据：诊断后端不可达或响应无效", 0),
    ("incomplete_backend_result", "无可用数据：诊断后端不可达或响应无效", 0),
    ("unreachable", "无可用数据：诊断后端不可达或响应无效", 0),
    ("expired_run", "超出 7 天诊断保留期", 0),
])
async def test_external_coverage_shared_gpu_uses_source_window_and_independent_error(
    store, monkeypatch, scenario, expected, observed,
):
    import perf_benchmark.app.results.observation as module
    root, _, sink, run, _ = store
    target_ids = ["lab.dcgm"]
    if scenario in {"warm_only", "missing_bound_target", "failure_with_missing", "instance_conflict"}:
        target_ids.append("not-yet-up")
    await sink.write_run_measurement("observation", {
        "settings": {"enabled": True, "targets": {"shared_gpu": target_ids, "engines": [{}]}},
    })
    await sink.flush()
    end = BASE + {"subsecond_healthy": 900, "single_instant": 0, "mixed_in_window": 1_200_000}.get(scenario, 10_000)
    now = end / 1000 + 300
    if scenario == "expired_run":
        run.status, run.finished_at = "succeeded", iso(end)
        await sink.finalize(run)
        end += 8 * 86400000
        now = end / 1000
    monkeypatch.setattr(module, "time", lambda: now)
    queries = []

    async def prom(request):
        query = request.query["query"]
        queries.append(query)
        if 'job="gpu-shared"' not in query:
            return web.json_response(up_bounds(float(request.query["time"]), (
                {"job": "inference", "instance": "engine:8000", "benchmark_run_id": run.id, "observer_replay": "0"},
                ("1", "1"),
            )))
        if scenario == "unreachable":
            raise web.HTTPServiceUnavailable()
        assert request.path == "/api/v1/query"
        assert float(request.query["time"]) == end / 1000
        assert query.count(f"[{end - BASE + 1}ms]") == 2
        sources = [("labXdcgm", "outside:9400", ("1", "1"))]
        if scenario != "warm_only":
            bounds = {
                "mixed_in_window": ("0", "1"),
                "failure_in_window": ("0", "0"),
                "failure_with_missing": ("0", "0"),
                "invalid_bound": ("0", "2"),
            }.get(scenario, ("1", "1"))
            sources.append(("lab.dcgm", "" if scenario == "missing_instance" else "gpu:9400", bounds))
        if scenario == "instance_conflict":
            sources.extend([("lab.dcgm", "moved:9400", ("1", "1")), ("not-yet-up", "healthy:9400", ("1", "1"))])
        rows = [
            {"metric": {"job": "gpu-shared", "gpu_target_id": target, "instance": instance,
                        "perf_benchmark_projection": f"up:{bound}"},
             "value": [end / 1000, value]}
            for target, instance, bounds in sources
            for bound, value in zip(("min", "max"), bounds, strict=True)
            if scenario != "missing_bound" or bound != "max"
        ]
        payload = {"status": "success", "data": {"resultType": "vector", "result": rows}}
        if scenario == "incomplete_backend_result":
            payload["warnings"] = ["partial response"]
        return web.json_response(payload)

    backend = web.Application()
    backend.router.add_get("/api/v1/query", prom)
    async with TestServer(backend) as server, TestClient(TestServer(create_app(
        root, prometheus_url=str(server.make_url("")),
    ))) as client:
        response = await client.get(f"/api/runs/{run.id}/coverage", params={"from": BASE, "to": end})
        assert response.status == 200
        items = {row["source"]: row for row in (await response.json())["items"]}
        assert items["推理服务"]["state"] == "采集正常"
        assert items["DCGM"] == {"source": "DCGM", "scope": "shared_device",
                                 "state": expected, "observed_targets": observed}
        shared_queries = [query for query in queries if 'job="gpu-shared"' in query]
        if scenario == "expired_run":
            assert len(queries) == 1 and not shared_queries
        else:
            assert len(queries) == 2
            shared_query, = shared_queries
            assert all(token in shared_query for token in ("gpu_target_id=~", "min_over_time(up{", "max_over_time(up{"))
            assert "benchmark_run_id" not in shared_query


@pytest.mark.parametrize("age_days", [2, 6, 8])
async def test_diagnostic_and_formal_detail_retention_keep_days_two_to_seven(store, monkeypatch, age_days):
    root, _, sink, run, trial = store
    import perf_benchmark.app.results.observation as observation
    import perf_benchmark.app.results.projections as projections
    finished = BASE + 600000
    now = finished / 1000 + age_days * 86400
    monkeypatch.setattr(observation, "time", lambda: now)
    monkeypatch.setattr(projections, "time", lambda: now)
    from perf_benchmark.plugins.saver.sqlite import archive
    monkeypatch.setattr(archive, "utc_now", lambda: datetime.fromtimestamp(now, timezone.utc))
    trial.status, trial.finished_at = "cancelled", iso(finished)
    run.status, run.finished_at = "cancelled", iso(finished)
    await sink.write_trial(trial)
    await sink.finalize(run)
    queries = []

    async def prom(request):
        queries.append(dict(request.query))
        return web.json_response(up_bounds(float(request.query["time"]), (
            {"job": "inference", "instance": "shared:8000", "benchmark_run_id": run.id, "observer_replay": "0"},
            ("1", "1"),
        )))

    backend = web.Application()
    backend.router.add_get("/api/v1/query", prom)
    async with TestServer(backend) as server, TestClient(TestServer(create_app(
        root, prometheus_url=str(server.make_url("")),
    ))) as client:
        data = await (await client.get(f"/api/runs/{run.id}/coverage")).json()
        state = next(row["state"] for row in data["items"] if row["source"] == "推理服务")
        assert state == ("采集正常" if age_days < 7 else "超出 7 天诊断保留期")
        assert bool(queries) is (age_days < 7)
        view = (await (await client.get(f"/api/runs/{run.id}")).json())["items"][0]
        assert view["trend_status"] == (
            "保留期内，见采集覆盖" if age_days < 7 else "超出 7 天诊断保留期"
        )
        requests = await client.get(f"/api/runs/{run.id}/requests")
        if age_days < 7:
            assert (await requests.json())["total"] == 121
        else:
            assert requests.status == 410
            assert (await requests.json())["reason"] == "detail_expired"
        assert view["status"] == "cancelled"


async def test_trace_export_counts_are_aggregate_and_only_queried_after_run(store, monkeypatch):
    root, _, sink, run, _ = store
    import perf_benchmark.app.results.observation as module
    monkeypatch.setattr(module, "time", lambda: BASE / 1000 + 300)
    await sink.write_run_measurement("observation", {
        "settings": {"enabled": True, "trace_mode": "observe", "targets": {}},
    })
    await sink.flush()
    queries = []
    async def prom(request):
        queries.append(request.query["query"])
        if "trace_(dropped|export_failures)" in request.query["query"]:
            return web.json_response({"data": {"result": [
                {"metric": {"__name__": "perf_benchmark_trace_dropped_total", "reason": "queue_full"},
                 "values": [[BASE / 1000, "3"]]},
                {"metric": {"__name__": "perf_benchmark_trace_export_failures_total"},
                 "values": [[BASE / 1000, "1"]]},
            ]}})
        return web.json_response(up_bounds(float(request.query["time"])))
    backend = web.Application()
    backend.router.add_get("/api/v1/query", prom)
    backend.router.add_get("/api/v1/query_range", prom)
    async with TestServer(backend) as server, TestClient(TestServer(create_app(root, prometheus_url=str(server.make_url(""))))) as client:
        url = f"/api/runs/{run.id}/coverage?from={BASE}&to={BASE+10000}"
        active = await (await client.get(url)).json()
        trace = next(item for item in active["items"] if item["source"] == "请求 Trace")
        assert trace["export_state"] == "运行中：未查询聚合计数"
        assert len(queries) == 1
        run.status, run.finished_at = "succeeded", iso(BASE + 10000)
        await sink.finalize(run)
        final = await (await client.get(url)).json()
        trace = next(item for item in final["items"] if item["source"] == "请求 Trace")
        assert trace["export_state"] == "已取得聚合计数"
        assert trace["dropped_spans"] == 3 and trace["export_failures"] == 1
        assert trace["export_scope"] == "Run 聚合，不能归因单个请求"


@pytest.mark.parametrize("blocked", ["up", "trace"])
async def test_coverage_and_trace_export_keep_independent_results_on_timeout(store, monkeypatch, blocked):
    from perf_benchmark.app.results import observation

    root, _, sink, run, _ = store
    end = BASE + 10_000
    monkeypatch.setattr(observation, "time", lambda: BASE / 1000 + 300)
    await sink.write_run_measurement("observation", {
        "settings": {"enabled": True, "trace_mode": "observe", "targets": {"engines": [{}]}},
    })
    run.status, run.finished_at = "succeeded", iso(end)
    await sink.finalize(run)

    release = asyncio.Event()

    async def up(request):
        if blocked == "up":
            await release.wait()
        else:
            await asyncio.sleep(0.2)
        labels = {"job": "inference", "benchmark_run_id": run.id, "observer_replay": "0"}
        return web.json_response(up_bounds(float(request.query["time"]), (labels, ("1", "1"))))

    async def trace(_request):
        if blocked == "trace":
            await release.wait()
        return web.json_response({"data": {"result": [{
            "metric": {"__name__": "perf_benchmark_trace_dropped_total"},
            "values": [[end / 1000, "3"]],
        }]}})

    backend = web.Application()
    backend.router.add_get("/api/v1/query", up)
    backend.router.add_get("/api/v1/query_range", trace)
    async with TestServer(backend) as server, TestClient(TestServer(create_app(
        root, prometheus_url=str(server.make_url("")),
    ))) as client:
        try:
            async with asyncio.timeout(7):
                response = await client.get(f"/api/runs/{run.id}/coverage")
                assert response.status == 200
                items = {row["source"]: row for row in (await response.json())["items"]}
        finally:
            release.set()
    if blocked == "trace":
        assert items["推理服务"]["state"] == "采集正常"
        assert items["请求 Trace"]["export_state"] == "导出聚合计数不可用"
        assert items["请求 Trace"]["dropped_spans"] is None
    else:
        assert items["推理服务"]["state"] == "无可用数据：诊断后端不可达或响应无效"
        assert items["请求 Trace"]["export_state"] == "已取得聚合计数"
        assert items["请求 Trace"]["dropped_spans"] == 3


async def test_removed_gpu_capture_endpoint_returns_not_found(store):
    root, _, _, run, _ = store
    async with TestClient(TestServer(create_app(root))) as client:
        response = await client.get(f"/api/runs/{run.id}/diagnostics")
        assert response.status == 404


async def test_annotations_keep_confirmed_trace(store):
    root, _, sink, run, _ = store
    await sink.write_run_measurement("observation", {"settings": {"enabled": True, "trace_mode": "observe"}})
    await sink.flush()
    backend = web.Application()

    async def tempo(request):
        assert run.id in request.query["q"]
        assert request.query["limit"] == "50"
        return web.json_response({"traces": [{"traceID": "a" * 32, "startTimeUnixNano": str((BASE + 3000) * 1_000_000)}]})

    backend.router.add_get("/api/search", tempo)
    async with TestServer(backend) as server, TestClient(TestServer(create_app(
        root, tempo_url=str(server.make_url("")),
    ))) as client:
        rows = (await (await client.get(f"/api/runs/{run.id}/annotations?diagnostics=true")).json())["items"]
        assert [(row["time"], row["text"]) for row in rows if row["tags"] == "trace"] == [(BASE + 3000, "采样 Trace " + "a" * 32)]


def test_basic_observer_does_not_import_trace_sdk():
    import subprocess
    import sys
    result = subprocess.run([sys.executable, "-c", """
import sys
from prometheus_client import CollectorRegistry
from perf_benchmark.core.observation import ObservationSettings
from perf_benchmark.integrations.observation_export import ResultObserver, Telemetry
observer = ResultObserver(Telemetry(CollectorRegistry()), None, ObservationSettings(enabled=True))
assert observer.builder is None
assert not any(name.startswith('opentelemetry.sdk') or name.startswith('opentelemetry.exporter') for name in sys.modules)
"""], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


async def test_metric_series_replacement_clock_range_and_empty_detail(store):
    from dataclasses import replace
    from perf_benchmark.core.models import MetricWindowMeasurement
    from perf_benchmark.pipeline.contracts.results import MetricSeries
    root, path, sink, run, trial = store
    name = f'timeline:{MONO}'
    point = MetricPoint('trial', trial.id, name, 'ttft', 'am', .1, 's', 'fixture', 'available', None, 'transport', 1, 1, 0)
    window = MetricWindowMeasurement(name, MONO, MONO+10_000_000_000, 10, 'available', None)
    sink.write_results(ComputedResultBatch(series=(MetricSeries(trial.id, window, (point,)),)))
    await sink.flush()
    async with TestClient(TestServer(create_app(root))) as client:
        url = f'/api/runs/{run.id}/series?metric=ttft&statistics=am&from={BASE}&to={BASE+10000}'
        first = await (await client.get(url)).json()
        assert first['items'][0]['time'] == BASE
        assert first['items'][0]['end_time'] == BASE + 10000
        assert first['items'][0]['start_ns'] == str(MONO)
        assert first['items'][0]['valid_sample_count'] == 1
        assert first['items'][0]['expected_sample_count'] == 1
        assert first['items'][0]['state'] == first['state'] == 'in_progress'
        assert first['summary'][0]['interval'] == '[开始, 结束)'
        assert first['summary'][0]['clock_uncertainty_ns'] == '7'
        assert first['items'][0]['basis'] == '最终 Attempt 开始于桶内的成功 Turn'
        assert first['items'][0]['series'] == 'ttft · '+trial.id+' · mean'
        assert first['items'][0]['value'] == .1
        sink.write_results(ComputedResultBatch(series=(MetricSeries(trial.id, window, (replace(point,value=.2,valid_sample_count=2),)),)))
        await sink.flush()
        second = await (await client.get(url)).json()
        assert second['total'] == 1 and second['items'][0]['value'] == .2
        assert second['items'][0]['valid_sample_count'] == 2
        assert second['items'][0]['time'] == first['items'][0]['time']
        assert second['items'][0]['end_time'] == first['items'][0]['end_time']
        assert second['items'][0]['value_text'] == '0.2'
        empty = await (await client.get(url.replace('statistics=am','statistics=p99'))).json()
        assert empty['items'] == [] and empty['total'] == 0
        for operation in ('turn','attempts'):
            result = await (await client.get(f'/api/runs/{run.id}/{operation}')).json()
            assert result['state'] == 'select_turn' and result['items'] == []
        run.status = 'succeeded'
        await sink.finalize(run)
        final = await (await client.get(url)).json()
        assert final['items'][0]['value'] == .2 and final['state'] == 'final'
        assert final['items'][0]['state'] == 'final'
    reader = SQLiteResultReader(path)
    assert reader.metric_series(run.id,trial_id=trial.id,metric='ttft',start_ns=MONO+10_000_000_000,end_ns=MONO+20_000_000_000)['total'] == 0
    with pytest.raises(ValueError,match='limit'):
        reader.metric_series(run.id,trial_id=None,metric='ttft',start_ns=0,end_ns=MONO,limit=80001)


async def test_session_rate_series_describes_session_offer_intervals(store):
    from perf_benchmark.core.models import MetricWindowMeasurement
    from perf_benchmark.pipeline.contracts.results import MetricSeries

    root, _, sink, run, trial = store
    name = f"timeline:{MONO}"
    point = MetricPoint("trial", trial.id, name, "actual_session_rate", "value", .5, "sessions/s",
                        "fixture", "available", None, "session_offers")
    window = MetricWindowMeasurement(name, MONO, MONO + 10_000_000_000, 10, "available", None)
    sink.write_results(ComputedResultBatch(series=(MetricSeries(trial.id, window, (point,)),)))
    await sink.flush()
    async with TestClient(TestServer(create_app(root))) as client:
        response = await client.get(f"/api/runs/{run.id}/series", params={
            "metric": "actual_session_rate", "statistics": "value", "from": BASE, "to": BASE + 10000,
        })
        assert response.status == 200
        data = await response.json()
        row, = data["items"]
        assert row["value"] == .5 and row["unit"] == "sessions/s"
        assert row["source"] == "session_offers"
        assert row["basis"] == data["summary"][0]["basis"]
        assert "Session" in row["basis"] and "offered_ns" in row["basis"]
        assert "(n-1)" in row["basis"] and "max-min" in row["basis"]
        assert "Attempt" not in row["basis"]


async def test_live_and_sealed_series_preserve_full_day_and_reject_selected_overflow(store):
    from perf_benchmark.core.models import MetricWindowMeasurement
    from perf_benchmark.pipeline.contracts.results import MetricSeries
    from perf_benchmark.plugins.saver.sqlite.archive import archive_path

    root, path, sink, run, trial = store
    statistics = ('am', 'hm', 'p50', 'p90', 'p95', 'p99', 'min', 'max')
    bucket_ns = 10_000_000_000
    for first in range(0, 10001, 100):
        buckets = []
        for index in range(first, min(first + 100, 10001)):
            start_ns = MONO + index * bucket_ns
            name = f'timeline:{start_ns}'
            window = MetricWindowMeasurement(name, start_ns, start_ns + bucket_ns, 10, 'available', None)
            selected = statistics if index < 10000 else ('am',)
            points = tuple(MetricPoint(
                'trial', trial.id, name, 'decode_throughput', statistic,
                None if index == 10 else 200 / 11 if statistic == 'hm' else 55., 'tok/s', 'fixture',
                'unavailable' if index == 10 else 'available', 'missing_token_usage' if index == 10 else None,
                'server_usage',
            ) for statistic in (*selected, 'std'))
            buckets.append(MetricSeries(trial.id, window, points))
        sink.write_results(ComputedResultBatch(series=tuple(buckets)))
        await sink.flush()

    url = (f'/api/runs/{run.id}/series?metric=decode_throughput&trial={trial.id}'
           f'&statistics={",".join(statistics)}')

    async def query(client, state):
        response = await client.get(f'{url}&from={BASE+1}&to={BASE+86400001}')
        assert response.status == 200, await response.text()
        day = await response.json()
        assert day['total'] == len(day['items']) == 8641 * 8
        assert day['truncated'] is False and day['bucket_seconds'] == 10
        assert day['state'] == state
        assert set(row['statistic'] for row in day['items']) == set(statistics)
        assert day['items'][0]['time'] == BASE
        assert day['items'][-1]['end_time'] == BASE + 86410000
        hm = [row for row in day['items'] if row['statistic'] == 'hm']
        assert hm[0]['value'] == hm[-1]['value'] == 200 / 11
        missing = [row for row in day['items'] if row['availability'] == 'unavailable']
        assert len(missing) == len(statistics)
        assert all(row['time'] == BASE + 100_000 and row['value'] is None
                   and row['unavailable_reason'] == 'missing_token_usage' for row in missing)
        assert hm[10]['value_text'] == '不可用'
        edge = await client.get(f'{url}&from={BASE+10000}&to={BASE+20000}')
        assert edge.status == 200
        bucket = (await edge.json())['items']
        assert len(bucket) == len(statistics)
        assert {(row['time'], row['end_time']) for row in bucket} == {(BASE+10000, BASE+20000)}
        limit_end = BASE + 100_000_000
        at_limit = await client.get(f'{url}&from={BASE+1}&to={limit_end}')
        assert at_limit.status == 200, await at_limit.text()
        limit_result = await at_limit.json()
        assert limit_result['total'] == len(limit_result['items']) == 80_000
        assert limit_result['truncated'] is False and limit_result['state'] == state
        assert set(row['statistic'] for row in limit_result['items']) == set(statistics)
        assert limit_result['items'][0]['time'] == BASE
        assert limit_result['items'][-1]['end_time'] == limit_end
        response = await client.get(f'{url}&from={BASE+1}&to={limit_end+1}')
        assert response.status == 400
        assert '80000 metric points' in await response.text()
        assert {row.pop('state') for row in day['items']} == {state}
        return day['items']

    async with TestClient(TestServer(create_app(root))) as client:
        live = await query(client, 'in_progress')
    run.status = 'succeeded'
    run.finished_at = iso(BASE + 100010000)
    await sink.finalize(run)
    await sink.close()
    assert (archive_path(path) / 'summary' / 'metric_points.parquet').is_file()
    path.unlink()  # The new service can discover only the sealed artifact.
    async with TestClient(TestServer(create_app(root))) as client:
        sealed = await query(client, 'final')
    assert sealed == live


async def test_stage_timings_are_committed_whole_run_facts_without_trace(store, monkeypatch):
    from perf_benchmark.core.models import StageMeasurements
    from perf_benchmark.pipeline.registry import StageRegistry

    root, path, sink, run, _ = store
    observed_at_ms = BASE + 2000
    monkeypatch.setattr("perf_benchmark.app.results.queries.time_ns", lambda: observed_at_ms * 1_000_000)
    service = ResultsService(root)
    missing = service.query(run.id, "stages", {})
    assert missing["state"] == "not_recorded"
    assert len(missing["items"]) == 8
    assert all(row["status"] == "not_recorded" and row["duration_s"] is None for row in missing["items"])
    timings = {"loader": StageMeasurements(plugin="fixture", started_ns=MONO, started_at=iso(BASE))}
    await sink.write_run_measurement("stages", timings)
    # Saver snapshots on submission, so subsequent owner mutations cannot change this record.
    timings["loader"].status = "completed"
    timings["loader"].completed_ns = MONO + 1_000_000_000
    timings["loader"].completed_at = iso(BASE + 1000)
    timings["loader"].duration_s = 1.0
    await sink.flush()
    running = service.query(run.id, "stages", {})
    assert running["observed_at_ms"] == observed_at_ms
    assert running["items"][0]["status"] == "started"
    assert running["items"][0]["duration_s"] is None
    assert all(row["status"] == "not_started" for row in running["items"][1:])
    await sink.write_run_measurement("stages", timings)
    await sink.flush()
    async with TestClient(TestServer(create_app(root))) as client:
        response = await client.get(f"/api/runs/{run.id}/stages?from={BASE+99999}&to={BASE+100000}&trial=ignored")
        assert response.status == 200
        payload = await response.json()
    assert payload["scope"] == "run_lifecycle" and payload["overlapping"]
    assert [row["stage"] for row in payload["items"]] == list(StageRegistry.STAGES)
    assert payload["items"][0] == {"stage": "loader", "plugin": "fixture", "status": "completed",
                                  "start_ms": BASE, "end_ms": BASE + 1000, "duration_s": 1.0,
                                  "started_ns": str(MONO), "completed_ns": str(MONO + 1_000_000_000)}
    assert ResultsService(root).query(run.id, "stages", {}) == payload
    assert SQLiteResultReader(path).measurements(run.id, scope="run", scope_id=run.id)["stages"]["loader"]["duration_s"] == 1.0


async def test_evidence_serializes_frozen_capacity_definition_and_pages_branches(store):
    from perf_benchmark.core.models import freeze_snapshot
    from perf_benchmark.pipeline.contracts.sweep import SweepRecord
    root, path, sink, run, trial = store
    await sink.write_sweep(SweepRecord(run.id, 1, 'request_rate', 'definition', 'running',
                                     definition=freeze_snapshot({'validity': {'min_samples': 2}})))
    await sink.flush()
    async with TestClient(TestServer(create_app(root))) as client:
        response = await client.get(f'/api/runs/{run.id}/evidence')
        assert response.status == 200
        data = await response.json()
        assert data['capacity'][0]['definition']['validity']['min_samples'] == 2
        first = await client.get(f'/api/runs/{run.id}/requests?page_size=50')
        page = await first.json()
        session_id = page['items'][0]['session_id']
        identities = []
        for offset in (0,50,100):
            response = await client.get(f'/api/runs/{run.id}/requests', params={'page_size':50,'offset':offset,'session_id':session_id})
            data = await response.json()
            identities.extend(item['turn_id'] for item in data['items'])
        assert len(identities) == len(set(identities)) == data['total']


async def test_cross_run_http_comparison_uses_committed_trial_metric(store):
    root, _, _, run, trial = store
    async with TestClient(TestServer(create_app(root))) as client:
        response = await client.post('/api/compare', json={
            'baseline': run.id, 'candidate': run.id, 'specification': {
                'baseline_trial': trial.id, 'candidate_trial': trial.id,
                'metrics': [{'metric': 'ttft', 'statistic': 'p99'}],
            },
        })
        assert response.status == 200
        result = await response.json()
        row = result['metrics'][0]
        assert row['baseline'] == row['candidate'] == .987 and row['delta'] == 0
        assert row['decision'] == 'difference_only'
        assert result['load_qualified'] == [False, False]
        assert result['source_content'] == '原始数据内容一致性未验证'
