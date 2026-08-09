from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from perf_benchmark.application.selection_assembly import (
    configured_selection_assembly as SelectionAssemblyService,
)
from perf_benchmark.application.dataset_preparation import prepare_application_dataset
from perf_benchmark.config import DatasetConfig
from perf_benchmark.core.models import FeedPlan
from perf_benchmark.datasets.pipeline.feed import ParquetWorkloadFeed
from perf_benchmark.datasets.selection_config import SelectionConfigModel
from perf_benchmark.scheduling.models import FixedConcurrencyConfig


def _prepared(
    tmp_path: Path, write_jsonl, count: int = 12, *, missing_created: int | None = None
):
    rows = [
        {
            "id": f"request-{index:02d}",
            "token_name": "test-user",
            "created": (
                None
                if missing_created == index
                else f"2026-08-07T00:00:{index:02d}Z"
            ),
            "usage": {"prompt_tokens": index + 1, "completion_tokens": index + 2},
            "messages": [{"role": "user", "content": str(index)}],
        }
        for index in range(count)
    ]
    source = write_jsonl("requests.jsonl", rows)
    return prepare_application_dataset(
        DatasetConfig(
            path=source,
            profile="openai-messages",
            work_dir=tmp_path / "work",
            ingest_batch_rows=3,
        ),
        FixedConcurrencyConfig(concurrency=1),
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
    service = SelectionAssemblyService(
        tmp_path / "selections",
        SelectionConfigModel(
            selectors=({"kind": "first", "limit": 2},),
            orderer={"kind": "historical-start-time"},
        ),
    )
    selection = service.apply(prepared, run_id="run-earliest")
    repeated = service.apply(prepared, run_id="run-earliest-repeat")

    assert _selected_ids(selection) == _selected_ids(repeated) == ["request-00", "request-01"]
    assert selection.selection_id == repeated.selection_id
    assert selection.manifest.selector_name == "first"
    assert selection.manifest.selected_ids_hash == repeated.manifest.selected_ids_hash


def test_first_selector_uses_orderer_rank_not_parallel_worker_completion(tmp_path: Path) -> None:
    source = tmp_path / "parallel.jsonl"
    source.write_text(
        "\n".join(
            json.dumps(
                {
                    "id": f"request-{index}",
                    "token_name": "test-user",
                    "created": f"2026-08-07T00:00:{index:02d}Z",
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                    "messages": [{"role": "user", "content": str(index)}],
                }
            )
            for index in range(4)
        )
        + "\n",
        encoding="utf-8",
    )

    prepared = prepare_application_dataset(
        DatasetConfig(path=source, profile="openai-messages", work_dir=tmp_path / "parallel-work", ingest_batch_rows=4),
        FixedConcurrencyConfig(concurrency=1),
    )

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
    with pytest.raises(ValueError, match="created must be an ISO-8601 timestamp"):
        _prepared(tmp_path, write_jsonl, count=3, missing_created=2)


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
    with pytest.raises(ValueError, match="required=4, available=3"):
        service.apply(prepared, run_id="run-too-large")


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
            "created": f"2026-08-07T00:00:{index:02d}Z",
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            "messages": [{"role": "user", "content": f"{user}-{index}"}],
        }
        for user in ("a", "b", "c")
        for index in range(3)
    ]
    source = write_jsonl("grouped.jsonl", rows)
    prepared = prepare_application_dataset(
        DatasetConfig(path=source, profile="openai-messages", work_dir=tmp_path / "group-work"),
        FixedConcurrencyConfig(concurrency=1),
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
    assert {unit.request.metadata["user_key"] for unit in units} == {"a", "b", "c"}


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
