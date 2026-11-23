"""Quality sample rows and perf turns share one request_id in SQLite."""
import json
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
import yaml

from tests.request_hooks import request_parameters

from perf_benchmark.app.evidence import quality
from perf_benchmark.core.models import Run, Session, Trial
from perf_benchmark.pipeline.contracts.results import (
    AttemptResultRecord, ComputedResultBatch, MeasurementRecord, RunRecord,
    ScalarMetricRecord, SessionResultRecord, TurnResultRecord,
)
from perf_benchmark.pipeline.results.saver import SaverRuntime, _snapshot, _trial_records
from perf_benchmark.plugins.metrics.standard.distribution_calculations import FORMULA_VERSION
from perf_benchmark.plugins.saver import sqlite as sqlite_saver
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, SQLiteSaver
from perf_benchmark.plugins.saver.sqlite import archive
from perf_benchmark.plugins.saver.sqlite.parquet_reader import analyze


@pytest.fixture(autouse=True)
def private_sealing_root(tmp_path, monkeypatch):
    root = tmp_path / "sealing-coordination"
    root.mkdir()
    monkeypatch.setattr(archive, "_sealing_root", lambda: root)


def _config():
    return request_parameters({
        "pipeline": {
            "normalization": {"plugin": "gsm8k", "settings": {}},
            "executor": {"plugin": "openai-chat", "settings": {"model": "model"}},
        },
        "application": {"conditions": {"quantization": "none", "template": "template-v1"}},
    }, temperature=0)


def _association(tmp_path):
    (tmp_path / "report.json").write_text(json.dumps({
        "model_name": "model", "dataset_name": "gsm8k",
        "metrics": [{"name": "accuracy", "score": 0.6}],
    }))
    (tmp_path / "eval.yaml").write_text(yaml.safe_dump({
        "model": "model", "model_args": {"quantization": "none"}, "generation_config": {"temperature": 0},
    }))
    (tmp_path / "samples.jsonl").write_text(
        '{"request_id": "gsm8k-1", "metric": "accuracy", "score": 0.25}\n'
        '{"sample_id": "gsm8k-missing", "score": 0.5}\n'
    )
    return quality({
        "report": "report.json", "config": "eval.yaml", "tool_version": "1.5", "metric": "accuracy",
        "threshold": 0.5, "template_id": "template-v1", "samples": "samples.jsonl",
    }, _config(), tmp_path)


def _latency(value, unit):
    return ScalarMetricRecord(
        unit=unit, availability="available", unavailable_reason=None, source="stored",
        formula_version=FORMULA_VERSION, statistics={"value": value},
    )


def _turn(turn_id, request_id, started_ns, *, latency):
    return TurnResultRecord(
        id=turn_id, session_id="session", ordinal=0 if request_id == "gsm8k-1" else 1,
        status="succeeded", started_at=None, finished_at=None, error=None,
        measurements={"request": {
            "started_ns": started_ns,
            "first_output_ns": started_ns + 50_000_000,
            "response_completed_ns": started_ns + 250_000_000,
        }},
        metrics={} if not latency else {
            "ttft": _latency(0.05, "s"),
            "tpot": _latency(10.0, "ms"),
            "e2e": _latency(0.25, "s"),
        },
        metadata={"request_id": request_id, "sample_id": request_id, "source_turn_id": f"{request_id}:turn-1"},
        estimated_input_tokens=None, reference_output_tokens=None, requested_output_tokens=None, usage={},
    )


