from __future__ import annotations

from support import dataset_plugin

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from perf_benchmark.core.models import ChatInput, WorkloadView
from perf_benchmark.datasets.preparation import PreparedDatasetStore
from perf_benchmark.corpus import MediaLocator
from perf_benchmark.datasets.preparation.construction import WorkloadConstruction
from perf_benchmark.datasets.preparation.configuration import (
    DatasetPreparationConfig,
    derive_preparation_intent,
)
from perf_benchmark.corpus.engine import CorpusEngine
from perf_benchmark.core.errors import DatasetProviderError
from perf_benchmark.datasets.preparation.routes import (
    resolve_preparation_route,
    resolve_source_route,
)


def _dataset_instance(config: DatasetPreparationConfig):
    values = config.model_dump(mode="python", exclude_none=True)
    values.pop("unit_kind", None)
    values.pop("analysis", None)
    return dataset_plugin("openai-messages-dataset", **values)


def _resolved_route(config: DatasetPreparationConfig):
    return resolve_preparation_route(
        derive_preparation_intent(config),
        dataset_provider=_dataset_instance(config).provider,
    )


def _dataset_identity(config: DatasetPreparationConfig):
    return _dataset_instance(config).manifest()


def _source_instance(source):
    return dataset_plugin(
        "openai-messages-dataset",
        path=source,
        work_dir="prepared",
    )


def _source_identity(source) -> str:
    instance = _source_instance(source)
    return f"{instance.plugin}@{instance.version}"


def _row(
    request_id: str,
    *,
    content: str = "hello",
    conversation_id: str | None = None,
    sequence: int | None = None,
) -> dict[str, object]:
    row: dict[str, object] = {
        "id": request_id,
        "messages": [{"role": "user", "content": content}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 2},
        "token_name": "user-1",
        "created": "2026-08-07T10:30:00+00:00",
    }
    if conversation_id is not None:
        row["conversation_id"] = conversation_id
    if sequence is not None:
        row["sequence"] = sequence
    return row


def test_openai_messages_route_publishes_complete_self_contained_artifact(tmp_path):
    source = tmp_path / "source.jsonl"
    rich = _row("rich", content="inspect")
    rich.update(
        {
            "messages": [
                {"role": "system", "content": "be precise"},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "inspect"},
                        {
                            "type": "image_url",
                            "image_url": {"url": "media/image.png"},
                        },
                    ],
                },
            ],
            "usage": {"prompt_tokens": 11, "completion_tokens": 4},
            "token_name": "user-7",
            "created": "2026-08-07T10:30:00+00:00",
            "response_completed_at": "2026-08-07T10:30:01+00:00",
            "max_tokens": 23,
            "tools": [{"type": "function", "function": {"name": "lookup"}}],
            "tool_choice": {"type": "function", "function": {"name": "lookup"}},
            "response_body_content": "historical answer",
        }
    )
    source.write_text(
        "\n".join(json.dumps(row) for row in (rich, _row("plain"))) + "\n",
        encoding="utf-8",
    )
    config = DatasetPreparationConfig(
        path=source,
                unit_kind="independent",
        work_dir=tmp_path / "work",
    )

    prepared = CorpusEngine(tmp_path / "work").prepare(
        config,
        route=_resolved_route(config),
        global_seed=2024,
        cache_policy="run-scoped",
    dataset_identity=_dataset_identity(config))
    reopened = PreparedDatasetStore.reference(prepared.location)
    records = tuple(PreparedDatasetStore.open_records(reopened))

    assert reopened == prepared
    assert len(prepared.artifact_identity) == 64
    assert [record.source_request_id for record in records] == ["rich", "plain"]
    rich_record = records[0]
    assert rich_record.user_key == "user-7"
    assert rich_record.source_created_at == datetime(2026, 8, 7, 10, 30, tzinfo=timezone.utc)
    assert rich_record.source_completed_at == datetime(2026, 8, 7, 10, 30, 1, tzinfo=timezone.utc)
    assert rich_record.historical_usage.prompt_tokens == 11
    assert rich_record.historical_usage.completion_tokens == 4
    assert rich_record.requested_output_limit == 23
    assert rich_record.historical_response == "historical answer"
    assert isinstance(rich_record.model_input, ChatInput)
    assert rich_record.model_input.tools == ({"type": "function", "function": {"name": "lookup"}},)
    assert rich_record.model_input.tool_choice == {
        "type": "function",
        "function": {"name": "lookup"},
    }
    locator = rich_record.model_input.messages[1].content[1]
    assert locator == MediaLocator(
        "image", str((tmp_path / "media" / "image.png").resolve()), mime_type="image/png"
    )
    construction = WorkloadConstruction(WorkloadView.REQUEST)
    candidates = tuple(PreparedDatasetStore.open_candidates(reopened, construction))
    assert [candidate.candidate_id for candidate in candidates] == ["rich", "plain"]
    assert [candidate.record_ids for candidate in candidates] == [("rich",), ("plain",)]
    assert [
        record.source_request_id
        for record in PreparedDatasetStore.open_candidate_records(reopened, construction, "rich")
    ] == ["rich"]
    ledger = PreparedDatasetStore.open_ledger(reopened)
    assert ledger.counts == {
        "accepted_canonical_records": 2,
        "executable_session_population": 0,
        "rejected_records": 0,
        "request_projection_candidates": 2,
        "source_rows": 2,
        "source_session_population": 0,
    }
    assert tuple(PreparedDatasetStore.iter_rejections(reopened)) == ()


