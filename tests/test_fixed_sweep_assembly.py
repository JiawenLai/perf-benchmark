from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest

from perf_benchmark.application import _trial_preparation_manifest
from perf_benchmark.application.components import build_component_graph
from perf_benchmark.application.phase_execution import TrialPhaseExecutor
from perf_benchmark.application.trial_assembly import (
    DisabledWarmupPluginConfig,
    RequestCountWarmupPluginConfig,
    RequestRatioWarmupPluginConfig,
    SweepTrialPlannerPluginConfig,
    prepare_trial_run,
)
from perf_benchmark.config import (
    DatasetConfig,
    EffectiveConfig,
    FixedConcurrencyConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.core.runtime import RequestOutcome, RequestResult
from perf_benchmark.config.models import SelectionConfigModel
from perf_benchmark.core.models import CriteriaLogic
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.io.readers import JsonlReader
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.pipeline.builders import IndependentRequestBuilder
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.schema import ResultDatabase


def _prepared_length_data(tmp_path: Path, write_jsonl):
    source = write_jsonl(
        "length-sweep.jsonl",
        [
            {
                "id": f"{input_tokens}-{index}",
                "messages": [{"role": "user", "content": f"request-{index}"}],
                "max_tokens": original_output,
                "usage": {
                    "prompt_tokens": input_tokens,
                    "completion_tokens": original_output,
                },
            }
            for input_tokens, original_output in ((128, 7), (256, 9))
            for index in range(5)
        ],
    )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), IndependentRequestBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "prepared"))
    return source, prepared


def _assemble(source, prepared, tmp_path, *, selection, trials, warmup):
    workload = FixedConcurrencyConfig(concurrency=99)
    config = EffectiveConfig(
        target=TargetConfig(base_url="http://unused", model="model"),
        dataset=DatasetConfig(
            path=source, adapter={"kind": "openai-messages"}, work_dir=tmp_path / "work"
        ),
        selection=selection,
        workload=workload,
        trials=trials,
        warmup=warmup,
        results=ResultsConfig(database=tmp_path / "assembly-results.db", reporters=()),
    )
    trial_run = prepare_trial_run(
        prepared,
        run_id="run",
        work_dir=tmp_path / "assembly",
        selection=selection,
        workload=workload,
        trials=trials,
        warmup=warmup,
        capacity_criteria=(),
        capacity_logic=CriteriaLogic.ALL,
        component_graph=build_component_graph(config),
    )
    entries = []
    while (entry := trial_run.next_entry()) is not None:
        entries.append(entry)
    return trial_run, tuple(entries)


def test_fixed_sweep_descriptions_are_stable_and_allocator_owns_all_ranges(
    tmp_path: Path, write_jsonl
) -> None:
    source, prepared = _prepared_length_data(tmp_path, write_jsonl)
    trial_run, entries = _assemble(
        source,
        prepared,
        tmp_path,
        selection=SelectionConfigModel(
            measured_count_multiplier=2,
            measured_allocation="disjoint",
        ),
        trials=SweepTrialPlannerPluginConfig(concurrencies=(1, 3)),
        warmup=RequestCountWarmupPluginConfig(count=1, concurrency=1),
    )

    assert [entry.plan.trial_id for entry in entries] == [
        "run-trial-0001",
        "run-trial-0002",
    ]
    assert [entry.plan.workload.concurrency for entry in entries] == [1, 3]
    assert [entry.plan.allocation.measured.count for entry in entries] == [2, 6]
    assert [entry.plan.allocation.warmup.count for entry in entries] == [1, 1]
    assert [
        (
            entry.plan.allocation.warmup.start,
            entry.plan.allocation.measured.start,
        )
        for entry in entries
    ] == [(0, 2), (1, 4)]
    assert [binding.name for binding in trial_run.snapshot.plugin_bindings] == [
        "sweep",
        "request-count",
    ]
    assert trial_run.snapshot.max_in_flight_requests == 3


def test_fixed_sweep_repetitions_reserve_each_warmup_and_reuse_point_data(
    tmp_path: Path, write_jsonl
) -> None:
    source, prepared = _prepared_length_data(tmp_path, write_jsonl)
    trial_run, entries = _assemble(
        source,
        prepared,
        tmp_path,
        selection=SelectionConfigModel(
            measured_count=1,
            measured_allocation="disjoint",
        ),
        trials=SweepTrialPlannerPluginConfig(
            concurrencies=(1, 3),
            repetitions=2,
            repetition_allocation="same_selection",
        ),
        warmup=RequestCountWarmupPluginConfig(count=1, concurrency=1),
    )

    assert [entry.plan.repetition_index for entry in entries] == [1, 2, 1, 2]
    assert [entry.plan.point_id for entry in entries] == [
        "run-point-0001",
        "run-point-0001",
        "run-point-0002",
        "run-point-0002",
    ]
    assert [entry.plan.trial_id for entry in entries] == [
        "run-point-0001-rep-001",
        "run-point-0001-rep-002",
        "run-point-0002-rep-001",
        "run-point-0002-rep-002",
    ]
    assert [entry.plan.allocation.warmup.start for entry in entries] == [0, 1, 2, 3]
    assert [
        (entry.plan.allocation.measured.start, entry.plan.allocation.measured.count)
        for entry in entries
    ] == [(4, 1), (4, 1), (5, 3), (5, 3)]
    assert trial_run.snapshot.max_in_flight_requests == 3


