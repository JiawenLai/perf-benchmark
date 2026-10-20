from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa
import pytest
import yaml

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.context import LoaderContext, NormalizationContext, SelectorContext
from perf_benchmark.pipeline.contracts.normalization import NORMALIZED_SCHEMA, TurnDraft
from perf_benchmark.pipeline.preparation.datasets import SOURCE_ORDER_COLUMN, LoaderHost
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.preparation.streaming import NormalizationHost, SelectorHost
from perf_benchmark.plugins import create_registry
from perf_benchmark.plugins.loader.hf_datasets import HFDatasetsLoader
from perf_benchmark.plugins.loader.hf_datasets import parse_settings as parse_loader_settings
from perf_benchmark.plugins.normalization.tracelab import (
    TraceLabNormalization,
    parse_settings,
)

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "examples" / "data" / "tracelab.jsonl"
_CACHE = (
    "prefix_tokens",
    "newly_append_tokens",
    "claude_uncached_input_tokens",
    "claude_cache_creation_input_tokens",
    "claude_cache_read_input_tokens",
)


def _event(event_type: str, timestamp: str) -> dict[str, str]:
    return {"event_type": event_type, "timestamp": timestamp, "source": "fixture"}


def _claude(**overrides):
    record = {
        "provider": "claude",
        "project": "project_fixture",
        "session_id": "claude:session-b",
        "round_index": 0,
        "round_id": "round_b0",
        "model": "claude-opus-4-7",
        "input_tokens_total": 40,
        "prefix_tokens": 0,
        "newly_append_tokens": 40,
        "claude_uncached_input_tokens": 40,
        "claude_cache_creation_input_tokens": 0,
        "claude_cache_read_input_tokens": 0,
        "output_tokens": 8,
        "reasoning_output_tokens": None,
        "timing_events": [_event("text", "2026-06-01T05:40:00.000Z")],
        "trace_key": "claude:claude:session-b:round_b0",
    }
    record.update(overrides)
    return record


def _codex(**overrides):
    record = {
        "provider": "codex",
        "session_id": "codex:session-a",
        "round_index": 0,
        "round_id": "turn_a:0",
        "turn_id": "turn_a",
        "model": "gpt-5-codex",
        "input_tokens_total": 80,
        "prefix_tokens": 50,
        "newly_append_tokens": 30,
        "claude_uncached_input_tokens": None,
        "claude_cache_creation_input_tokens": None,
        "claude_cache_read_input_tokens": None,
        "output_tokens": 15,
        "reasoning_output_tokens": 6,
        "timing_events": [
            _event("text", "2026-06-01T05:40:10.000Z"),
            _event("usage_report", "2026-06-01T05:40:11.000Z"),
        ],
        "trace_key": "codex:codex:session-a:turn_a:0",
    }
    record.update(overrides)
    return record


def _plugin(settings=None):
    return TraceLabNormalization(parse_settings({} if settings is None else settings))


def test_catalog_resolves_tracelab() -> None:
    spec = create_registry().resolve("normalization", "tracelab")
    assert spec.stage == "normalization"
    assert spec.name == "tracelab"
    assert spec.factory is TraceLabNormalization


def test_example_config_binds_tracelab() -> None:
    config = yaml.safe_load((ROOT / "examples" / "tracelab.yaml").read_text())
    bound = create_registry().bind_pipeline(config["pipeline"])
    assert bound["normalization"].name == "tracelab"


def test_revision_is_pinned() -> None:
    assert parse_settings({})["revision"] == "v0.0.2"
    assert parse_settings({"revision": "v0.0.2"})["revision"] == "v0.0.2"
    with pytest.raises(ValueError, match="v0.0.2"):
        parse_settings({"revision": "v0.0.1"})
    with pytest.raises(ValueError, match="unknown"):
        parse_settings({"subset": "claude"})


def test_lengths_follow_token_fields_and_ignore_provider_nulls() -> None:
    claude = list(_plugin().normalize_record(_claude(), 0))[0]
    codex = list(_plugin().normalize_record(_codex(), 1))[0]
    assert isinstance(claude, TurnDraft)
    assert claude.estimated_input_tokens.value == 40
    assert claude.reference_output_tokens.value == 8
    assert claude.requested_output_tokens == 8
    assert codex.estimated_input_tokens.value == 80
    assert codex.reference_output_tokens.value == 15
    assert codex.requested_output_tokens == 15
    assert codex.metadata["reasoning_output_tokens"] == 6
    assert claude.metadata["reasoning_output_tokens"] is None
    assert claude.metadata["project"] == "project_fixture"
    assert claude.metadata["provider_turn_id"] is None
    assert codex.metadata["project"] is None
    assert codex.metadata["provider_turn_id"] == "turn_a"
    for name in _CACHE:
        assert codex.metadata[name] is None or isinstance(codex.metadata[name], int)
    assert codex.metadata["claude_cache_creation_input_tokens"] is None
    assert "TOOL_INPUT_SENTINEL_DO_NOT_SEND" not in json.dumps(claude.request)
    assert set(claude.request) == {"messages"}


