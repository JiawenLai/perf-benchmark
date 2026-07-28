from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from perf_benchmark.application.tuner import AdaptiveSweepPlanner
from perf_benchmark.config import FixedConcurrencyConfig, SweepConfig
from perf_benchmark.datasets.pipeline.builders import IndependentRequestBuilder
from perf_benchmark.datasets.pipeline.cursor import WorkloadCursor
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.io.readers import JsonlReader
from perf_benchmark.datasets.pipeline.sampling import SamplingConfig, SamplingService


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


def _selected_ids(selection, *, rank_start=0, rank_count=None) -> list[str]:
    with WorkloadCursor(selection, rank_start=rank_start, rank_count=rank_count) as cursor:
        result = []
        while batch := cursor.fetch_units(max_units=2, max_bytes=4096):
            result.extend(item.unit_id for item in batch)
        return result


def test_adaptive_disjoint_cursor_reads_unique_units_for_capacity_path(
    tmp_path: Path, write_jsonl
) -> None:
    prepared = _prepared(tmp_path, write_jsonl, count=720)
    selection = SamplingService(tmp_path / "selections").apply(
        prepared,
        SamplingConfig(selector="all", orderer="preserve"),
        run_id="adaptive-disjoint-cursor",
    )
    sweep = SweepConfig(
        concurrencies=(1, 2, 4, 8, 16),
        trial_data_policy="disjoint",
        units_per_trial=(10, 20, 40, 80, 160),
        auto_tune=True,
    )
    planner = AdaptiveSweepPlanner(
        run_id="adaptive-disjoint-cursor",
        workload=FixedConcurrencyConfig(concurrency=1),
        sweep=sweep,
        selected_count=selection.manifest.selected_count,
    )

    seen = set()
    observed = []
    for passed in (True, True, True, True, False, False, True, False):
        plan = planner.next_plan()
        unit_ids = _selected_ids(
            selection,
            rank_start=plan.rank_start,
            rank_count=plan.rank_count,
        )
        assert len(unit_ids) == plan.rank_count
        assert seen.isdisjoint(unit_ids)
        seen.update(unit_ids)
        observed.append((plan.workload.concurrency, unit_ids[0], unit_ids[-1]))
        planner.record(plan, capacity_passed=passed)

    assert len(seen) == 640
    assert observed[-2] == (10, "request-430", "request-529")


def test_random_selection_is_deterministic_and_unique(tmp_path: Path, write_jsonl) -> None:
    prepared = _prepared(tmp_path, write_jsonl)
    service = SamplingService(tmp_path / "selections")
    config = SamplingConfig(
        selector="random-without-replacement",
        count=5,
        seed=2024,
        orderer="preserve",
    )

    first = service.apply(prepared, config, run_id="run-1")
    second = service.apply(prepared, config, run_id="run-2")

    assert _selected_ids(first) == _selected_ids(second)
    assert len(set(_selected_ids(first))) == 5
    assert first.manifest.selected_ids_hash == second.manifest.selected_ids_hash


def test_historical_orderer_uses_request_time(tmp_path: Path, write_jsonl) -> None:
    prepared = _prepared(tmp_path, write_jsonl, count=4)
    selection = SamplingService(tmp_path / "selections").apply(
        prepared,
        SamplingConfig(selector="all", orderer="historical-start-time"),
        run_id="run-history",
    )

    assert _selected_ids(selection) == [
        "request-00",
        "request-01",
        "request-02",
        "request-03",
    ]


def test_historical_earliest_selector_selects_before_ordering(
    tmp_path: Path, write_jsonl
) -> None:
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
    service = SamplingService(tmp_path / "selections")
    config = SamplingConfig(
        selector="historical-earliest", count=2, orderer="preserve"
    )
    selection = service.apply(
        prepared,
        config,
        run_id="run-earliest",
    )
    repeated = service.apply(prepared, config, run_id="run-earliest-repeat")

    assert _selected_ids(selection) == _selected_ids(repeated) == ["request-02", "request-01"]
    assert selection.manifest.selector_name == "historical-earliest"
    assert selection.manifest.selected_ids_hash == repeated.manifest.selected_ids_hash


def test_historical_earliest_requires_enough_timestamped_units(
    tmp_path: Path, write_jsonl
) -> None:
    prepared = _prepared(tmp_path, write_jsonl, count=3)
    with sqlite3.connect(prepared.store_uri) as connection:
        connection.execute(
            "UPDATE workload_units SET historical_start_ns = NULL WHERE unit_id = 'request-02'"
        )
    with pytest.raises(ValueError, match="only 2 eligible workload units"):
        SamplingService(tmp_path / "selections").apply(
            prepared,
            SamplingConfig(selector="historical-earliest", count=3),
            run_id="run-earliest-deficit",
        )


def test_cursor_fetches_bounded_batches_and_turns(tmp_path: Path, write_jsonl) -> None:
    prepared = _prepared(tmp_path, write_jsonl, count=5)
    selection = SamplingService(tmp_path / "selections").apply(
        prepared,
        SamplingConfig(selector="all", orderer="preserve"),
        run_id="run-cursor",
    )

    with WorkloadCursor(selection) as cursor:
        first = cursor.fetch_units(max_units=2, max_bytes=4096)
        second = cursor.fetch_units(max_units=2, max_bytes=4096)
        third = cursor.fetch_units(max_units=2, max_bytes=4096)

        assert [len(first), len(second), len(third)] == [2, 2, 1]
        assert all(
            unit.serialized_bytes is not None and unit.serialized_bytes > 0
            for unit in (*first, *second, *third)
        )
        assert cursor.fetch_units(max_units=2, max_bytes=4096) == []
        assert cursor.exhausted()


