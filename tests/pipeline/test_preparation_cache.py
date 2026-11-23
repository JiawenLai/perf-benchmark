"""Independent Runs reuse prepared inputs without repeating dataset processing."""

import asyncio
from dataclasses import dataclass, replace
import hashlib
import json
import os
import sys
from threading import Event
from types import MappingProxyType, ModuleType

import pyarrow as pa
import pytest

from perf_benchmark.core.causal import CausalNode, Dependency
from perf_benchmark.core.models import Run, Trial
from perf_benchmark.pipeline.context import ExecutorContext
from perf_benchmark.pipeline.contracts.executor import ExecutorTrial
from perf_benchmark.pipeline.preparation import cache, streaming
from perf_benchmark.pipeline.preparation.streaming import PreparedCorpus
from perf_benchmark.plugins import create_registry
from perf_benchmark.plugins.loader import hf_datasets
from perf_benchmark.plugins.normalization.openai_messages import OpenAIMessagesNormalization
from perf_benchmark.plugins.selector.token_length import TokenLengthSelector


class _Lifecycle:
    def __init__(self):
        self.started = []
        self.finished = []
        self.selector_started = asyncio.Event()

    async def start(self, stage):
        self.started.append(stage)
        if stage == "selector":
            self.selector_started.set()

    async def finish(self, *stages, outcome, **details):
        self.finished.extend((stage, outcome) for stage in stages)


@dataclass
class _Preparation:
    run: Run
    ctx: object
    corpus: PreparedCorpus
    lifecycle: _Lifecycle

    async def prepare(self):
        await self.corpus.prepare(self.run, self.ctx, self.lifecycle)
        return self


@pytest.fixture
def inputs(tmp_path, tokenizer_path, run_context, monkeypatch):
    root = tmp_path / "prepared-cache"
    monkeypatch.setattr(cache, "cache_root", lambda: root)
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    records = [
        {
            "id": identity,
            "token_name": session,
            "created": f"2026-10-15T00:00:0{second}+00:00",
            "messages": [{"role": "user", "content": "hello world"}],
            "response_body_content": {"role": "assistant", "content": "answer"},
            "headers": {"X-Dataset": "fixture"},
            "requested_output_tokens": 5,
        }
        for identity, session, second in (
            ("turn-a2", "session-a", 2),
            ("turn-a1", "session-a", 1),
            ("turn-b1", "session-b", 3),
        )
    ]
    source = tmp_path / "source.jsonl"
    source.write_text("".join(json.dumps(row) + "\n" for row in records))

    def create(*, seed=0, limit=2, normalization_type=None):
        run = Run(name="prepared-cache")
        ctx = run_context("loader", run=run)
        registry = create_registry()
        bindings = {
            "loader": registry.bind("loader", "hf-datasets", {
                "dataset": "json", "split": "train", "data_files": [str(source)],
                "cache_dir": str(tmp_path / "hf-cache"), "batch_rows": 128,
            }),
            "normalization": registry.bind("normalization", "openai-messages", {
                "tokenizer_path": str(tokenizer_path), "multi_turn": True,
            }),
            "selector": registry.bind("selector", "token-length", {
                "input_tokens_gt": 0, "output_tokens_lt": 10_000, "limit": limit,
            }),
        }
        if normalization_type is not None:
            binding = bindings["normalization"]
            bindings["normalization"] = replace(binding, plugin=normalization_type(binding.settings))
        ctx.bindings = MappingProxyType(bindings)
        ctx.seed = seed
        return _Preparation(run, ctx, PreparedCorpus(ctx.payloads), _Lifecycle())

    return create, root, source, tokenizer_path, records


def _json_payload(preparation, ref):
    return json.loads(bytes(preparation.ctx.payloads.view(ref)))


def _forbid_processing(*args, **kwargs):
    raise AssertionError("a prepared cache hit must not process the original dataset")


