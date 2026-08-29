from __future__ import annotations

import json
import sqlite3

import pytest

from result_facts_support import STEADY_POLICY, run_facts, trial_facts
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.facts import RunArtifactFacts, RunArtifactKind, RunFacts, RunProvenance
from perf_benchmark.results.report_facts import read_report_facts
from perf_benchmark.results.reports import ReportService
from perf_benchmark.results.run_projection import complete_run_projection
from perf_benchmark.results.schema import ResultDatabase


def _database(tmp_path):
    database = ResultDatabase(tmp_path / "facts.db")
    ingestion = PersistedFactIngestion(database)
    ingestion.begin_run(
        "run",
        effective_config={"target": {"model": "model-a"}, "dataset": {"format": "jsonl"}},
        run_facts=run_facts(route={"kind": "source", "output_kind": "chat"}),
    )
    ingestion.begin_trial(
        "trial",
        "run",
        workload_kind="fixed-concurrency",
        config={"concurrency": 2},
        projection_policy={"steady": STEADY_POLICY},
        trial_facts=trial_facts(),
    )
    ingestion.complete_trial("trial", diagnostics={"warning": "sanitized"})
    with database.connect() as connection:
        connection.execute(
            "INSERT INTO metric_points(trial_id, scope, scope_id, window, metric, statistic, "
            "value, unit, formula_version) VALUES ('trial', 'trial', '', 'overall', "
            "'request_throughput', 'value', 2, 'req/s', 'formula-v1')"
        )
    complete_run_projection(database, "run")
    return database


def test_report_reads_explicit_run_and_trial_facts(tmp_path):
    database = _database(tmp_path)
    report = ReportService(database.path).load_trial("trial")

    assert report.run_facts["prepared_dataset_identity"] == "dataset-1"
    assert report.trial_facts["prepared_workload_identity"] == "selection-1-workload"
    assert report.trial_facts["allocation"]["allocation_hash"] == "allocation-1"
    assert report.run_facts["population"]["source_rows"] == 1
    assert report.trial_facts["workload_view"] == "request"
    assert report.trial_facts["candidate_token_index_identity"] == "token-index-1"
    assert report.trial_facts["population"]["source_session_population"] == 1
    assert not hasattr(report, "manifest")
    html = ReportService(database.path).export("trial", "html", tmp_path / "report.html")
    contents = html.read_text(encoding="utf-8")
    assert "Run facts" in contents and "Trial facts" in contents
    assert "Run manifest" not in contents
    assert "数据集 Normalizer" not in contents


def test_remote_projection_contains_run_facts_without_manifest(tmp_path):
    database = _database(tmp_path)
    complete_run_projection(database, "run", ("remote",))
    with sqlite3.connect(database.path) as connection:
        payload = json.loads(
            connection.execute(
                "SELECT payload_json FROM result_outbox WHERE kind='remote'"
            ).fetchone()[0]
        )

    assert payload["run_facts"]["prepared_dataset_identity"] == "dataset-1"
    assert payload["trials"][0]["selection"]["prepared_dataset_identity"] == "dataset-1"
    assert payload["run_facts"]["population"]["accepted_canonical_records"] == 1
    assert payload["run_facts"]["provenance"] == {}
    assert payload["trials"][0]["selection"]["selection_demand"]["measured_count"] == 1
    assert payload["dataset"] == {"format": "jsonl"}
    assert "manifest" not in payload


def test_remote_projection_reads_persisted_provenance_without_workload_artifacts(tmp_path):
    database = ResultDatabase(tmp_path / "provenance.db")
    ingestion = PersistedFactIngestion(database)
    provenance = RunProvenance(
        plugin_bindings=({"plugin": "test", "api_key": "private-secret"},),
        graph_hash="graph-1",
        dataset_identity="dataset-plugin-1",
        data_fingerprint="dataset-1",
        protocol_fingerprint="protocol-1",
        runtime_fingerprint="runtime-1",
        global_seed=7,
    )
    ingestion.begin_run(
        "run",
        effective_config={"api_key": "private-secret"},
        run_facts=RunFacts(
            prepared_dataset_identity="dataset-1",
            route_facts={},
            component_graph_hash="graph-1",
            diagnostics={},
            artifacts=(RunArtifactFacts(RunArtifactKind.PREPARED_DATASET, "dataset-1"),),
            provenance=provenance,
        ),
    )
    ingestion.begin_trial(
        "trial",
        "run",
        workload_kind="fixed-concurrency",
        config={},
        projection_policy={"steady": STEADY_POLICY},
        trial_facts=trial_facts(),
    )
    ingestion.complete_trial("trial", diagnostics={})
    with database.connect() as connection:
        connection.execute(
            "INSERT INTO metric_points(trial_id, scope, scope_id, window, metric, statistic, "
            "value, unit, formula_version) VALUES ('trial', 'trial', '', 'overall', "
            "'request_throughput', 'value', 1, 'req/s', 'formula-v1')"
        )
    complete_run_projection(database, "run", ("remote",))
    with database.connect() as connection:
        payload = json.loads(
            connection.execute(
                "SELECT payload_json FROM result_outbox WHERE run_id='run' AND kind='remote'"
            ).fetchone()[0]
        )

    assert payload["run_facts"]["provenance"]["identity"] == provenance.identity
    assert "private-secret" not in json.dumps(payload)


def test_interrupted_report_keeps_sanitized_run_error(tmp_path):
    database = _database(tmp_path)
    with database.connect() as connection:
        connection.execute(
            "UPDATE runs SET status='interrupted', error=? WHERE run_id='run'",
            ("target failed credential=private-secret",),
        )
    output = ReportService(database.path).export(
        "trial", "html", tmp_path / "interrupted.html", include_interrupted=True
    )
    contents = output.read_text(encoding="utf-8")
    assert "RuntimeError (details redacted)" in contents
    assert "private-secret" not in contents


def test_report_fact_query_rejects_a_trial_from_another_run(tmp_path):
    database = _database(tmp_path)
    ingestion = PersistedFactIngestion(database)
    ingestion.begin_run("other", effective_config={}, run_facts=run_facts())

    with database.connect() as connection:
        with pytest.raises(KeyError, match="persisted report facts not found"):
            read_report_facts(connection, "other", "trial")
