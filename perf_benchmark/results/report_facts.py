"""Dedicated persisted facts exposed to report renderers."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from typing import Any, NamedTuple

from perf_benchmark.core.diagnostics import redacted_error, sanitize_persisted


class ReportFacts(NamedTuple):
    run: Mapping[str, Any]
    trial: Mapping[str, Any]
    scheduling: tuple[Mapping[str, Any], ...]


class ReportFactIdentity(NamedTuple):
    trial_id: str
    prepared_dataset_identity: str
    prepared_workload_identity: str
    allocation_hash: str
    scheduling_count: int


def read_report_facts(
    connection: sqlite3.Connection, run_id: str, trial_id: str
) -> ReportFacts:
    run = connection.execute(
        "SELECT preparation_execution_id, prepared_dataset_identity, route_facts_json, "
        "component_graph_hash, diagnostics_json, population_json, error FROM runs WHERE run_id=?",
        (run_id,),
    ).fetchone()
    trial = connection.execute(
        "SELECT selection_id, prepared_dataset_identity, prepared_workload_identity, "
        "selected_ids_hash, selection_policy_identity, "
        "selection_diagnostics_json, workload_view, context_mode, turn_shape, "
        "selection_policy_json, selection_demand_json, candidate_token_index_identity, "
        "population_json, input_condition_json, output_tokens, eligible_count, "
        "required_units, allocation_hash, warmup_rank_start, warmup_rank_count, "
        "warmup_ids_hash, measured_rank_start, measured_rank_count, measured_ids_hash "
        "FROM trials WHERE run_id=? AND trial_id=?",
        (run_id, trial_id),
    ).fetchone()
    if run is None or trial is None:
        raise KeyError(f"persisted report facts not found: {run_id!r}/{trial_id!r}")
    run_facts = {
        "preparation_execution_id": run[0], "prepared_dataset_identity": run[1],
        "route": _object(run[2]), "component_graph_hash": run[3],
        "diagnostics": _object(run[4]), "population": _object(run[5]),
        "error": redacted_error(RuntimeError(str(run[6]))) if run[6] is not None else None,
        "artifacts": tuple(
            {"kind": row[0], "identity": row[1], "selected_ids_hash": row[2]}
            for row in connection.execute(
                "SELECT kind, identity, selected_ids_hash FROM run_artifacts "
                "WHERE run_id=? ORDER BY kind, identity", (run_id,)
            )
        ),
    }
    trial_facts = {
        "selection_id": trial[0], "prepared_dataset_identity": trial[1],
        "prepared_workload_identity": trial[2],
        "selected_ids_hash": trial[3], "selection_policy_identity": trial[4],
        "selection_diagnostics": _array(trial[5]), "workload_view": trial[6],
        "context_mode": trial[7], "turn_shape": trial[8],
        "selection_policy": _object(trial[9]), "selection_demand": _object(trial[10]),
        "candidate_token_index_identity": trial[11], "population": _object(trial[12]),
        "input_condition": sanitize_persisted(json.loads(trial[13])), "output_tokens": trial[14],
        "eligible_count": trial[15], "required_units": trial[16],
        "allocation": {
            "allocation_hash": trial[17],
            "warmup": {"rank_start": trial[18], "count": trial[19], "ids_hash": trial[20]},
            "measured": {"rank_start": trial[21], "count": trial[22], "ids_hash": trial[23]},
        },
    }
    scheduling = tuple(
        {"execution": row[0], "contract_version": row[1], "policy": _object(row[2]),
         "policy_hash": row[3]}
        for row in connection.execute(
            "SELECT execution, contract_version, policy_json, policy_hash FROM scheduling_facts "
            "WHERE trial_id=? ORDER BY execution", (trial_id,)
        )
    )
    return ReportFacts(run_facts, trial_facts, scheduling)


def read_report_fact_identities(
    connection: sqlite3.Connection, trial_ids: tuple[str, ...]
) -> tuple[ReportFactIdentity, ...]:
    if len(set(trial_ids)) != len(trial_ids):
        raise ValueError("report fact identities require unique Trial IDs")
    if not trial_ids:
        return ()
    placeholders = ",".join("?" for _ in trial_ids)
    rows = {}
    for start in range(0, len(trial_ids), 500):
        chunk = trial_ids[start : start + 500]
        placeholders = ",".join("?" for _ in chunk)
        rows.update(
            {
                row[0]: ReportFactIdentity(*row)
                for row in connection.execute(
                    "SELECT t.trial_id, r.prepared_dataset_identity, "
                    "t.prepared_workload_identity, "
                    "t.allocation_hash, COUNT(s.execution) FROM trials t "
                    "JOIN runs r ON r.run_id=t.run_id "
                    "LEFT JOIN scheduling_facts s ON s.trial_id=t.trial_id "
                    f"WHERE t.trial_id IN ({placeholders}) GROUP BY t.trial_id",
                    chunk,
                )
            }
        )
    missing = tuple(trial_id for trial_id in trial_ids if trial_id not in rows)
    if missing:
        raise KeyError(f"persisted report facts not found: {', '.join(missing)}")
    return tuple(rows[trial_id] for trial_id in trial_ids)


def _object(value: str) -> Mapping[str, Any]:
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        raise ValueError("report JSON value must be an object")
    return sanitize_persisted(parsed)


def _array(value: str) -> tuple[Mapping[str, Any], ...]:
    parsed = json.loads(value)
    if not isinstance(parsed, list) or not all(isinstance(item, Mapping) for item in parsed):
        raise ValueError("report JSON value must be an array of objects")
    return tuple(sanitize_persisted(item) for item in parsed)
