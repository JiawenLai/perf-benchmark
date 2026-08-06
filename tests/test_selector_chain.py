from __future__ import annotations

import asyncio
import gc
import logging
import tracemalloc
from dataclasses import replace
from pathlib import Path

import pytest

from perf_benchmark.application.selection_assembly import (
    configured_selection_assembly as SelectionAssemblyService,
)
from perf_benchmark.config import SelectionConfigModel
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.io.readers import JsonlReader
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.pipeline.builders import IndependentRequestBuilder
from perf_benchmark.datasets.pipeline.allocation import (
    SelectionAllocator,
    TrialDescriptor,
    WarmupDemand,
)
from perf_benchmark.datasets.pipeline.feed import SqliteWorkloadFeed
from perf_benchmark.datasets.pipeline.selection_plugins import ORDERERS, SELECTORS
from perf_benchmark.core.models import FeedPlan
from perf_benchmark.core.plugins import PluginBinding


def _selected_ids(selection) -> list[str]:
    async def consume() -> list[str]:
        feed = SqliteWorkloadFeed(selection, FeedPlan(max_units=2, max_bytes=4096))
        result = []
        try:
            while batch := await feed.fetch_units_async():
                result.extend(item.unit_id for item in batch)
        finally:
            await feed.close()
        return result

    return asyncio.run(consume())


def test_selector_plugins_compose_through_disk_relations(
    tmp_path: Path, write_jsonl
) -> None:
    source = write_jsonl(
        "selector-chain.jsonl",
        (
            {
                "id": f"request-{index}",
                "messages": [{"role": "user", "content": str(index)}],
                "usage": {"prompt_tokens": index + 1, "completion_tokens": 1},
            }
            for index in range(6)
        ),
    )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), IndependentRequestBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "work"))
    config = SelectionConfigModel.model_validate(
        {
            "selectors": [
                {"kind": "input-token-range", "minimum": 2, "maximum": 5},
                {"kind": "first", "limit": 3},
            ],
            "orderer": {"kind": "preserve"},
        }
    )

    selection = SelectionAssemblyService(tmp_path / "selections", config).apply(
        prepared, run_id="selector-chain"
    )

    assert [binding["category"] for binding in selection.manifest.plugin_bindings] == [
        "orderer",
        "selector",
        "selector",
    ]
    assert [binding["order"] for binding in selection.manifest.plugin_bindings] == [0, 1, 2]
    assert _selected_ids(selection) == ["request-1", "request-2", "request-3"]
    assert [
        (item["plugin"], item["before_count"], item["after_count"])
        for item in selection.manifest.selector_diagnostics
    ] == [
        ("input-token-range", 6, 4),
        ("first", 4, 3),
    ]


def test_selection_apply_uses_only_frozen_plugin_bindings(
    tmp_path: Path, write_jsonl, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = write_jsonl(
        "frozen-selection.jsonl",
        ({"id": "request", "messages": [{"role": "user", "content": "hi"}]},),
    )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), IndependentRequestBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "work-frozen"))
    service = SelectionAssemblyService(
        tmp_path / "selections-frozen", SelectionConfigModel()
    )

    def fail_resolve(_name):
        raise AssertionError("Selection runtime must not resolve Plugin registries")

    monkeypatch.setattr(SELECTORS, "resolve", fail_resolve)
    monkeypatch.setattr(ORDERERS, "resolve", fail_resolve)

    assert service.apply(prepared, run_id="frozen").manifest.selected_count == 1


def test_selector_chain_warns_on_intermediate_shortage_and_finishes_diagnostics(
    tmp_path: Path, write_jsonl, caplog
) -> None:
    source = write_jsonl(
        "selector-shortage.jsonl",
        (
            {
                "id": f"request-{index}",
                "messages": [{"role": "user", "content": str(index)}],
                "usage": {"prompt_tokens": index + 1, "completion_tokens": 1},
            }
            for index in range(6)
        ),
    )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), IndependentRequestBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "work-shortage"))
    config = SelectionConfigModel.model_validate(
        {
            "measured_count": 4,
            "selectors": [
                {"kind": "first", "limit": 2},
                {"kind": "stable-random", "seed": 2024},
            ],
        }
    )

    with caplog.at_level(logging.WARNING):
        selection = SelectionAssemblyService(
            tmp_path / "selections-shortage", config
        ).apply(
            prepared, run_id="selector-shortage"
        )

    assert selection.manifest.selected_count == 2
    assert [item["plugin"] for item in selection.manifest.selector_diagnostics] == [
        "first",
        "stable-random",
    ]
    assert "selection.selectors[0]" in caplog.text
    assert "required_units=4" in caplog.text
    assert "after_count=2" in caplog.text


