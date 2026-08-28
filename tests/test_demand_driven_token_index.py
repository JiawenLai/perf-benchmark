from __future__ import annotations

from support import configured_effective_config

import pytest

from perf_benchmark.application.preparation.workload_preparer import (
    PreparationIntent,
    WorkloadPreparer,
)
from perf_benchmark.application.preparation.selection_assembly import configured_selection_assembly
from perf_benchmark.config import (
    ClosedLoopTrialsConfig,
    DatasetConfig,
    DisabledWarmupPluginConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.application.preparation.dataset_preparation import PreparedDataset
from perf_benchmark.core.models import (
    ChatInput,
    DatasetDiagnostics,
    Message,
    PreparedDatasetFacts,
    WorkloadView,
)
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    HistoricalTokenUsage,
    PreparationLedger,
    PreparedDatasetStore,
)
from perf_benchmark.datasets.preparation.construction import WorkloadConstruction
from perf_benchmark.datasets.preparation.token_index import (
    CandidateTokenIndexStore,
    SelectionInputTokenOrigin,
)
from perf_benchmark.datasets.selection_config import SelectionConfigModel
from perf_benchmark.datasets.preparation.media import MediaLimits


REQUEST_CONSTRUCTION = WorkloadConstruction(WorkloadView.REQUEST)


class RecordingTokenCounter:
    def __init__(
        self, *, resource_identity: str = "tokenizer-a", version: str = "counter-v1"
    ) -> None:
        self.resource_identity = resource_identity
        self.version = version
        self.inputs: list[str] = []

    def count(self, text: str) -> int:
        self.inputs.append(text)
        return len(text.split())


def _prepared(tmp_path, texts: tuple[str, ...]) -> PreparedDataset:
    return _prepared_records(
        tmp_path,
        tuple(
            CanonicalWorkloadRecord(
                source_request_id=f"request-{index}",
                request_projection_id=f"request-{index}",
                model_input=ChatInput((Message("user", text),)),
                input_kind=CanonicalInputKind.CHAT,
                source_order=index,
            )
            for index, text in enumerate(texts)
        ),
    )


def _prepared_records(
    tmp_path,
    records: tuple[CanonicalWorkloadRecord, ...],
    *,
    construction: WorkloadConstruction | None = None,
) -> PreparedDataset:
    construction = construction or WorkloadConstruction(WorkloadView.REQUEST)
    reference = PreparedDatasetStore.publish(
        tmp_path / "prepared",
        records=records,
        ledger=PreparationLedger(counts={"source_rows": len(records)}),
    )
    return PreparedDataset(
        reference.artifact_identity,
        str(reference.location),
        PreparedDatasetFacts(
            source_uri="test",
            source_hash=reference.artifact_identity,
            loader_identity="test",
            profile_identity="test",
            construction_identity="test",
            raw_count=len(records),
            normalized_count=len(records),
            unit_count=len(records),
            rejected_count=0,
            diagnostics=DatasetDiagnostics(
                cache_status="miss",
                prepared_db_bytes=0,
                data_plane="canonical-parquet",
                generation_mode="",
            ),
        ),
        reference=reference,
        workload_view=construction.workload_view,
    )


def test_ordinary_selection_tokenizes_only_selected_candidates(tmp_path) -> None:
    prepared = _prepared(tmp_path, ("one", "two words", "three whole words"))
    counter = RecordingTokenCounter()
    service = configured_selection_assembly(
        tmp_path / "selections",
        SelectionConfigModel(),
        required_units=2,
        token_counter=counter,
        media_limits=MediaLimits(),
    )

    pool = service.select(prepared, run_id="ordinary")
    selected = service.materialize(prepared, pool)

    assert counter.inputs == ["one", "two words"]
    assert not list((tmp_path / "selections").glob("candidate-token-index-*"))
    assert selected.manifest.selected_count == 2


def test_materialization_consumes_frozen_selection_without_changing_identity_or_order(
    tmp_path,
) -> None:
    prepared = _prepared(tmp_path, ("first", "second", "third"))
    service = configured_selection_assembly(
        tmp_path / "selections",
        SelectionConfigModel(),
        required_units=3,
        media_limits=MediaLimits(),
    )

    pool = service.select(prepared, run_id="frozen-selection")
    before = tuple(pool.iter_ranked_candidates())
    before_manifest = pool.manifest
    rank_hash = pool.rank_hash(0, pool.manifest.selected_count)
    selected = service.materialize(prepared, pool)

    assert tuple(selected.iter_ranked_candidates()) == before
    assert selected.selection_id == pool.selection_id
    assert selected.snapshot_id == pool.snapshot_id
    assert selected.manifest == before_manifest
    assert selected.manifest.selected_count == len(before)
    assert selected.manifest.selected_ids_hash == pool.manifest.selected_ids_hash
    assert selected.rank_hash(0, selected.manifest.selected_count) == rank_hash
    assert selected.manifest.policy_identity == before_manifest.policy_identity
    assert selected.manifest.policy_diagnostics == before_manifest.policy_diagnostics
    assert selected.prepared_workload is not None
    assert selected.prepared_workload.sequence_ids_hash == pool.manifest.selected_ids_hash


