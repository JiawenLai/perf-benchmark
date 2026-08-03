from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.results.projection import TrialProjection, TrialProjectionRequest
from perf_benchmark.results.schema import PROJECTION_CONTRACT_VERSION, ResultDatabase


def add_reproject_arguments(subparsers) -> None:
    parser = subparsers.add_parser("reproject")
    parser.add_argument("--db", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--dry-run", action="store_true")


def run_reproject(args) -> int:
    path = Path(args.db)
    if not path.is_file():
        raise ValueError(f"result database does not exist: {path}")
    database = ResultDatabase(path)
    with database.connect() as connection:
        if connection.execute("SELECT 1 FROM runs WHERE run_id=?", (args.run_id,)).fetchone() is None:
            raise ValueError(f"unknown run: {args.run_id}")
        rows = connection.execute(
            "SELECT trial_id, status, measured_start_ns, measured_end_ns, diagnostics_json, "
            "projection_formula_version, projection_contract_version "
            "FROM trials WHERE run_id=? ORDER BY rowid",
            (args.run_id,),
        ).fetchall()
    trials, requests = [], []
    for trial_id, status, start_ns, end_ns, diagnostics, old_formula, contract in rows:
        if (
            status != "completed" or not isinstance(start_ns, int)
            or not isinstance(end_ns, int) or end_ns <= start_ns
        ):
            raise ValueError(f"trial is not reprojectable: {trial_id}")
        if contract != PROJECTION_CONTRACT_VERSION:
            raise ValueError(f"unsupported projection contract for trial: {trial_id}")
        parsed_diagnostics = json.loads(diagnostics) if diagnostics else {}
        if not isinstance(parsed_diagnostics, Mapping):
            raise ValueError(f"invalid diagnostics for trial: {trial_id}")
        duration_ns = end_ns - start_ns
        requests.append(TrialProjectionRequest(trial_id, duration_ns, parsed_diagnostics, False))
        trials.append({
            "trial_id": trial_id,
            "from_formula_version": old_formula,
            "to_formula_version": FORMULA_VERSION,
            "duration_ns": duration_ns,
        })
    if not args.dry_run:
        projection = TrialProjection(database)
        for request in requests:
            projection.project(request)
    print(json.dumps({"dry_run": args.dry_run, "run_id": args.run_id, "trials": trials}))
    return 0
