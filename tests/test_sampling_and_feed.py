from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import time
from pathlib import Path

from perf_benchmark.application.selection_assembly import (
    configured_selection_assembly as SelectionAssemblyService,
)
from perf_benchmark.config import SelectionConfigModel
from perf_benchmark.core.models import FeedPlan
from perf_benchmark.datasets.pipeline.builders import IndependentRequestBuilder
from perf_benchmark.datasets.pipeline.feed import ParquetWorkloadFeed
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.io.readers import DirectoryReader, JsonlReader


def _prepared(tmp_path: Path, write_jsonl, count: int = 12):
    rows = [
        {
            "id": f"request-{index:02d}",
            "created": 1000 + index,
            "usage": {"prompt_tokens": index + 1, "completion_tokens": index + 2},
            "messages": [{"role": "user", "content": str(index)}],
        }
        for index in range(count)
    ]
    source = write_jsonl("requests.jsonl", rows)
    return DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), IndependentRequestBuilder()
    ).prepare(
        source,
        DatasetPrepareConfig(work_dir=tmp_path / "work", ingest_batch_rows=3),
    )


def _selected_units(selection, *, rank_start=0, rank_count=None):
    async def consume():
        feed = ParquetWorkloadFeed(
            selection,
            FeedPlan(rank_start=rank_start, rank_count=rank_count, max_units=2, max_bytes=4096),
        )
        result = []
        try:
            while batch := await feed.fetch_units_async():
                result.extend(batch)
        finally:
            await feed.close()
        return result

    return asyncio.run(consume())


def _selected_ids(selection, *, rank_start=0, rank_count=None) -> list[str]:
    return [
        unit.unit_id
        for unit in _selected_units(selection, rank_start=rank_start, rank_count=rank_count)
    ]


def test_random_selection_is_deterministic_and_unique(tmp_path: Path, write_jsonl) -> None:
    prepared = _prepared(tmp_path, write_jsonl)
    service = SelectionAssemblyService(
        tmp_path / "selections",
        SelectionConfigModel(
            selectors=(
                {"kind": "stable-random", "seed": 2024},
                {"kind": "first", "limit": 5},
            )
        ),
    )

    first = service.apply(prepared, run_id="run-1")
    second = service.apply(prepared, run_id="run-2")

    assert _selected_ids(first) == _selected_ids(second)
    assert len(set(_selected_ids(first))) == 5
    assert first.manifest.selected_ids_hash == second.manifest.selected_ids_hash


def test_historical_orderer_uses_request_time(tmp_path: Path, write_jsonl) -> None:
    prepared = _prepared(tmp_path, write_jsonl, count=4)
    selection = SelectionAssemblyService(
        tmp_path / "selections",
        SelectionConfigModel(orderer={"kind": "historical-start-time"}),
    ).apply(prepared, run_id="run-history")

    assert _selected_ids(selection) == [
        "request-00",
        "request-01",
        "request-02",
        "request-03",
    ]


def test_historical_earliest_selector_selects_before_ordering(tmp_path: Path, write_jsonl) -> None:
    prepared = _prepared(tmp_path, write_jsonl, count=4)
    with sqlite3.connect(prepared.store_uri) as connection:
        connection.execute(
            """
            UPDATE workload_units SET historical_start_ns = CASE unit_id
              WHEN 'request-00' THEN 300
              WHEN 'request-01' THEN 200
              WHEN 'request-02' THEN 100
              ELSE 400 END
            """
        )
    service = SelectionAssemblyService(
        tmp_path / "selections",
        SelectionConfigModel(
            selectors=({"kind": "first", "limit": 2},),
            orderer={"kind": "historical-start-time"},
        ),
    )
    selection = service.apply(prepared, run_id="run-earliest")
    repeated = service.apply(prepared, run_id="run-earliest-repeat")

    assert _selected_ids(selection) == _selected_ids(repeated) == ["request-02", "request-01"]
    assert selection.selection_id == repeated.selection_id
    assert selection.manifest.selector_name == "first"
    assert selection.manifest.selected_ids_hash == repeated.manifest.selected_ids_hash