def test_selector_chain_warning_uses_full_run_requirement(
    tmp_path: Path, write_jsonl, caplog
) -> None:
    source = write_jsonl(
        "selector-total-requirement.jsonl",
        (
            {
                "id": f"request-{index}",
                "messages": [{"role": "user", "content": str(index)}],
                "usage": {"prompt_tokens": index + 1, "completion_tokens": 1},
            }
            for index in range(6)
        ),
    )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), IndependentRequestBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "work-total-shortage"))
    config = SelectionConfigModel.model_validate(
        {
            "measured_count": 4,
            "selectors": [{"kind": "input-token-range", "minimum": 2}],
        }
    )

    with caplog.at_level(logging.WARNING):
        selection = SelectionAssemblyService(
            tmp_path / "selections-total-shortage",
            config,
            required_units=6,
        ).apply(prepared, run_id="selector-total-shortage")

    assert selection.manifest.selected_count == 5
    assert "required_units=6" in caplog.text
    assert "after_count=5" in caplog.text


def test_composite_orderer_is_deterministic_and_preserves_candidate_set(
    tmp_path: Path, write_jsonl
) -> None:
    source = write_jsonl(
        "composite-order.jsonl",
        (
            {
                "id": f"request-{index}",
                "created": 10 if index < 3 else 20,
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(6)
        ),
    )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), IndependentRequestBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "work-composite"))
    config = SelectionConfigModel.model_validate(
        {
            "orderer": {
                "kind": "composite",
                "keys": [
                    {"kind": "historical-start-time", "direction": "descending"},
                    {"kind": "stable-random", "seed": 2024},
                ],
            }
        }
    )
    service = SelectionAssemblyService(tmp_path / "selections-composite", config)

    first = _selected_ids(service.apply(prepared, run_id="composite-1"))
    second = _selected_ids(service.apply(prepared, run_id="composite-2"))

    assert first == second
    assert set(first) == {f"request-{index}" for index in range(6)}
    assert set(first[:3]) == {"request-3", "request-4", "request-5"}


def test_allocator_freezes_rank_references_and_unit_id_hashes(
    tmp_path: Path, write_jsonl
) -> None:
    source = write_jsonl(
        "allocation-identity.jsonl",
        (
            {
                "id": f"request-{index}",
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(4)
        ),
    )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), IndependentRequestBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "work-allocation"))
    selection = SelectionAssemblyService(
        tmp_path / "selections-allocation", SelectionConfigModel()
    ).apply(prepared, run_id="allocation-identity")
    allocator = SelectionAllocator(measured_count=2)
    ranges = allocator.allocate(
        [TrialDescriptor("trial", 1)],
        [WarmupDemand("trial", 1)],
        eligible_count=selection.manifest.selected_count,
    )

    frozen = allocator.freeze(selection, ranges)
    repeated = allocator.freeze(selection, ranges)
    renamed = allocator.freeze(
        selection,
        replace(
            ranges,
            allocations=(replace(ranges.allocations[0], trial_id="another-run-trial"),),
        ),
    )

    assert frozen.allocations[0].warmup_ids_hash == (
        "f5b09d2c4d5999c4ca15fb5040c3b5e6d3ac705077cb00a9547577f437797695"
    )
    assert frozen.allocations[0].measured_ids_hash == (
        "490cd1eb4239be7f410b25f4a6a12e0094110e3220986a4a0bf592b3650fa88c"
    )
    assert frozen.allocation_hash == repeated.allocation_hash
    assert frozen.allocation_hash == renamed.allocation_hash