async def test_cross_run_hit_reuses_complete_inputs_and_keeps_run_resources_independent(inputs, monkeypatch):
    create, root, _, _, _ = inputs
    original_record = OpenAIMessagesNormalization.normalize_record

    def with_causal(self, record, source_order):
        for draft in original_record(self, record, source_order):
            dependencies = (Dependency("turn-a1", "started", 5),) if draft.turn_id == "turn-a2" else ()
            yield replace(
                draft,
                request={**draft.request, "add_generation_prompt": False}
                if draft.turn_id == "turn-a2" else draft.request,
                recorded_response=record["response_body_content"],
                causal=CausalNode("graph", draft.turn_id, draft.session_id, 0, draft.turn_order_key, dependencies),
            )

    monkeypatch.setattr(OpenAIMessagesNormalization, "normalize_record", with_causal)
    tokenizer_calls = []
    original_tokenizer = streaming.ModelTokenizer

    def tracked_tokenizer(*args, **kwargs):
        tokenizer_calls.append(True)
        return original_tokenizer(*args, **kwargs)

    monkeypatch.setattr(streaming, "ModelTokenizer", tracked_tokenizer)
    first = await create().prepare()
    assert tokenizer_calls == [True]
    assert first.run.metadata["preparation_cache"] == {"hit": False}
    first_catalog = first.corpus.snapshot_catalog()
    assert first_catalog.fields == {("chat", False, False): frozenset({"messages", "add_generation_prompt"})}
    first_plans, first_counts = first.corpus.plans, dict(first.run.counts)
    first_sessions = first.corpus.materialize_sessions(Trial(id="first-trial"))
    first_body = _json_payload(first, first_sessions[0].turns[0].request_payload_ref)
    await first.corpus.close()

    monkeypatch.setattr(OpenAIMessagesNormalization, "prepare", _forbid_processing)
    monkeypatch.setattr(OpenAIMessagesNormalization, "normalize_batch", _forbid_processing)
    monkeypatch.setattr(TokenLengthSelector, "select", _forbid_processing)
    monkeypatch.setattr(hf_datasets._HFDatasetSource, "batches", _forbid_processing)
    monkeypatch.setattr(streaming, "ModelTokenizer", _forbid_processing)

    second, third = await create().prepare(), await create().prepare()
    assert first.run.id != second.run.id != third.run.id
    assert second.run.metadata["preparation_cache"] == third.run.metadata["preparation_cache"] == {"hit": True}
    assert second.run.counts == third.run.counts == first_counts
    assert second.corpus.plans == third.corpus.plans == first_plans
    for preparation in (second, third):
        catalog = preparation.corpus.snapshot_catalog()
        assert catalog.payloads is preparation.corpus.payloads
        assert catalog.fields == first_catalog.fields
        executor = create_registry().bind("executor", "openai-chat", {
            "base_url": "http://127.0.0.1:1", "model": "test",
        }).plugin
        with pytest.raises(ValueError, match="dataset fields: add_generation_prompt"):
            executor.settings_for_trial(
                ExecutorTrial("conflict", {"add_generation_prompt": True}),
                ExecutorContext(preparation.ctx.cancellation, snapshots=catalog),
            )
    assert second.corpus.max_graph_branches == 2
    assert second.corpus.requires_start_notifications
    assert second.lifecycle.started == ["loader", "normalization", "selector"]
    assert second.lifecycle.finished == [(stage, "completed") for stage in second.lifecycle.started]
    sessions = second.corpus.materialize_sessions(Trial(id="second-trial"))
    assert [session.metadata["source_session_id"] for session in sessions] == ["session-a", "session-b"]
    assert [turn.metadata["source_turn_id"] for turn in sessions[0].turns] == ["turn-a1", "turn-a2"]
    assert [turn.metadata["request_id"] for turn in sessions[0].turns] == ["session-a", "session-a"]
    assert [turn.metadata["sample_id"] for turn in sessions[0].turns] == ["session-a", "session-a"]
    assert sessions[0].id == "second-trial:session-0"
    turn = sessions[0].turns[0]
    assert turn.id == "second-trial:turn-0-0" and turn.id != first_sessions[0].turns[0].id
    assert _json_payload(second, turn.request_payload_ref) == first_body
    assert _json_payload(second, turn.recorded_response_payload_ref) == {"role": "assistant", "content": "answer"}
    assert _json_payload(second, turn.extra_headers_payload_ref) == {"X-Dataset": "fixture"}
    assert turn.profile is not None and turn.recorded_profile is not None
    assert turn.requested_output_tokens == 5
    assert second.ctx.for_trial(second.run, Trial(id="context-trial")).payloads is second.corpus.payloads

    other_turn = third.corpus.materialize_sessions(Trial(id="third-trial"))[0].turns[0]
    second_view = second.ctx.payloads.view(turn.request_payload_ref)
    third_view = third.ctx.payloads.view(other_turn.request_payload_ref)
    assert second_view.readonly and third_view.readonly
    assert second_view.obj is not third_view.obj
    second_view.release()
    third_view.release()
    await second.corpus.close()
    assert _json_payload(third, other_turn.request_payload_ref) == first_body
    assert len(list(root.glob("*/manifest.json"))) == 1