def test_cursor_rejects_a_single_unit_above_the_prefetch_bound(
    tmp_path: Path, write_jsonl
) -> None:
    prepared = _prepared(tmp_path, write_jsonl, count=1)
    selection = SamplingService(tmp_path / "selections").apply(
        prepared,
        SamplingConfig(selector="all", orderer="preserve"),
        run_id="run-oversize-unit",
    )

    with WorkloadCursor(selection) as cursor:
        with pytest.raises(MemoryError) as captured:
            cursor.fetch_units(max_units=1, max_bytes=1)

    message = str(captured.value)
    assert "unit_id='request-00'" in message
    assert "observed_mb=" in message
    assert "configured_mb=0.000000954" in message
    assert "messages" not in message


def test_cursor_rank_query_uses_selection_and_prepared_indexes(tmp_path: Path, write_jsonl) -> None:
    prepared = _prepared(tmp_path, write_jsonl, count=5)
    selection = SamplingService(tmp_path / "selections").apply(
        prepared,
        SamplingConfig(selector="all", orderer="preserve"),
        run_id="query-plan",
    )

    with WorkloadCursor(selection) as cursor:
        details = [
            row[3]
            for row in cursor.connection.execute(
                f"EXPLAIN QUERY PLAN {cursor._query}", cursor._params
            )
        ]

    assert any("selection_items" in item and "INDEX" in item for item in details)
    assert any("workload_units" in item and "INDEX" in item for item in details)
    assert all("USE TEMP B-TREE" not in item for item in details)


def test_cursor_attaches_prepared_cache_read_only(tmp_path: Path, write_jsonl) -> None:
    prepared = _prepared(tmp_path, write_jsonl, count=1)
    selection = SamplingService(tmp_path / "selections").apply(
        prepared,
        SamplingConfig(selector="all", orderer="preserve"),
        run_id="read-only-cache",
    )

    with WorkloadCursor(selection) as cursor:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            cursor.connection.execute("DELETE FROM prepared.workload_units")


def test_cycle_cursor_replays_rank_query_without_materializing_units(
    tmp_path: Path, write_jsonl
) -> None:
    prepared = _prepared(tmp_path, write_jsonl, count=2)
    selection = SamplingService(tmp_path / "selections").apply(
        prepared,
        SamplingConfig(selector="all", orderer="preserve"),
        run_id="run-cycle",
    )

    with WorkloadCursor(selection, cycle=True) as cursor:
        units = cursor.fetch_units(max_units=5, max_bytes=4096)

        assert [unit.unit_id for unit in units] == [
            "request-00",
            "request-01",
            "request-00",
            "request-01",
            "request-00",
        ]
        assert not cursor.exhausted()


def test_cycle_cursor_with_empty_rank_window_is_exhausted(tmp_path: Path, write_jsonl) -> None:
    prepared = _prepared(tmp_path, write_jsonl, count=2)
    selection = SamplingService(tmp_path / "selections").apply(
        prepared,
        SamplingConfig(selector="all", orderer="preserve"),
        run_id="run-empty-cycle",
    )

    with WorkloadCursor(selection, rank_count=0, cycle=True) as cursor:
        assert cursor.exhausted()
        assert cursor.fetch_units(max_units=2, max_bytes=4096) == []


def test_first_n_selection_rejects_oversubscription(tmp_path: Path, write_jsonl) -> None:
    prepared = _prepared(tmp_path, write_jsonl, count=3)

    service = SamplingService(tmp_path / "selections")
    try:
        service.apply(
            prepared,
            SamplingConfig(selector="first", count=4, orderer="preserve"),
            run_id="run-too-large",
        )
    except ValueError as error:
        assert "only 3 eligible workload units" in str(error)
    else:
        raise AssertionError("oversubscription must be rejected")


def test_random_order_is_deterministic(tmp_path: Path, write_jsonl) -> None:
    prepared = _prepared(tmp_path, write_jsonl, count=8)
    service = SamplingService(tmp_path / "selections")
    config = SamplingConfig(selector="all", orderer="random", seed=99)

    first = service.apply(prepared, config, run_id="random-order-1")
    second = service.apply(prepared, config, run_id="random-order-2")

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

    selection = SamplingService(tmp_path / "selections").apply(
        prepared,
        SamplingConfig(
            selector="per-group-quota",
            per_group_count=1,
            group_field="user_key",
            seed=2024,
            orderer="preserve",
        ),
        run_id="per-user-quota",
    )

    with WorkloadCursor(selection) as cursor:
        units = cursor.fetch_units(max_units=10, max_bytes=100_000)
    assert len(units) == 3
    assert {unit.user_key for unit in units} == {"a", "b", "c"}


def test_length_filters_are_applied_before_sampling(tmp_path: Path, write_jsonl) -> None:
    prepared = _prepared(tmp_path, write_jsonl, count=6)
    selection = SamplingService(tmp_path / "selections").apply(
        prepared,
        SamplingConfig(
            selector="all",
            orderer="preserve",
            input_tokens_min=3,
            input_tokens_max=5,
            output_tokens_min=4,
        ),
        run_id="length-filter",
    )

    assert _selected_ids(selection) == ["request-02", "request-03", "request-04"]