def test_allocator_reports_selector_diagnostics_and_exact_shortfall(
    tmp_path: Path, write_jsonl
) -> None:
    source = write_jsonl(
        "allocation-shortfall.jsonl",
        (
            {
                "id": f"request-{index}",
                "messages": [{"role": "user", "content": str(index)}],
                "usage": {"prompt_tokens": index + 1, "completion_tokens": 1},
            }
            for index in range(5)
        ),
    )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), IndependentRequestBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "work-shortfall"))
    selection = SelectionAssemblyService(
        tmp_path / "selections-shortfall",
        SelectionConfigModel.model_validate(
            {"selectors": [{"kind": "input-token-range", "minimum": 4}]}
        ),
    ).apply(prepared, run_id="allocation-shortfall")

    with pytest.raises(ValueError) as captured:
        SelectionAllocator(measured_count=3).allocate_selection(
            selection,
            [TrialDescriptor("trial-1", 1)],
            [WarmupDemand("trial-1", 1)],
            input_condition="input_tokens>=4",
        )

    message = str(captured.value)
    assert "trial-1" in message and "input_tokens>=4" in message
    assert "input-token-range:5->2" in message
    assert "warmup=1" in message and "measured=3" in message
    assert "eligible=2" in message and "shortfall=2" in message
    assert "reduce selection.measured_count" in message


def test_selector_chain_python_memory_is_flat_across_candidate_staircase(
    tmp_path: Path, write_jsonl
) -> None:
    prepared_sets = []
    for count in (128, 8192):
        source = write_jsonl(
            f"memory-{count}.jsonl",
            (
                {
                    "id": f"request-{index}",
                    "messages": [{"role": "user", "content": str(index)}],
                }
                for index in range(count)
            ),
        )
        prepared_sets.append(
            DatasetPipeline(
                JsonlReader(), OpenAIMessagesNormalizer(), IndependentRequestBuilder()
            ).prepare(
                source,
                DatasetPrepareConfig(
                    work_dir=tmp_path / f"work-memory-{count}", ingest_batch_rows=128
                ),
            )
        )
    peaks = []
    for count, prepared in zip((128, 8192), prepared_sets):
        service = SelectionAssemblyService(
            tmp_path / f"selections-memory-{count}",
            SelectionConfigModel.model_validate(
                {"selectors": [{"kind": "stable-random", "seed": 2024}]}
            ),
        )
        gc.collect()
        tracemalloc.start()
        service.apply(prepared, run_id=f"memory-{count}")
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        peaks.append(peak)

    assert peaks[1] <= peaks[0] + 512 * 1024


def test_per_group_quota_consumes_the_previous_selector_relation(
    tmp_path: Path, write_jsonl
) -> None:
    source = write_jsonl(
        "group-chain.jsonl",
        (
            {
                "id": f"{user}-{index}",
                "token_name": user,
                "messages": [{"role": "user", "content": f"{user}-{index}"}],
                "usage": {"prompt_tokens": index + 1, "completion_tokens": 1},
            }
            for user in ("a", "b")
            for index in range(3)
        ),
    )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), IndependentRequestBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "work-groups"))
    config = SelectionConfigModel.model_validate(
        {
            "selectors": [
                {"kind": "input-token-range", "minimum": 2},
                {
                    "kind": "per-group-quota",
                    "per_group_count": 1,
                    "group_field": "user_key",
                    "seed": 2024,
                },
            ]
        }
    )

    selection = SelectionAssemblyService(tmp_path / "selections-groups", config).apply(
        prepared, run_id="group-chain"
    )

    assert selection.manifest.selected_count == 2
    assert [
        (item["before_count"], item["after_count"])
        for item in selection.manifest.selector_diagnostics
    ] == [(6, 4), (4, 2)]


def test_fixed_workflow_rejects_orderer_that_changes_candidate_set(
    tmp_path: Path, write_jsonl
) -> None:
    source = write_jsonl(
        "invalid-orderer.jsonl",
        (
            {"id": f"request-{index}", "messages": [{"role": "user", "content": "hi"}]}
            for index in range(2)
        ),
    )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), IndependentRequestBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "work-invalid-orderer"))
    service = SelectionAssemblyService(
        tmp_path / "selections-invalid-orderer", SelectionConfigModel()
    )

    def drop_one(connection, selection_id, _config) -> None:
        connection.execute(
            "INSERT INTO selection_items(selection_id, rank, unit_id) "
            "SELECT ?, 0, unit_id FROM candidates ORDER BY unit_id LIMIT 1",
            (selection_id,),
        )

    service.plan = replace(
        service.plan,
        bindings=(
            PluginBinding("orderer", "invalid", "1", factory=drop_one),
            *service.plan.bindings[1:],
        ),
    )

    with pytest.raises(ValueError, match="Orderer.*candidate set"):
        service.apply(prepared, run_id="invalid-orderer")
