import json

from perf_benchmark.results.metric_points import load_summary_from_metric_points
from perf_benchmark.results.evidence import iter_sweep_point_evidence
from perf_benchmark.results.schema import (
    CURRENT_SCHEMA_VERSION,
    ResultDatabase,
    canonical_json,
)


MAX_REMOTE_SWEEP_POINT_FACTS = 65_536
MAX_REMOTE_SWEEP_POINT_BYTES = 64 * 1024 * 1024
_SWEEP_POINT_JSON_OBJECT = (
    "json_object("
    "'point_id', p.scope_id, 'window', p.window, 'metric', p.metric, "
    "'statistic', p.statistic, 'value', p.value, 'unit', p.unit, "
    "'formula_version', p.formula_version, 'availability', p.availability, "
    "'unavailable_reason', p.unavailable_reason, "
    "'valid_sample_count', p.valid_sample_count, "
    "'expected_sample_count', p.expected_sample_count, "
    "'missing_sample_count', p.missing_sample_count)"
)
_SWEEP_POINT_FROM = (
    " FROM metric_points p JOIN trials t ON t.trial_id=p.trial_id "
    "WHERE p.scope='sweep-point' AND t.run_id=?"
)


def _binding_kind(value: object) -> object:
    return value.get("kind") if isinstance(value, dict) else value


def complete_run_projection(
    database: ResultDatabase,
    run_id: str,
    outbox_kinds: tuple[str, ...] = (),
) -> None:
    with database.connect() as connection:
        connection.execute(
            "UPDATE runs SET status='completed', "
            "completed_at=COALESCE(completed_at, CURRENT_TIMESTAMP) WHERE run_id=?",
            (run_id,),
        )
        if not outbox_kinds:
            return
        if connection.execute(
            "SELECT COUNT(*) FROM trials WHERE run_id=? "
            "AND (status != 'completed' OR NOT EXISTS ("
            "SELECT 1 FROM metric_points WHERE metric_points.trial_id=trials.trial_id))",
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
        for _evidence in iter_sweep_point_evidence(database, run_id=run_id):
            pass
        fact_count, encoded_bytes = connection.execute(
            "SELECT COUNT(*), COALESCE(SUM(length(CAST("
            + _SWEEP_POINT_JSON_OBJECT
            + " AS BLOB)) + 1), 1) + 1"
            + _SWEEP_POINT_FROM,
            (run_id,),
        ).fetchone()
        if fact_count > MAX_REMOTE_SWEEP_POINT_FACTS or encoded_bytes > MAX_REMOTE_SWEEP_POINT_BYTES:
            raise ValueError(
                "remote Sweep Point projection exceeds its bounded payload envelope: "
                f"facts={fact_count}/{MAX_REMOTE_SWEEP_POINT_FACTS}, "
                f"bytes={encoded_bytes}/{MAX_REMOTE_SWEEP_POINT_BYTES}"
            )
        base_json = canonical_json(payload)
        for kind in outbox_kinds:
            connection.execute(
                "INSERT INTO result_outbox(run_id, kind, payload_json) "
                "SELECT ?, ?, json_set(?, '$.sweep_points', json(COALESCE(("
                "SELECT json_group_array(json(item)) FROM (SELECT "
                + _SWEEP_POINT_JSON_OBJECT
                + " AS item "
                + _SWEEP_POINT_FROM
                + " ORDER BY p.scope_id, p.window, p.metric, p.statistic)), '[]'))) "
                "ON CONFLICT(run_id, kind) DO NOTHING",
                (run_id, kind, base_json, run_id),
            )