def test_equivalent_selection_pools_own_independent_rank_artifacts(tmp_path) -> None:
    prepared = _prepared(tmp_path, ("first", "second"))
    service = configured_selection_assembly(
        tmp_path / "selections",
        SelectionConfigModel(),
        required_units=2,
        media_limits=MediaLimits(),
    )

    first = service.select(prepared, run_id="first-pool")
    second = service.select(prepared, run_id="second-pool")

    assert first.selection_id == second.selection_id
    expected = tuple(first.iter_ranked_candidates())

    first_selected = service.materialize(prepared, first)

    assert tuple(first_selected.iter_ranked_candidates()) == expected
    assert tuple(second.iter_ranked_candidates()) == expected

    second_selected = service.materialize(prepared, second)

    assert tuple(second_selected.iter_ranked_candidates()) == expected


def test_materialization_rejects_selection_from_another_snapshot(tmp_path) -> None:
    prepared = _prepared(tmp_path / "first", ("first",))
    other = _prepared(tmp_path / "other", ("other",))
    selection_dir = tmp_path / "selections"
    service = configured_selection_assembly(
        selection_dir,
        SelectionConfigModel(),
        required_units=1,
        media_limits=MediaLimits(),
    )
    pool = service.select(prepared, run_id="mismatch")

    with pytest.raises(ValueError, match="does not belong"):
        service.materialize(other, pool)


def test_token_selection_prefers_source_usage_and_counts_only_missing_values(
    tmp_path,
) -> None:
    records = tuple(
            CanonicalWorkloadRecord(
                source_request_id=f"request-{index}",
                request_projection_id=f"request-{index}",
            model_input=ChatInput((Message("user", text),)),
            input_kind=CanonicalInputKind.CHAT,
            source_order=index,
            historical_usage=HistoricalTokenUsage(prompt_tokens=historical),
        )
        for index, (text, historical) in enumerate(
            (
                ("source says four", 4),
                ("tokenizer counts exactly five words", None),
                ("source says nine", 9),
            )
        )
    )
    prepared = _prepared_records(tmp_path, records)
    counter = RecordingTokenCounter()
    service = configured_selection_assembly(
        tmp_path / "selections",
        SelectionConfigModel(minimum_input_tokens=3, maximum_input_tokens=8),
        required_units=2,
        token_counter=counter,
        media_limits=MediaLimits(),
    )

    pool = service.select(prepared, run_id="mixed")

    assert counter.inputs == ["tokenizer counts exactly five words"]
    assert pool.manifest.selected_count == 2
    assert list((prepared.reference.location / "candidate-token-index").glob("*/facts.parquet"))
    assert pool.manifest.selected_ids_hash

    reused = service.select(prepared, run_id="mixed-reused")
    assert reused.manifest.selected_ids_hash == pool.manifest.selected_ids_hash
    assert counter.inputs == ["tokenizer counts exactly five words"]


def test_source_only_token_index_needs_no_tokenizer_and_records_fact_origins(
    tmp_path,
) -> None:
    records = tuple(
            CanonicalWorkloadRecord(
                source_request_id=f"request-{index}",
                request_projection_id=f"request-{index}",
            model_input=ChatInput((Message("user", "ignored by source usage"),)),
            input_kind=CanonicalInputKind.CHAT,
            source_order=index,
            historical_usage=HistoricalTokenUsage(prompt_tokens=count),
        )
        for index, count in enumerate((3, 7))
    )
    prepared = _prepared_records(tmp_path, records)

    index = CandidateTokenIndexStore.build_or_open(
        tmp_path / "source-index",
        prepared=prepared.reference,
        construction=REQUEST_CONSTRUCTION,
        tokenizer=None,
    )
    unused_counter = RecordingTokenCounter()
    reused = CandidateTokenIndexStore.build_or_open(
        tmp_path / "source-index",
        prepared=prepared.reference,
        construction=REQUEST_CONSTRUCTION,
        tokenizer=unused_counter,
    )

    assert [
        (fact.candidate_id, fact.input_tokens, fact.origin)
        for fact in index.iter_facts()
    ] == [
        ("request-0", 3, SelectionInputTokenOrigin.SOURCE_USAGE),
        ("request-1", 7, SelectionInputTokenOrigin.SOURCE_USAGE),
    ]
    assert reused.identity == index.identity
    assert unused_counter.inputs == []
    assert next(fact for fact in index.iter_facts() if fact.candidate_id == "request-0").origin is SelectionInputTokenOrigin.SOURCE_USAGE