async def test_cancelled_cache_waiter_reports_cancelled_and_leaves_builder_intact(inputs, monkeypatch):
    create, root, _, _, _ = inputs
    started, release = Event(), Event()
    original = OpenAIMessagesNormalization.normalize_batch

    def blocked(self, batch):
        started.set()
        if not release.wait(10):
            raise TimeoutError("test did not release normalization")
        return original(self, batch)

    monkeypatch.setattr(OpenAIMessagesNormalization, "normalize_batch", blocked)
    first, second = create(), create()
    builder = asyncio.create_task(first.prepare())
    waiter = None
    try:
        assert await asyncio.to_thread(started.wait, 10)
        waiter = asyncio.create_task(second.prepare())
        await asyncio.wait_for(second.lifecycle.selector_started.wait(), 10)
        second.ctx.cancellation.cancel("cancel waiting Run")
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        assert second.lifecycle.finished == [
            (stage, "cancelled") for stage in ("loader", "normalization", "selector")
        ]
        assert not list(root.glob("*/manifest.json"))
    finally:
        release.set()
        await asyncio.gather(*(task for task in (builder, waiter) if task is not None), return_exceptions=True)
    assert builder.result() is first
    recovered = await create().prepare()
    assert recovered.run.metadata["preparation_cache"] == {"hit": True}


@pytest.mark.parametrize("changed", ["seed", "selector", "source", "tokenizer"])
async def test_changed_preparation_inputs_build_a_new_entry(inputs, monkeypatch, changed):
    create, root, source, tokenizer_path, records = inputs
    calls = []
    original = OpenAIMessagesNormalization.normalize_batch

    def tracked(self, batch):
        calls.append(batch.num_rows)
        return original(self, batch)

    monkeypatch.setattr(OpenAIMessagesNormalization, "normalize_batch", tracked)
    first = await create().prepare()
    options = {}
    if changed == "seed":
        options["seed"] = 31
    elif changed == "selector":
        options["limit"] = 1
    elif changed == "source":
        records[0]["messages"][0]["content"] = "updated source message"
        source.write_text("".join(json.dumps(row) + "\n" for row in records))
    else:
        asset = tokenizer_path / "tokenizer.json"
        previous = asset.stat()
        document = json.loads(asset.read_text())
        document["model"]["vocab"]["hello"] = 1
        asset.write_text(json.dumps(document))
        os.utime(asset, ns=(previous.st_atime_ns, previous.st_mtime_ns))
    second = await create(**options).prepare()
    assert second.run.metadata["preparation_cache"] == {"hit": False}
    assert calls == [3, 3]
    assert len(list(root.glob("*/manifest.json"))) == 2
    third = await create(**options).prepare()
    assert third.run.metadata["preparation_cache"] == {"hit": True}
    assert calls == [3, 3]
    if changed == "selector":
        assert first.corpus.session_count == 2 and second.corpus.session_count == 1
        assert second.corpus.turn_count == 2


async def test_external_plugin_helper_change_invalidates_its_cached_inputs(inputs, monkeypatch, tmp_path):
    create, root, _, _, _ = inputs
    plugin_dir = tmp_path / "external-plugin"
    plugin_dir.mkdir()
    implementation = plugin_dir / "normalization.py"
    implementation.write_text("# external normalization\n")
    helper = plugin_dir / "helper.py"
    helper.write_text("REVISION = 1\n")
    module = ModuleType("preparation_cache_external")
    module.__file__ = str(implementation)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    external = type("ExternalNormalization", (OpenAIMessagesNormalization,), {"__module__": module.__name__})
    module.ExternalNormalization = external
    first = await create(normalization_type=external).prepare()
    helper.write_text("REVISION = 2\n")
    second = await create(normalization_type=external).prepare()
    third = await create(normalization_type=external).prepare()
    assert first.run.metadata["preparation_cache"] == second.run.metadata["preparation_cache"] == {"hit": False}
    assert third.run.metadata["preparation_cache"] == {"hit": True}
    assert len(list(root.glob("*/manifest.json"))) == 2