def test_fixed_sweep_disjoint_repetitions_are_in_exact_supply_budget(
    tmp_path: Path, write_jsonl
) -> None:
    source, prepared = _prepared_length_data(tmp_path, write_jsonl)

    with pytest.raises(ValueError) as captured:
        _assemble(
            source,
            prepared,
            tmp_path,
            selection=SelectionConfigModel(
                measured_count=3,
                measured_allocation="disjoint",
            ),
            trials=SweepTrialPlannerPluginConfig(
                concurrencies=(1, 3),
                repetitions=2,
                repetition_allocation="disjoint_selection",
            ),
            warmup=RequestCountWarmupPluginConfig(count=1, concurrency=1),
        )

    message = str(captured.value)
    assert "eligible_count=10" in message
    assert "warmup_reserved=4" in message
    assert "measured_reserved=12" in message
    assert "required=16" in message
    assert "configured_target=3" in message


def test_ratio_warmup_shortage_reports_the_exact_requested_budget(
    tmp_path: Path, write_jsonl
) -> None:
    source, prepared = _prepared_length_data(tmp_path, write_jsonl)

    with pytest.raises(ValueError) as captured:
        _assemble(
            source,
            prepared,
            tmp_path,
            selection=SelectionConfigModel(
                measured_count=4,
                measured_allocation="disjoint",
            ),
            trials=SweepTrialPlannerPluginConfig(concurrencies=(1, 3)),
            warmup=RequestRatioWarmupPluginConfig(ratio=0.5, concurrency=1),
        )

    message = str(captured.value)
    assert "run-trial-0001(warmup=2, measured=4)" in message
    assert "run-trial-0002(warmup=2, measured=4)" in message
    assert "eligible_count=10" in message
    assert "warmup_reserved=4" in message
    assert "measured_reserved=8" in message
    assert "required=12" in message
    assert "shortfall=2" in message


def test_global_reuse_does_not_override_disjoint_repetition_allocation(
    tmp_path: Path, write_jsonl
) -> None:
    source, prepared = _prepared_length_data(tmp_path, write_jsonl)
    _trial_run, entries = _assemble(
        source,
        prepared,
        tmp_path,
        selection=SelectionConfigModel(
            measured_count=2,
            measured_allocation="reuse",
        ),
        trials=SweepTrialPlannerPluginConfig(
            concurrencies=(1, 3),
            repetitions=2,
            repetition_allocation="disjoint_selection",
        ),
        warmup=DisabledWarmupPluginConfig(),
    )

    assert [
        (entry.plan.allocation.measured.start, entry.plan.allocation.measured.count)
        for entry in entries
    ] == [(0, 2), (2, 2), (0, 3), (3, 3)]


def test_length_pair_input_filters_selection_without_filtering_original_output_tokens(
    tmp_path: Path, write_jsonl
) -> None:
    source, prepared = _prepared_length_data(tmp_path, write_jsonl)
    _trial_run, entries = _assemble(
        source,
        prepared,
        tmp_path,
        selection=SelectionConfigModel(
            measured_count=1,
            measured_allocation="disjoint",
        ),
        trials=SweepTrialPlannerPluginConfig(
            concurrencies=(1, 2),
            length_pairs=((128, 32), (256, 64)),
        ),
        warmup=RequestCountWarmupPluginConfig(count=1, concurrency=1),
    )

    assert [
        (
            entry.plan.trial_id,
            entry.plan.workload.concurrency,
            entry.plan.input_condition,
            entry.plan.output_tokens,
            entry.selection.manifest.selected_count,
        )
        for entry in entries
    ] == [
        ("run-trial-0001", 1, "input_tokens=128", 32, 5),
        ("run-trial-0002", 2, "input_tokens=128", 32, 5),
        ("run-trial-0003", 1, "input_tokens=256", 64, 5),
        ("run-trial-0004", 2, "input_tokens=256", 64, 5),
    ]
    assert entries[0].selection.selection_id == entries[1].selection.selection_id
    assert entries[2].selection.selection_id == entries[3].selection.selection_id
    assert entries[0].selection.selection_id != entries[2].selection.selection_id

    graphs = dict(_trial_run.snapshot.selection_component_graphs)
    first = graphs[entries[0].selection.selection_id]
    second = graphs[entries[2].selection.selection_id]
    assert [binding.name for binding in first.plugins("selector")] == [
        "input-token-range",
    ]
    assert [binding.name for binding in second.plugins("selector")] == [
        "input-token-range",
    ]
    assert dict(first.plugin("selector").config) == {"minimum": 128, "maximum": 128}
    assert dict(second.plugin("selector").config) == {"minimum": 256, "maximum": 256}
    assert first.manifest_hash() != second.manifest_hash()
    assert first.bindings.index(first.plugin("selector")) < first.bindings.index(
        first.plugin("protocol-client")
    )
    manifest = _trial_preparation_manifest(
        prepared.snapshot_id,
        _trial_run.snapshot,
        _trial_run.snapshot.selection_component_graphs,
    )
    persisted = manifest["selection_component_graphs"]
    assert set(persisted) == {
        entries[0].selection.selection_id,
        entries[2].selection.selection_id,
    }
    assert {
        item["component_graph_hash"] for item in persisted.values()
    } == {first.manifest_hash(), second.manifest_hash()}