def test_order_is_session_then_round_index_then_provider_time() -> None:
    plugin = _plugin()
    later = list(plugin.normalize_record(_claude(
        round_index=1,
        round_id="round_b1",
        trace_key="claude:claude:session-b:round_b1",
        timing_events=[
            _event("user_message", "2026-06-01T05:40:21.000Z"),
            _event("text", "2026-06-01T05:40:22.000Z"),
        ],
    ), 0))[0]
    earlier = list(plugin.normalize_record(_claude(), 1))[0]
    same_round_later = list(plugin.normalize_record(_claude(
        round_id="round_b0b",
        trace_key="claude:claude:session-b:round_b0b",
        timing_events=[_event("text", "2026-06-01T05:40:05.000Z")],
    ), 2))[0]
    codex = list(plugin.normalize_record(_codex(), 3))[0]
    assert earlier.created_at.isoformat() == "2026-06-01T05:40:00+00:00"
    assert later.created_at.isoformat() == "2026-06-01T05:40:22+00:00"
    assert codex.created_at.isoformat() == "2026-06-01T05:40:11+00:00"
    assert earlier.turn_order_key < same_round_later.turn_order_key < later.turn_order_key
    assert earlier.session_id == later.session_id
    assert codex.session_id != earlier.session_id
    assert list(plugin.normalize_record(_codex(timing_events=[
        _event("user_message", "2026-06-01T05:40:01.000Z"),
    ]), 4))[0].created_at.isoformat() == "2026-06-01T05:40:01+00:00"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("input_tokens_total", None),
        ("output_tokens", None),
        ("input_tokens_total", 0),
        ("output_tokens", 0),
        ("input_tokens_total", -1),
        ("output_tokens", True),
        ("input_tokens_total", "40"),
        ("round_index", None),
        ("round_index", -1),
        ("session_id", ""),
        ("provider", "other"),
        ("prefix_tokens", None),
    ],
)
def test_missing_or_invalid_required_fields_raise(name, value) -> None:
    record = _claude()
    record[name] = value
    with pytest.raises(ValueError, match=name):
        list(_plugin().normalize_record(record, 0))


def test_absent_required_length_is_not_filled() -> None:
    record = _claude()
    del record["output_tokens"]
    with pytest.raises(ValueError, match="output_tokens"):
        list(_plugin().normalize_record(record, 0))
    record = _codex()
    del record["input_tokens_total"]
    with pytest.raises(ValueError, match="input_tokens_total"):
        list(_plugin().normalize_record(record, 0))


def test_rows_without_timestamps_raise() -> None:
    with pytest.raises(ValueError, match="timing_events"):
        list(_plugin().normalize_record(_claude(timing_events=[]), 0))
    with pytest.raises(ValueError, match="timestamp"):
        list(_plugin().normalize_record(_claude(timing_events=[{"event_type": "text"}]), 0))


async def _payload(ctx, row):
    ctx.payloads.seal()
    ref = PayloadRef(row["request_payload_offset"], row["request_payload_bytes"])
    return json.loads(bytes(ctx.payloads.view(ref)))


async def test_local_fixture_prepares_both_providers_in_order(
    tmp_path,
    run_context,
    monkeypatch,
) -> None:
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    rows = [json.loads(line) for line in FIXTURE.read_text().splitlines() if line.strip()]
    assert len(rows) >= 3
    assert {row["provider"] for row in rows} == {"claude", "codex"}
    run = Run(name="tracelab")
    ctx = run_context("loader", {}, run)
    loader = HFDatasetsLoader(parse_loader_settings({
        "dataset": "json",
        "data_files": [str(FIXTURE)],
        "split": "train",
        "cache_dir": str(tmp_path / "tracelab"),
        "batch_rows": 8,
    }))
    plugin = create_registry().bind("normalization", "tracelab", {"revision": "v0.0.2"}).plugin
    source = await LoaderHost(loader, events=ctx.events).open(
        LoaderContext(ctx.base_dir, ctx.cancellation)
    )
    normalized = []
    try:
        host = NormalizationHost(plugin, payloads=ctx.payloads, events=ctx.events)
        async for batch in host.transform(
            source,
            NormalizationContext(ctx.base_dir, ctx.cancellation),
        ):
            assert batch.schema.equals(NORMALIZED_SCHEMA)
            normalized.append(batch)
    finally:
        await source.close()

    async def selected_source():
        for batch in normalized:
            yield batch

    selector = create_registry().bind("selector", "all", {}).plugin
    selected = await SelectorHost(selector, events=ctx.events).select(
        selected_source(),
        SelectorContext(ctx.cancellation),
    )
    prepared = [row for batch in selected.batches for row in batch.to_pylist()]
    assert [(row["session_id"], json.loads(row["metadata_json"])["round_index"]) for row in prepared] == [
        ("claude:session-b", 0),
        ("claude:session-b", 1),
        ("codex:session-a", 0),
    ]
    assert [row["estimated_input_tokens"] for row in prepared] == [40, 120, 80]
    assert [row["reference_output_tokens"] for row in prepared] == [8, 30, 15]
    assert [row["requested_output_tokens"] for row in prepared] == [8, 30, 15]
    assert prepared[0]["turn_order_key"] < prepared[1]["turn_order_key"]
    metadata = [json.loads(row["metadata_json"]) for row in prepared]
    assert metadata[1]["claude_cache_creation_input_tokens"] == 16
    assert metadata[1]["prefix_tokens"] == 100
    assert metadata[2]["claude_cache_read_input_tokens"] is None
    assert metadata[2]["reasoning_output_tokens"] == 6
    assert metadata[1]["reasoning_output_tokens"] is None
    assert metadata[0]["project"] == "project_fixture"
    assert metadata[2]["provider_turn_id"] == "turn_a"
    assert metadata[0]["provider_turn_id"] is None
    assert all(item["replay"] == "length_timeline_approximate" for item in metadata)
    for row, item in zip(prepared, metadata, strict=True):
        payload = await _payload(ctx, row)
        blob = json.dumps(payload)
        assert payload == {"messages": [{"role": "user", "content": "length-approximate"}]}
        assert "TOOL_INPUT_SENTINEL_DO_NOT_SEND" not in blob
        assert "TOOL_INPUT_SENTINEL_DO_NOT_SEND" not in row["metadata_json"]
        for name in _CACHE:
            assert name not in payload
        if item["prefix_tokens"]:
            assert str(item["prefix_tokens"]) not in blob
