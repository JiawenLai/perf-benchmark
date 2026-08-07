from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from perf_benchmark.application.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.config import (
    DatasetConfig,
    FixedActiveSessionsConfig,
    RecordedContextConfig,
    ZeroThinkTimeConfig,
)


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
    dataset = DatasetConfig(
        path=_source(tmp_path),
        profile="sharegpt-multi",
        conversation_partition={"kind": "conversation-key"},
        work_dir=tmp_path / "prepared",
    )
    workload = FixedActiveSessionsConfig(
        active_sessions=1,
        max_in_flight_requests=1,
        think_time=ZeroThinkTimeConfig(),
        context=RecordedContextConfig(),
    )

    with PreparedDatasetScope.acquire(dataset, workload) as prepared:
        with sqlite3.connect(prepared.store_uri) as connection:
            unit = connection.execute(
                "SELECT candidate_id, turn_count FROM workload_candidates"
            ).fetchone()
            turns = connection.execute(
                "SELECT ordinal, source_request_id FROM candidate_records ORDER BY ordinal"
            ).fetchall()

        assert prepared.manifest.normalized_count == 2
        assert prepared.manifest.unit_count == 1
        assert prepared.manifest.diagnostics.data_plane == "canonical-sqlite"
        assert unit == ("conversation-1", 2)
        assert turns == [(0, "conversation-1:0"), (1, "conversation-1:1")]