def test_concurrent_run_scoped_preparations_have_independent_lifecycles(tmp_path):
    source = tmp_path / "source.jsonl"
    source.write_text(json.dumps(_row("one")) + "\n", encoding="utf-8")
    config = DatasetPreparationConfig(
        path=source,
                unit_kind="independent",
        work_dir=tmp_path / "work",
        cache_policy="run-scoped",
    )
    route = _resolved_route(config)
    preparer = CorpusEngine(config.work_dir)

    def prepare():
        return preparer.prepare(config, route=route, global_seed=2024, dataset_identity=_dataset_identity(config))

    with ThreadPoolExecutor(max_workers=2) as executor:
        first, second = tuple(executor.map(lambda _index: prepare(), range(2)))

    assert first.location != second.location
    assert first.location.is_dir() and second.location.is_dir()
    preparer.release(first, cache_policy="run-scoped")
    assert not first.location.exists()
    assert second.location.is_dir()
    assert tuple(PreparedDatasetStore.open_records(second))[0].source_request_id == "one"
    preparer.release(second, cache_policy="run-scoped")
    assert not second.location.exists()


def test_openai_messages_route_rejects_non_text_historical_response_atomically(tmp_path):
    source = tmp_path / "source.jsonl"
    source.write_text(
        json.dumps(_row("invalid") | {"response_body_content": {"content": "answer"}}) + "\n",
        encoding="utf-8",
    )
    config = DatasetPreparationConfig(
        path=source,
                unit_kind="independent",
        work_dir=tmp_path / "work",
    )

    with pytest.raises(DatasetProviderError) as caught:
        CorpusEngine(tmp_path / "work").prepare(
            config,
            route=_resolved_route(config),
            global_seed=2024,
            cache_policy="run-scoped",
        dataset_identity=_dataset_identity(config))
    assert caught.value.code == "dataset_normalization_failed"
    assert len(caught.value.context["dataset_identity"]) == 64

    assert not (tmp_path / "work" / "prepared").exists()