@pytest.mark.parametrize("broken", [
    "payloads.blob", "selected.arrow", "payload_reference", "unpaired_null",
    "negative_offset", "negative_length", "range_overflow", "session_ordinal", "selected_count",
])
async def test_damaged_cache_is_rebuilt_before_any_payload_is_used(inputs, broken):
    create, root, _, _, _ = inputs
    first = await create().prepare()
    expected = first.corpus.plans
    artifact = next(root.glob("*/manifest.json")).parent
    if broken not in {"payloads.blob", "selected.arrow"}:
        path = artifact / "selected.arrow"
        with pa.OSFile(str(path), "rb") as stream:
            table = pa.ipc.open_file(stream).read_all()
        rows = table.to_pylist()
        if broken == "payload_reference":
            rows[0]["request_payload_offset"] = (artifact / "payloads.blob").stat().st_size + 1
        elif broken == "unpaired_null":
            rows[0]["extra_headers_payload_bytes"] = None
        elif broken == "negative_offset":
            rows[0]["request_payload_offset"] = -1
        elif broken == "negative_length":
            rows[0]["request_payload_bytes"] = -1
        elif broken == "range_overflow":
            rows[0]["request_payload_offset"] = rows[0]["request_payload_bytes"] = 2**63 - 1
        elif broken == "session_ordinal":
            rows[0]["session_ordinal"] = 10
        table = pa.Table.from_pylist(rows, schema=table.schema)
        with pa.OSFile(str(path), "wb") as stream, pa.ipc.new_file(stream, table.schema) as writer:
            writer.write_table(table)
        manifest_path = artifact / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["files"]["selected.arrow"] = hashlib.sha256(path.read_bytes()).hexdigest()
        if broken == "selected_count":
            manifest["counts"]["selected"] = 2**40
        manifest_path.write_text(json.dumps(manifest))
    else:
        (artifact / broken).write_bytes(b"damaged cache")
    second = await create().prepare()
    assert second.run.metadata["preparation_cache"] == {"hit": False}
    assert second.corpus.plans == expected
    third = await create().prepare()
    assert third.run.metadata["preparation_cache"] == {"hit": True}
    turn = third.corpus.materialize_sessions(Trial(id="restored"))[0].turns[0]
    assert _json_payload(third, turn.request_payload_ref)["messages"][0]["content"] == "hello world"


@pytest.mark.parametrize("outcome", ["failed", "cancelled"])
async def test_failed_or_cancelled_preparation_never_publishes_partial_inputs(inputs, monkeypatch, outcome):
    create, root, _, _, _ = inputs
    preparation = create()
    original = OpenAIMessagesNormalization.normalize_batch

    def stop(self, batch):
        drafts = list(original(self, batch))
        if outcome == "failed":
            raise ValueError("preparation interrupted")
        preparation.ctx.cancellation.cancel("test cancellation")
        return iter(drafts)

    with monkeypatch.context() as patch:
        patch.setattr(OpenAIMessagesNormalization, "normalize_batch", stop)
        if outcome == "failed":
            with pytest.raises(ValueError, match="preparation interrupted"):
                await preparation.prepare()
        else:
            await preparation.prepare()
    assert preparation.lifecycle.finished == [(stage, outcome) for stage in ("loader", "normalization", "selector")]
    assert not list(root.glob("*/manifest.json"))
    recovered = await create().prepare()
    assert recovered.run.metadata["preparation_cache"] == {"hit": False}
    assert recovered.corpus.turn_count == 3


async def test_concurrent_runs_only_prepare_one_copy_of_the_same_inputs(inputs, monkeypatch):
    create, root, _, _, _ = inputs
    started, release = Event(), Event()
    calls = []
    original = OpenAIMessagesNormalization.normalize_batch

    def blocked(self, batch):
        calls.append(batch.num_rows)
        started.set()
        if not release.wait(10):
            raise TimeoutError("test did not release normalization")
        return original(self, batch)

    monkeypatch.setattr(OpenAIMessagesNormalization, "normalize_batch", blocked)
    first, second = create(), create()
    first_task = asyncio.create_task(first.prepare())
    second_task = None
    try:
        assert await asyncio.to_thread(started.wait, 10)
        second_task = asyncio.create_task(second.prepare())
        await asyncio.wait_for(second.lifecycle.selector_started.wait(), 10)
    finally:
        release.set()
        await asyncio.gather(*(task for task in (first_task, second_task) if task is not None))
    assert calls == [3]
    assert first.run.metadata["preparation_cache"] == {"hit": False}
    assert second.run.metadata["preparation_cache"] == {"hit": True}
    assert first.corpus.plans == second.corpus.plans
    assert len(list(root.glob("*/manifest.json"))) == 1
