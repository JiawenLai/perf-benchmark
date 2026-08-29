from __future__ import annotations

from support import dataset_plugin

import json
from pathlib import Path

from perf_benchmark.application.preparation.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.application.preparation.dataset_preparation import (
    resolve_dataset_preparation_route,
)
from perf_benchmark.config import DatasetConfig
from perf_benchmark.scheduling.specs import (
    FixedActiveSessionsConfig,
    RecordedContextConfig,
    ZeroThinkTimeConfig,
)
from perf_benchmark.datasets.preparation import PreparedDatasetStore
from perf_benchmark.core.models import WorkloadView
from perf_benchmark.datasets.preparation.construction import WorkloadConstruction


def _source(tmp_path: Path) -> Path:
    source = tmp_path / "sharegpt.json"
    source.write_text(
        json.dumps(
            [
                {
                    "id": "conversation-1",
                    "conversations": [
                        {"from": "human", "value": "first question"},
                        {"from": "gpt", "value": "first answer"},
                        {"from": "human", "value": "second question"},
                        {"from": "gpt", "value": "second answer"},
                    ],
                }
            ]
        ),
        encoding="utf-8",
    )
    return source


def test_sharegpt_recipe_builds_one_disk_backed_conversation(tmp_path: Path) -> None:
    dataset = dataset_plugin('sharegpt-dataset', 
        path=_source(tmp_path),
                work_dir=tmp_path / "prepared",
    )
    workload = FixedActiveSessionsConfig(
        active_sessions=1,
        max_in_flight_requests=1,
        think_time=ZeroThinkTimeConfig(),
        context=RecordedContextConfig(),
    )

    with PreparedDatasetScope.acquire(
        dataset.provider.config,
        workload,
        global_seed=2024,
        route=resolve_dataset_preparation_route(dataset.provider, workload),
        dataset_identity=dataset.manifest(),
    ) as prepared:
        reference = prepared.reference
        construction = WorkloadConstruction(WorkloadView.SESSION)
        candidate = tuple(
            PreparedDatasetStore.open_candidates(reference, construction)
        )[0]
        turns = tuple(
            PreparedDatasetStore.open_candidate_records(
                reference, construction, candidate.candidate_id
            )
        )
        assert prepared.facts.normalized_count == 2
        assert prepared.facts.unit_count == 1
        assert prepared.facts.diagnostics.data_plane == "canonical-parquet"
        assert candidate.candidate_id == "conversation-1"
        assert candidate.turn_count == 2
        assert [record.source_request_id for record in turns] == [
            "conversation-1:0",
            "conversation-1:1",
        ]
