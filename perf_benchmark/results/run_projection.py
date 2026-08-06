import json

from perf_benchmark.results.metric_points import load_summary_from_metric_points
from perf_benchmark.results.evidence import iter_sweep_point_evidence, remote_metric_facts
from perf_benchmark.results.outbox_json import stream_json_array_outbox
from perf_benchmark.results.schema import (
    CURRENT_SCHEMA_VERSION,
    ResultDatabase,
)


MAX_REMOTE_SWEEP_POINT_FACTS = 65_536
MAX_REMOTE_SWEEP_POINT_BYTES = 64 * 1024 * 1024
MAX_REMOTE_TRIALS = 65_536
MAX_REMOTE_TRIAL_BYTES = 64 * 1024 * 1024
REMOTE_OUTBOX_CHUNK_BYTES = 1024 * 1024


def _binding_kind(value: object) -> object:
    return value.get("kind") if isinstance(value, dict) else value


def complete_run_projection(
    database: ResultDatabase,
    run_id: str,
    outbox_kinds: tuple[str, ...] = (),
) -> None:
    with database.connect() as connection:
        incomplete_trials = connection.execute(
            "SELECT COUNT(*) FROM trials WHERE run_id=? AND status != 'completed'",
            (run_id,),
        ).fetchone()[0]
        if incomplete_trials:
            connection.execute(
                "UPDATE runs SET status='interrupted', completed_at=CURRENT_TIMESTAMP, "
                "error=COALESCE(error, ?) WHERE run_id=?",
                (f"run contains {incomplete_trials} incomplete Trial(s)", run_id),
            )
            connection.commit()
            raise RuntimeError("cannot complete a run with incomplete trials")
        connection.execute(
            "UPDATE runs SET status='completed', "
            "completed_at=COALESCE(completed_at, CURRENT_TIMESTAMP) WHERE run_id=?",
            (run_id,),
        )
        if not outbox_kinds:
            return
        if connection.execute(
            "SELECT COUNT(*) FROM trials WHERE run_id=? "
            "AND NOT EXISTS ("
            "SELECT 1 FROM metric_points WHERE metric_points.trial_id=trials.trial_id)",
            (run_id,),
        ).fetchone()[0]:
            raise RuntimeError("cannot project a run with incomplete trials")
        run = connection.execute(
            "SELECT status, effective_config_json, manifest_json, started_at, completed_at "
            "FROM runs WHERE run_id=?",
            (run_id,),
        ).fetchone()
        if run is None:
            raise KeyError(f"unknown run {run_id!r}")
        target, dataset = (
            (effective_config := json.loads(run[1])).get("target", {}),
            effective_config.get("dataset", {}),
        )
        trial_count, trial_bytes = connection.execute(
            "SELECT COUNT(*), COALESCE(SUM("
            "length(COALESCE(t.trial_id, '')) + length(COALESCE(t.status, '')) + "
            "length(COALESCE(t.workload_kind, '')) + "
            "length(COALESCE(t.workload_config_json, '')) + "
            "length(COALESCE(t.selection_manifest_json, '')) + "
            "length(COALESCE(t.started_at, '')) + length(COALESCE(t.completed_at, '')) + "
            "COALESCE((SELECT SUM(length(COALESCE(metric, '')) + "
            "length(COALESCE(statistic, '')) + length(COALESCE(unit, '')) + 64) "
            "FROM metric_points WHERE metric_points.trial_id=t.trial_id), 0)"
            "), 0) FROM trials t WHERE t.run_id=?",
            (run_id,),
        ).fetchone()
        if trial_count > MAX_REMOTE_TRIALS:
            raise ValueError(
                "remote Run projection exceeds its bounded Trial envelope: "
                f"trials={trial_count}/{MAX_REMOTE_TRIALS}"
            )
        if trial_bytes > MAX_REMOTE_TRIAL_BYTES:
            raise ValueError(
                "remote Run projection exceeds its bounded Trial envelope: "
                f"trial bytes={trial_bytes}/{MAX_REMOTE_TRIAL_BYTES}"
            )
        trials = connection.execute(
            "SELECT trial_id, status, workload_kind, workload_config_json, "
            "selection_manifest_json, started_at, completed_at "
            "FROM trials WHERE run_id=? ORDER BY trial_id",
            (run_id,),
        ).fetchall()
        payload = {
            "schema_version": CURRENT_SCHEMA_VERSION,
            "run": {
                "run_id": run_id,
                "status": run[0],
                "started_at": run[3],
                "completed_at": run[4],
            },
            "target": {
                "model": target.get("model"),
                "protocol": _binding_kind(target.get("protocol")),
            },
            "dataset": {
                "reader": _binding_kind(dataset.get("reader"))
                or dataset.get("format"),
                "adapter": _binding_kind(dataset.get("adapter")),
                "builder": _binding_kind(dataset.get("builder")),
            },
            "manifest": json.loads(run[2]),
            "trials": [
                {
                    "trial_id": row[0],
                    "status": row[1],
                    "workload_kind": row[2],
                    "workload_config": json.loads(row[3]),
                    "selection": json.loads(row[4]) if row[4] else None,
                    "summary": load_summary_from_metric_points(connection, row[0]),
                    "started_at": row[5],
                    "completed_at": row[6],
                }
                for row in trials
            ],
            "sweep_points": None,
        }
        facts = (
            fact
            for evidence in iter_sweep_point_evidence(database, run_id=run_id)
            for fact in remote_metric_facts(evidence)
        )
        stream_json_array_outbox(
            connection,
            run_id,
            outbox_kinds,
            payload,
            facts,
            max_facts=MAX_REMOTE_SWEEP_POINT_FACTS,
            max_bytes=MAX_REMOTE_SWEEP_POINT_BYTES,
            chunk_bytes=REMOTE_OUTBOX_CHUNK_BYTES,
        )
