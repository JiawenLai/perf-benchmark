"""Quality sample rows and perf turns share one request_id in SQLite."""
import json
import sqlite3

import yaml

from perf_benchmark.app.evidence import quality
from perf_benchmark.core.models import Run, Session, Trial
from perf_benchmark.pipeline.contracts.results import ComputedResultBatch, ScalarMetricRecord, TurnResultRecord
from perf_benchmark.pipeline.results.saver import SaverRuntime
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, SQLiteSaver


def _config():
    return {
        "pipeline": {
            "normalization": {"plugin": "gsm8k", "settings": {}},
            "executor": {"plugin": "openai-chat", "settings": {"model": "model", "extra_body": {"temperature": 0}}},
        },
        "application": {"conditions": {"quantization": "none", "template": "template-v1"}},
    }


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
        formula_version="standard-window-v9", statistics={"value": value},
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