class _RecordingClient:
    def __init__(self) -> None:
        self.requests = []

    async def execute(self, spec, _observer):
        self.requests.append(spec)
        await asyncio.sleep(0)
        return replace(
            RequestResult(
                spec=spec,
                outcome=RequestOutcome.SUCCESS,
                scheduled_offset_ns=1,
                started_offset_ns=2,
                first_output_offset_ns=3,
                completed_offset_ns=4,
            ),
            prompt_tokens=1,
            completion_tokens=1,
        )


@pytest.mark.asyncio
async def test_length_pair_output_overrides_warmup_and_measured_requests(
    tmp_path: Path, write_jsonl
) -> None:
    source, prepared = _prepared_length_data(tmp_path, write_jsonl)
    _trial_run, entries = _assemble(
        source,
        prepared,
        tmp_path,
        selection=SelectionConfigModel(measured_count=1),
        trials=SweepTrialPlannerPluginConfig(concurrencies=(1,), length_pairs=((128, 32),)),
        warmup=RequestCountWarmupPluginConfig(count=1, concurrency=1),
    )
    entry = entries[0]
    result_db = tmp_path / "results.db"
    config = EffectiveConfig(
        target=TargetConfig(
            base_url="http://unused",
            model="model",
            protocol={"kind": "openai-chat", "stream": False},
        ),
        dataset=DatasetConfig(
            path=source,
            adapter={"kind": "openai-messages"},
            work_dir=tmp_path / "work",
        ),
        workload=entry.plan.workload,
        results=ResultsConfig(database=result_db, reporters=()),
    )
    ingestion = PersistedFactIngestion(ResultDatabase(result_db), batch_size=1)
    ingestion.begin_run("run", effective_config={}, manifest={})
    client = _RecordingClient()

    await TrialPhaseExecutor(
        run_id="run",
        config=config,
        ingestion=ingestion,
        client=client,
        component_graph=build_component_graph(config),
    ).execute(entry.plan, entry.selection)

    assert [request.max_output_tokens for request in client.requests] == [32, 32]


@pytest.mark.asyncio
async def test_sweep_without_output_override_preserves_prepared_request_limit(
    tmp_path: Path, write_jsonl
) -> None:
    source, prepared = _prepared_length_data(tmp_path, write_jsonl)
    _trial_run, entries = _assemble(
        source,
        prepared,
        tmp_path,
        selection=SelectionConfigModel(measured_count=1),
        trials=SweepTrialPlannerPluginConfig(concurrencies=(1,)),
        warmup=RequestCountWarmupPluginConfig(count=1, concurrency=1),
    )
    entry = entries[0]
    result_db = tmp_path / "preserved.db"
    config = EffectiveConfig(
        target=TargetConfig(
            base_url="http://unused",
            model="model",
            protocol={"kind": "openai-chat", "stream": False},
        ),
        dataset=DatasetConfig(
            path=source,
            adapter={"kind": "openai-messages"},
            work_dir=tmp_path / "preserved-work",
        ),
        workload=entry.plan.workload,
        results=ResultsConfig(database=result_db, reporters=()),
    )
    ingestion = PersistedFactIngestion(ResultDatabase(result_db), batch_size=1)
    ingestion.begin_run("run", effective_config={}, manifest={})
    client = _RecordingClient()

    await TrialPhaseExecutor(
        run_id="run",
        config=config,
        ingestion=ingestion,
        client=client,
        component_graph=build_component_graph(config),
    ).execute(entry.plan, entry.selection)

    assert [request.max_output_tokens for request in client.requests] == [7, 7]


def test_length_condition_shortage_reports_each_trial_before_http(
    tmp_path: Path, write_jsonl
) -> None:
    source, prepared = _prepared_length_data(tmp_path, write_jsonl)

    with pytest.raises(ValueError) as captured:
        _assemble(
            source,
            prepared,
            tmp_path,
            selection=SelectionConfigModel(
                measured_count=3,
                measured_allocation="disjoint",
            ),
            trials=SweepTrialPlannerPluginConfig(concurrencies=(1, 2), length_pairs=((128, 32),)),
            warmup=RequestCountWarmupPluginConfig(count=1, concurrency=1),
        )

    message = str(captured.value)
    assert "before network requests" in message
    assert "input_condition=input_tokens=128" in message
    assert "run-trial-0001(warmup=1, measured=3)" in message
    assert "run-trial-0002(warmup=1, measured=3)" in message
    assert "eligible=5" in message
    assert "shortfall=3" in message