@pytest.fixture
def quality_reader(tmp_path, stage_context, request):
    run = Run(id="quality-run", name="quality join")
    trial = Trial(id="trial", run_id=run.id)
    session = Session(id="session", trial_id=trial.id, turns=[])
    database = tmp_path / "quality.db"
    backend = SQLiteSaver({"path": str(database)}).create_backend(
        _snapshot(RunRecord, run), stage_context("saver", run=run),
    )
    turn = _turn("turn-match", "gsm8k-1", 1_000_000_000, latency=True)
    turn = replace(turn, measurements={"request": {**turn.measurements["request"], "attempts": 1}},
                   metrics={"ttft": _latency(0.05, "s"), "e2e": _latency(0.25, "s")})
    attempt = AttemptResultRecord(
        turn_id=turn.id, session_id=session.id, attempt=1, status="succeeded",
        error=None, error_origin=None, measurements=turn.measurements["request"], usage={},
        metrics={"ttft": _latency(0.05, "s"), "tpot": _latency(10.0, "ms"), "e2e": _latency(0.5, "s")},
        scenario_passed=False, trigger_ns=None, decision_ns=None, applied_ns=None, plan={},
    )
    finished = datetime.now(timezone.utc)
    sample_id = getattr(request, "param", "gsm8k-1")
    backend.open()
    try:
        backend.write_batch((*_trial_records(trial, None),
            _snapshot(SessionResultRecord, session, turn_count=2), attempt, turn,
            _turn("turn-other", "gsm8k-2", 2_000_000_000, latency=True),
            MeasurementRecord(run.id, "run", run.id, "evidence", {"quality": {"samples": [
                {"request_id": sample_id, "sample_id": sample_id, "metric": "accuracy", "score": 0.25},
            ]}}),
        ))
        backend.finalize(replace(_snapshot(RunRecord, run), status="succeeded",
                                 finished_at=finished.isoformat(), counts={"turns": 2, "sessions": 1}))
    finally:
        backend.close()
    return SQLiteResultReader(database), run.id, finished + timedelta(days=7)


def test_quality_join_finishes_with_original_lease_after_expiry(quality_reader, monkeypatch):
    reader, run_id, expiry = quality_reader
    times = iter((expiry - timedelta(microseconds=1), expiry + timedelta(microseconds=1)))
    monkeypatch.setattr(archive, "utc_now", lambda: next(times))

    rows = reader.quality_request_join(run_id)

    assert len(rows) == 1
    # Inherit TTFT, override E2E, and remove TPOT from the final Attempt's metric set.
    assert (rows[0]["ttft"], rows[0]["ttft_unit"]) == (0.05, "s")
    assert (rows[0]["e2e"], rows[0]["e2e_unit"]) == (0.25, "s")
    assert (rows[0]["tpot"], rows[0]["tpot_unit"]) == (None, None)


@pytest.mark.parametrize("quality_reader, expected_count", [("gsm8k-1", 1), ("missing", 0)], indirect=["quality_reader"])
def test_quality_join_does_not_iterate_the_whole_run(quality_reader, expected_count, monkeypatch):
    reader, run_id, _ = quality_reader
    decoded = []
    restore = sqlite_saver.restore_metrics

    def whole_run_scan(*args):
        pytest.fail("quality join must read metrics only for matching Turns")

    def restore_matched(*args, **kwargs):
        metrics = restore(*args, **kwargs)
        decoded.append(metrics)
        return metrics

    monkeypatch.setattr(reader, "iter_turn_records", whole_run_scan)
    monkeypatch.setattr(sqlite_saver, "restore_metrics", restore_matched)
    rows = reader.quality_request_join(run_id)
    assert len(rows) == len(decoded) == expected_count
    assert all(not name.startswith("_") for row in rows for name in row)


def test_quality_join_keeps_cleanup_blocked_while_decoding(quality_reader, monkeypatch):
    reader, run_id, expiry = quality_reader
    cleanup_states = []
    restore = sqlite_saver.restore_metrics

    def restore_during_cleanup(*args, **kwargs):
        cleanup_states.append(archive.cleanup(archive.archive_path(reader.path), now=expiry)["state"])
        return restore(*args, **kwargs)

    monkeypatch.setattr(sqlite_saver, "restore_metrics", restore_during_cleanup)
    assert len(reader.quality_request_join(run_id)) == 1
    assert cleanup_states == ["reader_active"]
    assert reader.path.exists()


