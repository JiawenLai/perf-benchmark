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
    if not outbox_kinds:
        complete_run_facts(database, run_id)
        return
    with database.connect() as connection:
        _require_complete_trials(connection, run_id, "project")
        if connection.execute(
            "SELECT COUNT(*) FROM trials WHERE run_id=? AND NOT EXISTS ("
            "SELECT 1 FROM metric_points WHERE metric_points.trial_id=trials.trial_id)",
            (run_id,),
        ).fetchone()[0]:
            raise RuntimeError("cannot project a run with incomplete trials")
        connection.execute(
            "UPDATE runs SET status='completed', "
            "completed_at=COALESCE(completed_at, CURRENT_TIMESTAMP) WHERE run_id=?",
            (run_id,),
        )
        run = connection.execute(
            "SELECT status, effective_config_json, preparation_execution_id, "
            "prepared_dataset_identity, route_facts_json, component_graph_hash, "
            "diagnostics_json, population_json, started_at, completed_at "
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
            "length(COALESCE(t.selection_id, '')) + "
            "length(COALESCE(t.prepared_workload_identity, '')) + "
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
            "selection_id, prepared_dataset_identity, prepared_workload_identity, "
            "selected_ids_hash, allocation_hash, "
            "warmup_rank_start, warmup_rank_count, warmup_ids_hash, "
            "measured_rank_start, measured_rank_count, measured_ids_hash, "
            "selection_policy_identity, selection_diagnostics_json, workload_view, context_mode, "
            "turn_shape, selection_policy_json, selection_demand_json, "
            "candidate_token_index_identity, population_json, input_condition_json, "
            "output_tokens, eligible_count, required_units, started_at, completed_at "
            "FROM trials WHERE run_id=? ORDER BY trial_id",
            (run_id,),
        ).fetchall()
        payload = {
            "schema_version": CURRENT_SCHEMA_VERSION,
            "run": {
                "run_id": run_id,
                "status": run[0],
                "effective_config": effective_config,
                "started_at": run[8],
                "completed_at": run[9],
            },
            "target": {
                "model": target.get("model"),
                "protocol": _binding_kind(target.get("protocol")),
            },
            "dataset": {
                "format": dataset.get("format"),
            },
            "run_facts": {
                "preparation_execution_id": run[2],
                "prepared_dataset_identity": run[3],
                "route": json.loads(run[4]),
                "component_graph_hash": run[5],
                "diagnostics": json.loads(run[6]),
                "population": json.loads(run[7]),
                "artifacts": [
                    {"kind": row[0], "identity": row[1], "selected_ids_hash": row[2]}
                    for row in connection.execute(
                        "SELECT kind, identity, selected_ids_hash FROM run_artifacts WHERE run_id=? ORDER BY kind, identity",
                        (run_id,),
                    )
                ],
            },
            "trials": [
                {
                    "trial_id": row[0],
                    "status": row[1],
                    "workload_kind": row[2],
                    "workload_config": json.loads(row[3]),
                    "selection": (
                        {
                            "selection_id": row[4],
                            "prepared_dataset_identity": row[5],
                            "prepared_workload_identity": row[6],
                            "selected_ids_hash": row[7],
                            "allocation_hash": row[8],
                            "warmup": {"rank_start": row[9], "count": row[10], "ids_hash": row[11]},
                            "measured": {"rank_start": row[12], "count": row[13], "ids_hash": row[14]},
                            "selection_policy_identity": row[15],
                            "selection_diagnostics": json.loads(row[16]),
                            "workload_view": row[17],
                            "context_mode": row[18],
                            "turn_shape": row[19],
                            "selection_policy": json.loads(row[20]),
                            "selection_demand": json.loads(row[21]),
                            "candidate_token_index_identity": row[22],
                            "population": json.loads(row[23]),
                            "input_condition": json.loads(row[24]),
                            "output_tokens": row[25],
                            "eligible_count": row[26],
                            "required_units": row[27],
                        }
                        if row[4]
                        else None
                    ),
                    "scheduling": [
                        {
                            "execution": scheduling[0],
                            "contract_version": scheduling[1],
                            "policy": json.loads(scheduling[2]),
                            "policy_hash": scheduling[3],
                        }
                        for scheduling in connection.execute(
                            "SELECT execution, contract_version, policy_json, policy_hash "
                            "FROM scheduling_facts WHERE trial_id=? ORDER BY execution",
                            (row[0],),
                        )
                    ],
                    "summary": load_summary_from_metric_points(connection, row[0]),
                    "diagnostics": json.loads(
                        connection.execute(
                            "SELECT COALESCE(diagnostics_json, '{}') FROM trials WHERE trial_id=?",
                            (row[0],),
                        ).fetchone()[0]
                    ),
                    "started_at": row[28],
                    "completed_at": row[29],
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


def complete_run_facts(database: ResultDatabase, run_id: str) -> None:
    with database.connect() as connection:
        _require_complete_trials(connection, run_id, "complete")
        row = connection.execute("SELECT status FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None or row[0] not in {"running", "completed"}:
            raise RuntimeError(f"cannot complete unknown or terminal run {run_id!r}")
        if row[0] == "running":
            connection.execute(
                "UPDATE runs SET status='completed', "
                "completed_at=COALESCE(completed_at, CURRENT_TIMESTAMP) WHERE run_id=?",
                (run_id,),
            )


def _require_complete_trials(connection, run_id: str, operation: str) -> None:
    incomplete = connection.execute(
        "SELECT COUNT(*) FROM trials WHERE run_id=? AND status != 'completed'", (run_id,)
    ).fetchone()[0]
    if not incomplete:
        return
    connection.execute(
        "UPDATE runs SET status='interrupted', completed_at=CURRENT_TIMESTAMP, "
        "error=COALESCE(error, ?) WHERE run_id=?",
        (f"run contains {incomplete} incomplete Trial(s)", run_id),
    )
    connection.commit()
    raise RuntimeError(f"cannot {operation} a run with incomplete trials")