def test_openai_messages_on_openqa_rows_names_missing_field(tmp_path):
    source = tmp_path / "open_qa.jsonl"
    source.write_text(
        json.dumps(
            {
                "question": "q",
                "human_answers": ["h"],
                "chatgpt_answers": ["c"],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    config = DatasetPreparationConfig(
        path=source,
                unit_kind="independent",
        work_dir=tmp_path / "work",
    )
    with pytest.raises(DatasetProviderError) as caught:
        CorpusEngine(tmp_path / "work").prepare(
            config,
            route=_resolved_route(config),
            global_seed=2024,
            cache_policy="run-scoped",
        dataset_identity=_dataset_identity(config))
    assert caught.value.code == "dataset_normalization_failed"
    assert "id must be non-empty text" in str(caught.value)
    assert "details redacted" not in str(caught.value)


def test_source_route_publishes_only_canonical_records_and_preparation_facts(tmp_path):
    source = tmp_path / "source.jsonl"
    source.write_text(
        "\n".join(json.dumps(_row(request_id)) for request_id in ("first", "second")) + "\n",
        encoding="utf-8",
    )
    route = resolve_source_route(dataset=_source_instance(source).provider)

    prepared = CorpusEngine(tmp_path / "work").prepare_source(source, route, dataset_identity=_source_identity(source))
    source.unlink()

    records = tuple(PreparedDatasetStore.open_records(prepared))
    assert [record.source_request_id for record in records] == ["first", "second"]
    assert [record.source_order for record in records] == [0, 1]
    assert all("source.jsonl" not in repr(record.model_input) for record in records)
    construction = WorkloadConstruction(WorkloadView.REQUEST)
    candidates = tuple(PreparedDatasetStore.open_candidates(prepared, construction))
    assert [candidate.candidate_id for candidate in candidates] == ["first", "second"]
    assert [candidate.record_ids for candidate in candidates] == [("first",), ("second",)]
    assert [
        record.source_request_id
        for record in PreparedDatasetStore.open_candidate_records(prepared, construction, "second")
    ] == ["second"]

    ledger = PreparedDatasetStore.open_ledger(prepared)
    assert ledger.counts == {
        "accepted_canonical_records": 2,
        "executable_session_population": 0,
        "rejected_records": 0,
        "request_projection_candidates": 2,
        "source_rows": 2,
        "source_session_population": 0,
    }
    assert ledger.diagnostics["route"] == "source"
    assert ledger.diagnostics["loader"] == "jsonl@1"
    assert ledger.diagnostics["dataset"] == _source_identity(source)
    assert ledger.diagnostics["source_format"] == "jsonl"
    assert ledger.diagnostics["source_loading_memory_bytes"] == str(512 * 1024 * 1024)
    assert ledger.diagnostics["source_loading_file_count"] == "1"
    assert ledger.diagnostics["source_loading_file_concurrency"] == "1"


def test_duplicate_source_request_identities_fail_atomically(tmp_path):
    source = tmp_path / "source.jsonl"
    source.write_text(
        "\n".join(
            json.dumps(_row(request_id))
            for request_id in ("later-top-one", "duplicate", "duplicate")
        )
        + "\n",
        encoding="utf-8",
    )
    destination = tmp_path / "work" / "prepared"

    with pytest.raises(DatasetProviderError) as caught:
        CorpusEngine(tmp_path / "work").prepare_source(
            source,
            resolve_source_route(dataset=_source_instance(source).provider),
            destination=destination,
        dataset_identity=_source_identity(source))
    assert caught.value.code == "dataset_normalization_failed"

    assert not destination.exists()


def test_invalid_late_record_fails_complete_scope_before_publication(tmp_path):
    source = tmp_path / "source.jsonl"
    invalid = _row("invalid")
    invalid.pop("created")
    source.write_text(
        "\n".join(
            json.dumps(row) for row in (_row("would-be-selected"), _row("also-valid"), invalid)
        )
        + "\n",
        encoding="utf-8",
    )
    destination = tmp_path / "work" / "prepared"

    with pytest.raises(DatasetProviderError) as caught:
        CorpusEngine(tmp_path / "work").prepare_source(
            source,
            resolve_source_route(dataset=_source_instance(source).provider),
            destination=destination,
        dataset_identity=_source_identity(source))
    assert caught.value.stage == "dataset_normalization"

    assert not destination.exists()


def test_corpus_engine_executes_resolved_route_from_strict_configuration(tmp_path):
    source = tmp_path / "source.jsonl"
    source.write_text(json.dumps(_row("one")) + "\n", encoding="utf-8")

    from perf_benchmark.datasets.preparation.configuration import DatasetPreparationConfig

    config = DatasetPreparationConfig(
        path=source,
                unit_kind="independent",
        work_dir=tmp_path / "work",
    )
    prepared = CorpusEngine(tmp_path / "work").prepare(
        config,
        route=_resolved_route(config),
        global_seed=2024,
    dataset_identity=_dataset_identity(config))

    assert tuple(PreparedDatasetStore.open_records(prepared))[0].source_request_id == "one"


def test_session_source_publishes_complete_ordered_conversation_candidates(tmp_path):
    source = tmp_path / "source.jsonl"
    source.write_text(
        "\n".join(
            json.dumps(row)
            for row in (
                _row("c1-second", conversation_id="c1", sequence=1),
                _row("c2-only", conversation_id="c2", sequence=0),
                _row("c1-first", conversation_id="c1", sequence=0),
            )
        )
        + "\n",
        encoding="utf-8",
    )
    route = replace(
        resolve_source_route(dataset=_source_instance(source).provider),
        unit_kind="session",
    )

    prepared = CorpusEngine(tmp_path / "work").prepare_source(source, route, dataset_identity=_source_identity(source))

    construction = WorkloadConstruction(WorkloadView.SESSION)
    candidates = tuple(PreparedDatasetStore.open_candidates(prepared, construction))
    assert [candidate.candidate_id for candidate in candidates] == ["c1", "c2"]
    assert [candidate.turn_count for candidate in candidates] == [2, 1]
    assert [candidate.record_ids for candidate in candidates] == [
        ("c1-first", "c1-second"),
        ("c2-only",),
    ]
    counts = PreparedDatasetStore.open_ledger(prepared).counts
    assert counts["source_session_population"] == 2
    assert counts["executable_session_population"] == 2
    assert [
        record.source_request_id
        for record in PreparedDatasetStore.open_candidate_records(prepared, construction, "c1")
    ] == ["c1-first", "c1-second"]

    records = {
        record.source_request_id: record for record in PreparedDatasetStore.open_records(prepared)
    }
    workload = construction.materialize(candidates, records)
    assert [unit.unit_id for unit in workload.units] == ["c1", "c2"]
    assert [turn.turn_id for turn in workload.units[0].turns] == [
        "c1-first",
        "c1-second",
    ]


def test_session_configuration_freezes_session_view_before_preparation(tmp_path):
    from perf_benchmark.datasets.preparation.configuration import DatasetPreparationConfig

    source = tmp_path / "source.jsonl"
    source.write_text(
        json.dumps(_row("turn", conversation_id="conversation", sequence=0)) + "\n",
        encoding="utf-8",
    )

    config = DatasetPreparationConfig(
        path=source,
                unit_kind="session",
        work_dir=tmp_path / "work",
    )
    prepared = CorpusEngine(tmp_path / "work").prepare(
        config,
        route=_resolved_route(config),
        global_seed=2024,
    dataset_identity=_dataset_identity(config))

    construction = WorkloadConstruction(WorkloadView.SESSION)
    assert [
        candidate.candidate_id
        for candidate in PreparedDatasetStore.open_candidates(prepared, construction)
    ] == ["conversation"]


@pytest.mark.parametrize(
    "row, message",
    [
        (_row("missing-conversation", sequence=0), "explicit Session Membership"),
        (
            _row("missing-order", conversation_id="conversation"),
            "explicit Session Membership",
        ),
        (
            _row("wrong-first-order", conversation_id="conversation", sequence=1),
            "incoherent Turn ordinals",
        ),
    ],
)
def test_session_preparation_rejects_missing_or_incoherent_membership(tmp_path, row, message):
    source = tmp_path / "source.jsonl"
    source.write_text(json.dumps(row) + "\n", encoding="utf-8")
    destination = tmp_path / "work" / "prepared"
    route = replace(
        resolve_source_route(dataset=_source_instance(source).provider),
        unit_kind="session",
    )

    with pytest.raises(ValueError) as caught:
        CorpusEngine(tmp_path / "work").prepare_source(
            source,
            route,
            destination=destination,
        dataset_identity=_source_identity(source))

    assert message in str(
        caught.value
    ) or "Session Membership and Turn order must be declared together" in str(caught.value)
    assert not destination.exists()


def test_corpus_engine_reuses_cache_for_explicit_profile(tmp_path):
    source = tmp_path / "source.jsonl"
    source.write_text(json.dumps(_row("one")) + "\n", encoding="utf-8")
    from perf_benchmark.datasets.preparation.configuration import DatasetPreparationConfig

    config = DatasetPreparationConfig(
        path=source,
                unit_kind="independent",
        work_dir=tmp_path / "work",
    )
    preparer = CorpusEngine(tmp_path / "work")
    route = _resolved_route(config)

    first = preparer.prepare(config, route=route, global_seed=2024, dataset_identity=_dataset_identity(config))
    first_journal = PreparedDatasetStore.open_ledger(first)
    assert first_journal.diagnostics["cache"] == "miss"

    second = preparer.prepare(config, route=route, global_seed=2024, dataset_identity=_dataset_identity(config))
    assert second.artifact_identity == first.artifact_identity
    assert [record.source_request_id for record in PreparedDatasetStore.open_records(second)] == [
        "one"
    ]

    source.write_text(json.dumps({"unrecognized": True}) + "\n", encoding="utf-8")
    reused_after_source_change = preparer.prepare(config, route=route, global_seed=2024, dataset_identity=_dataset_identity(config))
    assert reused_after_source_change.artifact_identity == first.artifact_identity


def test_preparation_store_persists_all_rejections_with_a_bounded_journal_sample(tmp_path):
    from perf_benchmark.core.models import CompletionInput
    from perf_benchmark.corpus import InputKind, NormalizationRejection, Sample
    from perf_benchmark.datasets.preparation import (
        PreparationLedger,
    )

    ledger = PreparationLedger()
    for ordinal in range(250):
        ledger.reject(NormalizationRejection(f"source:{ordinal}", "filtered", "intentional"))
    ledger.record_count("source_rows", 251)
    ledger.record_count("accepted_canonical_records", 1)
    ledger.record_count("rejected_records", 250)
    prepared = PreparedDatasetStore.publish(
        tmp_path / "facts",
        records=(
            Sample(
                "kept",
                CompletionInput("hello"),
                InputKind.COMPLETION,
                0,
            ),
        ),
        ledger=ledger,
    )

    opened = PreparedDatasetStore.open_ledger(prepared)
    assert len(opened.rejections) == 100
    assert len(tuple(PreparedDatasetStore.iter_rejections(prepared))) == 250
    assert (prepared.location / PreparedDatasetStore.CANONICAL_NAME).is_file()
