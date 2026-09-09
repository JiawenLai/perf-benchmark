"""Trace diagnostics preserve formal samples and round-trip through real SQLite/HTTP."""
from dataclasses import fields, replace

from aiohttp.test_utils import TestClient, TestServer
import pytest

from perf_benchmark.app.results import create_app
from perf_benchmark.core.models import Session
from perf_benchmark.core.observation import TraceContext
from perf_benchmark.pipeline.contracts.results import ComputedResultBatch
from perf_benchmark.pipeline.measurement import AttemptFact, TurnFact
from perf_benchmark.pipeline.metrics import _MetricProcessor
from perf_benchmark.plugins.metrics.standard.backend import StandardMetricsBackend
from tests.metrics.test_groups import fact
from tests.observation.test_results_service import BASE, MONO, store


def attempt(sampled, *, identity="turn-001", count=600, number=1, status="succeeded"):
    source = replace(fact(identity, completion=count, start=MONO), session_id="session",
                     trial_id="run-test:trial-1", status=status, attempts=number,
                     admitted_ns=MONO - 1_000_000, first_ns=MONO + 1_000_000,
                     last_ns=MONO + count * 1_000_000,
                     response_completed_ns=MONO + (count + 1) * 1_000_000,
                     result_ready_ns=MONO + (count + 2) * 1_000_000,
                     output_event_count=count,
                     response_samples=tuple((i, MONO + i * 1_000_000, 9) for i in range(1, count + 1)),
                     trace_context=None if sampled is None else TraceContext(
                         "1" * 32, f"{number:016x}", "3" * 16, sampled))
    return AttemptFact(**{f.name: getattr(source, f.name) for f in fields(TurnFact)})


def compute(source):
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    try:
        batch = _MetricProcessor(backend).write_batch((source,))
        assert batch is not None
        return batch.attempts[0]
    finally:
        backend.close()


def test_trace_capture_is_bounded_without_truncating_formal_statistics():
    results = [compute(attempt(sampled)) for sampled in (None, False, True)]
    assert results[0].output_timestamps_ns == results[1].output_timestamps_ns == ()
    assert results[2].output_timestamps_ns == tuple(MONO + i * 1_000_000 for i in range(1, 513))
    assert results[0].metrics == results[1].metrics == results[2].metrics
    assert results[2].measurements.output_event_count == 600
    assert len(attempt(True).response_samples) == 600


async def test_real_roundtrip_trace_gate_sampling_retry_and_missing_tail(store):
    root, _, sink, run, trial = store
    async with TestClient(TestServer(create_app(root))) as client:
        disabled = await (await client.get(f"/api/runs/{run.id}/timeline")).json()
        assert disabled["state"] == "trace_disabled" and disabled["items"] == []
        await sink.write_run_measurement("observation", {
            "clock": {"monotonic_ns": MONO, "unix_ns": BASE * 1_000_000, "uncertainty_ns": 7},
            "settings": {"enabled": True, "trace_enabled": True, "sample_rate": .01},
        })
        sink.write_results(ComputedResultBatch(attempts=(
            compute(attempt(False, identity="turn-002")),
            compute(attempt(True, number=1, status="cancelled")),
            compute(attempt(True, number=2, count=3)),
        )))
        await sink.flush()
        url = f"/api/runs/{run.id}/timeline?from={BASE}&to={BASE+1000}"
        data = await (await client.get(url)).json()
        assert data["total"] == 2
        unselected = await (await client.get(url + "&detail=1")).json()
        assert unselected["state"] == "select_turn" and unselected["outputs"] == []
        selected = await (await client.get(url + "&detail=1&selected_turn=turn-002")).json()
        assert selected["outputs"] == []
        selected = await (await client.get(url + "&detail=1&selected_turn=turn-001")).json()
        assert {row["turn_id"] for row in selected["outputs"]} == {"turn-001"}
        assert len(data["outputs"]) == 515
        assert {row["attempt"] for row in data["coverage"]} == {1, 2}
        assert data["coverage"][0]["truncated"] is True
        assert data["coverage"][1]["truncated"] is False
        assert data["outputs"][0]["interval_ms"] is None
        assert data["outputs"][1]["interval_ms"] == 1
        assert data["outputs"][0]["time"] == BASE + 1
        assert any(row["state"].startswith("输出细节未保留") for row in data["items"])
        assert {row["request"] for row in data["items"]} == {"Trial 1 / Session 1 / Turn 2"}
        assert all("TPOT：" in row["state"] for row in data["items"])
        assert all(row["phase_source"] == "client_observed" for row in data["coverage"])
        assert data["coverage"][0]["source_record"] == 1
        assert data["coverage"][0]["source_order"] == 0
        assert data["coverage"][0]["source_session_id"] == "dataset-session-0"
        assert data["coverage"][0]["source_turn_id"] == "1"
        assert "selected_turn=turn-001" in data["coverage"][0]["detail_url"]
        assert all("来源记录 #1" in row["state"] for row in data["items"])
        assert data["coverage"][0]["prefill_ms"] == 1
        assert data["coverage"][0]["decode_ms"] == 599
        filtered = await (await client.get(url + "&status=cancelled")).json()
        assert filtered["total"] == 1
        assert (await client.get(url + "&timeline_page=0")).status == 400
        assert "SENSITIVE" not in str(data)
        assert all("sample" not in row for row in data["outputs"])


