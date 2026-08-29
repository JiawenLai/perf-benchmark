from __future__ import annotations

import json

from perf_benchmark.results.facts import (
    RunArtifactFacts,
    RunArtifactKind,
    RunFacts,
    RunProvenance,
)
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.schema import ResultDatabase


def _provenance() -> RunProvenance:
    return RunProvenance(
        plugin_bindings=(
            {
                "kind": "protocol",
                "plugin": "openai",
                "version": "1",
                "contract": "protocol/v1",
                "order": 0,
                "criticality": "required",
                "config": {"model": "test", "api_key": "secret", "prompt": "private"},
            },
        ),
        graph_hash="graph-1",
        dataset_identity="dataset-plugin-1",
        data_fingerprint="dataset-1",
        protocol_fingerprint="protocol-1",
        runtime_fingerprint="runtime-1",
        global_seed=42,
        cancellation_policy={
            "time": {"distribution": "constant", "value": "1s"},
        },
        retry_policy={
            "max_retries": 1,
            "reasons": ["policy_cancelled"],
        },
    )


def test_provenance_identity_is_deterministic_and_payload_free() -> None:
    first = _provenance()
    second = _provenance()
    assert first.identity == second.identity
    encoded = json.dumps(first.as_dict())
    assert "secret" not in encoded
    assert "private" not in encoded
    assert first.as_dict()["cancellation_policy"]["time"]["value"] == "1s"
    assert first.as_dict()["retry_policy"]["reasons"] == ["policy_cancelled"]


def test_provenance_is_persisted_and_readable_from_facts(tmp_path) -> None:
    database = ResultDatabase(tmp_path / "facts.db")
    ingestion = PersistedFactIngestion(database)
    provenance = _provenance()
    ingestion.begin_run(
        "run",
        effective_config={"seed": 42, "api_key": "secret"},
        run_facts=RunFacts(
            prepared_dataset_identity="dataset-1",
            route_facts={},
            component_graph_hash="graph-1",
            diagnostics={},
            artifacts=(RunArtifactFacts(RunArtifactKind.PREPARED_DATASET, "dataset-1"),),
            provenance=provenance,
        ),
    )
    with database.connect() as connection:
        raw = connection.execute("SELECT provenance_json FROM runs WHERE run_id='run'").fetchone()[
            0
        ]
        persisted = json.loads(raw)
    # The Run provenance is queryable without an in-memory RunSnapshot.
    assert persisted["identity"] == provenance.identity
    assert "secret" not in raw
    assert "private" not in raw