def test_quality_samples_survive_detail_expiry(quality_reader, monkeypatch):
    reader, run_id, expiry = quality_reader
    directory = archive.archive_path(reader.path)
    permanent = SQLiteSaver.open_reader(str(reader.path))
    assert permanent.path == directory
    summary = permanent.summary(run_id)
    query = "SELECT run_id,request_id,sample_id,metric,score FROM r0.quality_samples ORDER BY id"
    scores = analyze([directory], query)
    assert scores["content"] == "summary"
    assert scores["items"] == [{
        "run_id": run_id, "request_id": "gsm8k-1", "sample_id": "gsm8k-1",
        "metric": "accuracy", "score": 0.25,
    }]
    assert permanent.quality_request_join(run_id)[0]["score"] == 0.25

    monkeypatch.setattr(archive, "utc_now", lambda: expiry)
    with pytest.raises(ValueError, match="detail_expired"):
        permanent.quality_request_join(run_id)
    assert archive.cleanup(directory, now=expiry)["state"] == "detail_expired"
    assert not reader.path.exists()
    assert not (directory / "details").exists()

    reopened = SQLiteSaver.open_reader(str(directory))
    assert reopened.summary(run_id) == summary
    assert analyze([directory], query) == scores
    with pytest.raises(ValueError, match="requires the SQLite detail file"):
        reopened.quality_request_join(run_id)


async def test_perf_turn_and_quality_sample_share_request_id(tmp_path, stage_context):
    association = _association(tmp_path)
    assert association["samples"][0]["request_id"] == association["samples"][0]["sample_id"] == "gsm8k-1"
    assert association["samples"][1] == {
        "request_id": "gsm8k-missing", "sample_id": "gsm8k-missing", "metric": "accuracy", "score": 0.5,
    }
    run = Run(id="quality-run", name="quality join")
    database = tmp_path / "quality.db"
    sink = await SaverRuntime.create(SQLiteSaver({"path": str(database)}), run, stage_context("saver", run=run))
    try:
        trial = Trial(id="trial", run_id=run.id)
        trial.start()
        session = Session(id="session", trial_id=trial.id, turns=[])
        session.start()
        await sink.write_trial(trial)
        await sink.write_session(session)
        sink.write_results(ComputedResultBatch(turns=(
            _turn("turn-match", "gsm8k-1", 1_000_000_000, latency=True),
            _turn("turn-other", "gsm8k-2", 2_000_000_000, latency=False),
        )))
        await sink.write_run_measurement("evidence", {"quality": association})
        await sink.flush()
        reader = SQLiteResultReader(database)
        joined = reader.quality_request_join(run.id)
        stored = reader.measurements(run.id, scope="run", scope_id=run.id)["evidence"]["quality"]
    finally:
        await sink.close()

    assert "samples" not in stored
    assert stored["sample_count"] == 2
    assert stored["score"] == 0.6
    assert [row["turn_id"] for row in joined] == ["turn-match"]
    assert joined[0]["request_id"] == joined[0]["sample_id"] == "gsm8k-1"
    assert joined[0]["metric"] == "accuracy" and joined[0]["score"] == 0.25
    assert joined[0]["source_turn_id"] == "gsm8k-1:turn-1"
    assert (joined[0]["ttft"], joined[0]["ttft_unit"]) == (0.05, "s")
    assert (joined[0]["tpot"], joined[0]["tpot_unit"]) == (10.0, "ms")
    assert (joined[0]["e2e"], joined[0]["e2e_unit"]) == (0.25, "s")
    assert joined[0]["started_ns"] == 1_000_000_000

    with sqlite3.connect(database) as connection:
        columns = [row[1] for row in connection.execute("PRAGMA table_info(quality_samples)")]
        perf_id = connection.execute(
            "SELECT json_extract(metadata_json, '$.request_id') FROM turns WHERE id=("
            "SELECT id FROM turn_keys WHERE turn_id='turn-match')"
        ).fetchone()[0]
        quality_id, quality_score = connection.execute(
            "SELECT request_id, score FROM quality_samples WHERE request_id='gsm8k-1'"
        ).fetchone()
    assert columns == ["id", "run_id", "request_id", "sample_id", "metric", "score"]
    assert perf_id == quality_id == "gsm8k-1"
    assert quality_score == 0.25
    assert "messages" not in json.dumps(stored)