def test_token_index_reuses_matching_identity_and_rebuilds_for_a_new_tokenizer(
    tmp_path,
) -> None:
    prepared = _prepared(tmp_path, ("one missing value",))
    first_counter = RecordingTokenCounter()
    first = CandidateTokenIndexStore.build_or_open(
        tmp_path / "index",
        prepared=prepared.reference,
        construction=REQUEST_CONSTRUCTION,
        tokenizer=first_counter,
    )
    reused_counter = RecordingTokenCounter()
    reused = CandidateTokenIndexStore.build_or_open(
        tmp_path / "index",
        prepared=prepared.reference,
        construction=REQUEST_CONSTRUCTION,
        tokenizer=reused_counter,
    )
    replacement_counter = RecordingTokenCounter(version="counter-v2")
    rebuilt = CandidateTokenIndexStore.build_or_open(
        tmp_path / "index",
        prepared=prepared.reference,
        construction=REQUEST_CONSTRUCTION,
        tokenizer=replacement_counter,
    )

    assert reused.identity == first.identity
    assert reused_counter.inputs == []
    assert rebuilt.identity != first.identity
    assert replacement_counter.inputs == ["one missing value"]


def test_missing_tokenizer_and_exact_tokenization_failure_are_terminal(tmp_path) -> None:
    prepared = _prepared(tmp_path, ("needs a tokenizer",))
    target = tmp_path / "index"

    with pytest.raises(ValueError, match="resolved tokenizer"):
        CandidateTokenIndexStore.build_or_open(
            target,
            prepared=prepared.reference,
            construction=REQUEST_CONSTRUCTION,
            tokenizer=None,
        )

    class FailingCounter:
        resource_identity = "tokenizer-a"
        version = "counter-v1"

        @staticmethod
        def count(_text: str) -> int:
            raise RuntimeError("exact tokenization failed")

    with pytest.raises(RuntimeError, match="exact tokenization failed"):
        CandidateTokenIndexStore.build_or_open(
            target,
            prepared=prepared.reference,
            construction=REQUEST_CONSTRUCTION,
            tokenizer=FailingCounter(),
        )
    assert not list(target.glob("*"))


def test_conversation_candidates_reject_single_value_token_bounds(tmp_path) -> None:
    records = tuple(
        CanonicalWorkloadRecord(
            source_request_id=f"turn-{index}",
            model_input=ChatInput((Message("user", "turn"),)),
            input_kind=CanonicalInputKind.CHAT,
            source_order=index,
            conversation_key="conversation-1",
            session_key="conversation-1",
            turn_ordinal=index,
            historical_usage=HistoricalTokenUsage(prompt_tokens=1),
        )
        for index in range(2)
    )
    prepared = _prepared_records(
        tmp_path,
        records,
        construction=WorkloadConstruction(WorkloadView.SESSION),
    )
    service = configured_selection_assembly(
        tmp_path / "selections",
        SelectionConfigModel(minimum_input_tokens=1),
        required_units=1,
        media_limits=MediaLimits(),
    )

    with pytest.raises(ValueError, match="independent-request candidates"):
        service.select(prepared, run_id="conversation")


@pytest.mark.asyncio
async def test_source_only_token_selection_prepares_without_a_tokenizer(
    tmp_path,
) -> None:
    source = tmp_path / "source.jsonl"
    source.write_text(
        '{"id":"request-1","token_name":"user",'
        '"created":"2026-08-10T00:00:00Z",'
        '"usage":{"prompt_tokens":3,"completion_tokens":1},'
        '"messages":[{"role":"user","content":"source fact wins"}]}\n',
        encoding="utf-8",
    )
    config = configured_effective_config(
        target=TargetConfig(base_url="http://unused", model="private-model"),
        dataset=DatasetConfig(
            path=source,
            profile="openai-messages",
            work_dir=tmp_path / "prepared",
        ),
        selection=SelectionConfigModel(
            minimum_input_tokens=3,
            maximum_input_tokens=3,
        ),
        trials=ClosedLoopTrialsConfig(
            concurrencies=1,
            measured_candidates_count=1,
        ),
        warmup=DisabledWarmupPluginConfig(),
        results=ResultsConfig(database=tmp_path / "results.db", reporters=()),
    )

    async def unexpected_preflight(*_args, **_kwargs):
        raise AssertionError("explicit model must avoid preflight")

    async def diagnostics(_graph, _api_key):
        return {}

    plan = await WorkloadPreparer(
        preflight_model=unexpected_preflight,
        probe_server_diagnostics=diagnostics,
    ).prepare(PreparationIntent(config))
    try:
        assert plan.config.dataset.tokenizer is None
        assert len(plan.prepared_workload_identities) == 1
    finally:
        plan.trial_run.release_artifacts()
        plan.scope.release()