def test_first_selector_uses_orderer_rank_not_parallel_worker_completion(
    tmp_path: Path,
) -> None:
    source = tmp_path / "parallel-json"
    source.mkdir()
    for index in range(4):
        (source / f"{index:02d}.json").write_text(
            json.dumps(
                {
                    "id": f"request-{index}",
                    "created": 1000 + index,
                    "messages": [{"role": "user", "content": str(index)}],
                }
            ),
            encoding="utf-8",
        )

    normalizer = OpenAIMessagesNormalizer()
    normalize_json = normalizer.normalize_json
    workers_started = threading.Barrier(4)

    def delayed_normalize(raw_value, source_ref):
        workers_started.wait(timeout=2)
        file_index = int(Path(source_ref.removesuffix(":$")).stem)
        time.sleep((3 - file_index) * 0.01)
        return normalize_json(raw_value, source_ref)

    normalizer.normalize_json = delayed_normalize
    prepared = DatasetPipeline(DirectoryReader(), normalizer, IndependentRequestBuilder()).prepare(
        source,
        DatasetPrepareConfig(work_dir=tmp_path / "parallel-work", ingest_batch_rows=4),
    )

    with sqlite3.connect(prepared.store_uri) as connection:
        source_ordered_ids = [
            row[0]
            for row in connection.execute("SELECT unit_id FROM workload_units ORDER BY source_rank")
        ]
    assert source_ordered_ids == [f"request-{index}" for index in range(4)]

    selection = SelectionAssemblyService(
        tmp_path / "parallel-selections",
        SelectionConfigModel(
            selectors=({"kind": "first", "limit": 2},),
            orderer={"kind": "preserve"},
        ),
    ).apply(prepared, run_id="parallel-first")

    assert _selected_ids(selection) == ["request-0", "request-1"]


def test_historical_earliest_requires_enough_timestamped_units(
    tmp_path: Path, write_jsonl, caplog
) -> None:
    prepared = _prepared(tmp_path, write_jsonl, count=3)
    with sqlite3.connect(prepared.store_uri) as connection:
        connection.execute(
            "UPDATE workload_units SET historical_start_ns = NULL WHERE unit_id = 'request-02'"
        )
    selection = SelectionAssemblyService(
        tmp_path / "selections",
        SelectionConfigModel(
            measured_count=3,
            selectors=({"kind": "historical-earliest", "limit": 3},),
        ),
    ).apply(prepared, run_id="run-earliest-deficit")

    assert selection.manifest.selected_count == 2
    assert "required_units=3 after_count=2" in caplog.text


def test_first_n_selection_warns_when_limit_exceeds_candidates(
    tmp_path: Path, write_jsonl, caplog
) -> None:
    prepared = _prepared(tmp_path, write_jsonl, count=3)

    service = SelectionAssemblyService(
        tmp_path / "selections",
        SelectionConfigModel(
            measured_count=4,
            selectors=({"kind": "first", "limit": 4},),
        ),
    )
    selection = service.apply(prepared, run_id="run-too-large")

    assert selection.manifest.selected_count == 3
    assert "required_units=4 after_count=3" in caplog.text


def test_random_order_is_deterministic(tmp_path: Path, write_jsonl) -> None:
    prepared = _prepared(tmp_path, write_jsonl, count=8)
    service = SelectionAssemblyService(
        tmp_path / "selections",
        SelectionConfigModel(orderer={"kind": "stable-random", "seed": 99}),
    )

    first = service.apply(prepared, run_id="random-order-1")
    second = service.apply(prepared, run_id="random-order-2")

    assert _selected_ids(first) == _selected_ids(second)
    assert _selected_ids(first) != [f"request-{index:02d}" for index in range(8)]


def test_per_group_quota_selects_at_most_n_units_per_user(tmp_path: Path, write_jsonl) -> None:
    rows = [
        {
            "id": f"{user}-{index}",
            "token_name": user,
            "conversation_id": f"{user}-conversation-{index}",
            "created": index,
            "messages": [{"role": "user", "content": f"{user}-{index}"}],
        }
        for user in ("a", "b", "c")
        for index in range(3)
    ]
    source = write_jsonl("grouped.jsonl", rows)
    from perf_benchmark.datasets.pipeline.builders import ConversationTraceBuilder

    prepared = DatasetPipeline(
        JsonlReader(),
        OpenAIMessagesNormalizer(),
        ConversationTraceBuilder(),
    ).prepare(
        source,
        DatasetPrepareConfig(work_dir=tmp_path / "group-work"),
    )

    selection = SelectionAssemblyService(
        tmp_path / "selections",
        SelectionConfigModel(
            selectors=(
                {
                    "kind": "per-group-quota",
                    "per_group_count": 1,
                    "group_field": "user_key",
                    "seed": 2024,
                },
            )
        ),
    ).apply(prepared, run_id="per-user-quota")

    units = _selected_units(selection)
    assert len(units) == 3
    assert {unit.user_key for unit in units} == {"a", "b", "c"}


def test_input_length_filter_is_a_selector_and_does_not_filter_output_tokens(
    tmp_path: Path, write_jsonl
) -> None:
    prepared = _prepared(tmp_path, write_jsonl, count=6)
    selection = SelectionAssemblyService(
        tmp_path / "selections",
        SelectionConfigModel(
            selectors=({"kind": "input-token-range", "minimum": 3, "maximum": 5},)
        ),
    ).apply(prepared, run_id="length-filter")

    assert _selected_ids(selection) == ["request-02", "request-03", "request-04"]