def test_tpot_is_per_token_and_not_mean_chunk_interval():
    source = attempt(True)
    result = compute(replace(source, usage={"prompt_tokens": 8, "completion_tokens": 1200}))
    assert result.metrics["tpot"].unit == "ms"
    assert result.metrics["tpot"].statistics["value"] == pytest.approx(599 / 1199)
    assert result.output_timestamps_ns[1] - result.output_timestamps_ns[0] == 1_000_000


async def test_zero_intervals_and_non_streaming_have_no_invented_slices(store):
    root, _, sink, run, _ = store
    await sink.write_run_measurement("observation", {
        "clock": {"monotonic_ns": MONO, "unix_ns": BASE * 1_000_000, "uncertainty_ns": 7},
        "settings": {"enabled": True, "trace_enabled": True, "sample_rate": 1},
    })
    source = attempt(True, count=3)
    stamps = (MONO + 1_000_000, MONO + 1_000_000, MONO + 3_000_000)
    zero = compute(replace(source, response_samples=tuple((i, ns, 1) for i, ns in enumerate(stamps, 1))))
    non_stream = compute(replace(attempt(True, identity="turn-002", count=3), response_mode="non_stream"))
    sink.write_results(ComputedResultBatch(attempts=(zero, non_stream)))
    await sink.flush()
    async with TestClient(TestServer(create_app(root))) as client:
        data = await (await client.get(f"/api/runs/{run.id}/timeline?from={BASE}&to={BASE+1000}")).json()
        outputs = [row for row in data["outputs"] if row["request"] == "Trial 1 / Session 1 / Turn 2"]
        assert [row["interval_ms"] for row in outputs] == [None, 0, 2]
        assert all(row["end"] > row["start"] for row in data["items"])
        assert not any("输出 #1 → #2" in row["state"] for row in data["items"] if row["request"] == "Trial 1 / Session 1 / Turn 2")
        assert not any(row["state"].startswith(("Prefill", "ITL"))
                       for row in data["items"] if row["request"] == "Trial 1 / Session 1 / Turn 3")
        assert next(row for row in data["coverage"] if row["turn_id"] == "turn-002")["tpot"] is None


async def test_timeline_pages_only_sampled_attempts(store):
    root, _, sink, run, _ = store
    await sink.write_run_measurement("observation", {
        "clock": {"monotonic_ns": MONO, "unix_ns": BASE * 1_000_000, "uncertainty_ns": 7},
        "settings": {"enabled": True, "trace_enabled": True, "sample_rate": 1},
    })
    sampled = compute(attempt(True, count=2))
    unselected = compute(attempt(False, count=2))
    sink.write_results(ComputedResultBatch(attempts=tuple(
        replace(sampled if i >= 50 else unselected, turn_id=f"paged-{i:03}") for i in range(101)
    )))
    await sink.flush()
    async with TestClient(TestServer(create_app(root))) as client:
        url = f"/api/runs/{run.id}/timeline?from={BASE}&to={BASE+1000}"
        first = await (await client.get(url)).json()
        second = await (await client.get(url + "&timeline_page=2")).json()
        assert (first["total"], first["pages"], len(first["coverage"])) == (51, 2, 50)
        assert len(second["coverage"]) == 1 and second["coverage"][0]["turn_id"] == "paged-100"
        assert not {row["turn_id"] for row in first["coverage"]} & {row["turn_id"] for row in second["coverage"]}
        assert len(first["outputs"]) == 100
        assert len({row["request"] for row in first["coverage"]}) == 50
        assert all("Turn 未提交" in row["request"] for row in first["coverage"])
        assert all(row["source_record"] is None for row in first["coverage"])


async def test_replayed_source_keeps_distinct_execution_lanes(store):
    root, _, sink, run, trial = store
    await sink.write_run_measurement("observation", {
        "clock": {"monotonic_ns": MONO, "unix_ns": BASE * 1_000_000, "uncertainty_ns": 7},
        "settings": {"enabled": True, "trace_enabled": True, "sample_rate": 1},
    })
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    try:
        for index in (1, 2):
            session = Session(id=f"replay-{index}", trial_id=trial.id, ordinal=index, turns=[])
            await sink.write_session(session)
            source = replace(attempt(True, identity=f"replayed-{index}", count=2),
                             session_id=session.id, ordinal=0,
                             metadata={"source_order": 107, "source_session_id": "abc", "source_turn_id": "2"})
            turn = TurnFact(**{field.name: getattr(source, field.name) for field in fields(TurnFact)})
            sink.write_results(_MetricProcessor(backend).write_batch((source, turn)))
        await sink.flush()
    finally:
        backend.close()
    async with TestClient(TestServer(create_app(root))) as client:
        data = await (await client.get(f"/api/runs/{run.id}/timeline")).json()
        assert {row["request"] for row in data["coverage"]} == {
            "Trial 1 / Session 2 / Turn 1", "Trial 1 / Session 3 / Turn 1"}
        assert {row["source_record"] for row in data["coverage"]} == {108}
        assert {row["source_session_id"] for row in data["coverage"]} == {"abc"}
        assert {row["source_turn_id"] for row in data["coverage"]} == {"2"}
