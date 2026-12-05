"""Exercise application cache warmup through the real executor and result readers."""

import asyncio
from functools import partial
import json
from pathlib import Path
import shutil
import sys

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import yaml

from benchmarks.cache_warmup_mock import (
    FIRST_RANK,
    SECOND_RANK,
    StatefulCacheMock,
    _counter_text,
    check_multinode,
    config,
    token_rows,
    write_rows,
)
from tests.request_hooks import request_parameters

from perf_benchmark.app import workbench_presets as presets
from perf_benchmark.app.workbench_dataset_catalog import DatasetCatalog
from perf_benchmark.app.main import execute_config
from perf_benchmark.app.preparation import PreparationCancelled, PreparationFailed, ServicePreparation
from perf_benchmark.corpus.trace_prepare import TRACE_SCHEMA
from perf_benchmark.pipeline.contracts.selector import (
    SelectorPlugin,
    SelectionResult,
    metadata_query,
    selection_indices,
)
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.plugins import create_registry
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, archive
from perf_benchmark.plugins.saver.sqlite.parquet_reader import SummaryReader
from perf_benchmark.runtime.cancellation import CancellationToken
from perf_benchmark.runtime.http.rust_executor import RustHttpExecutorRuntime


@pytest.mark.parametrize(("warm", "fault"), [
    (False, None), (True, None), (True, "503"), (True, "reset"), (True, "series"),
])
async def test_prefix_warmup_multinode_formal_window(tmp_path, private_sealing_root, warm, fault):
    await check_multinode(tmp_path, warm=warm, fault=fault)


async def test_open_loop_offering_starts_after_both_preparation_phases(tmp_path, private_sealing_root):
    await check_multinode(tmp_path, warm=True, open_loop=True)


async def test_aisbench_prefix_sweep_generates_new_data_and_warms_each_round(
    tmp_path, synthetic_tokenizer_path, monkeypatch,
):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.delenv("PERF_BENCHMARK_API_KEY", raising=False)
    output = tmp_path / "sweep"
    script = Path(__file__).resolve().parents[2] / "examples/corpus/aisbench-prefix-sweep.py"
    mock = StatefulCacheMock()
    async with mock.listen() as (url, _):
        process = await asyncio.create_subprocess_exec(
            sys.executable, str(script), "1", "2", "--base-url", url, "--model", "mock",
            "--tokenizer", str(synthetic_tokenizer_path), "--context-tokens", "32", "--input-tokens", "20",
            "--output-tokens", "2", "--output", str(output),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
        try:
            log, _ = await asyncio.wait_for(process.communicate(), timeout=90)
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
    assert process.returncode == 0, log.decode()

    position = 0
    seen_prefixes, seen_salts = set(), set()
    for index, concurrency in enumerate((1, 2), 1):
        point = output / f"round-{index:02d}-c{concurrency}"
        manifest = yaml.safe_load((point / "data/manifest.yaml").read_text())
        settings = yaml.safe_load((point / "run.yaml").read_text())
        assert manifest["seed"] == settings["seed"] == 2026 + (index - 1)
        assert manifest["shared_prefix_tokens"] == 18
        warmup = mock.requests[position:position + 2 * concurrency]
        position += 2 * concurrency
        formal = mock.requests[position:position + 4 * concurrency]
        position += 4 * concurrency
        assert {item.body["max_tokens"] for item in warmup} == {1}
        assert {item.body["max_tokens"] for item in formal} == {2}
        assert all(item.body["temperature"] == 0 and item.body["ignore_eos"] for item in warmup + formal)
        prefixes = {tuple(item.body["prompt"]) for item in warmup}
        assert len(prefixes) == concurrency
        assert prefixes == {tuple(item.body["prompt"][:18]) for item in formal}
        assert not prefixes & seen_prefixes
        seen_prefixes.update(prefixes)
        salts = {item.body["cache_salt"] for item in warmup + formal}
        assert len(salts) == 1 and not salts & seen_salts
        seen_salts.update(salts)
        result = SQLiteResultReader(point / "results.sqlite")
        assert len(tuple(result.iter_turn_records(result.run_ids()[0]))) == 4 * concurrency
    assert position == len(mock.requests)


async def test_workbench_coding_trajectory_warms_one_first_turn_and_measures_all_turns(
    tmp_path, private_sealing_root, tokenizer_path, monkeypatch
):
    monkeypatch.setattr(presets, "WORK", tmp_path)
    shutil.copytree(tokenizer_path, tmp_path / "tokenizer" / "fixture")
    datasets = tmp_path / "datasets"
    datasets.mkdir()
    rows = []
    for session in ("alpha", "beta"):
        messages = []
        for turn in range(2):
            messages.append({"role": "user", "content": f"{session}-{turn}"})
            rows.append({"id": f"{session}-{turn}", "token_name": session,
                         "created": f"2026-11-01T10:00:0{turn}Z", "messages": list(messages),
                         "response_body_content": "OK"})
            messages.append({"role": "assistant", "content": "OK"})
    write_rows(datasets / "coding.jsonl", rows)
    mock = StatefulCacheMock()
    catalog = DatasetCatalog(tmp_path, datasets)
    item = catalog.save({"asset": "coding.jsonl", "display_name": "代码轨迹",
                         "normalization": {"plugin": "openai-messages", "settings": {}}, "default_source": "train",
                         "sources": {"train": {"dataset": "json", "split": "train", "data_files": "."}}})
    template = presets.read_template(presets.BUNDLED_TEMPLATES / "01-fixed-concurrency.yaml", adapter="openai-messages",
                                     options={"replay": "dialogue", "stop": "count", "warmup": "first_turns"})
    assert template.fields.keys().isdisjoint({"/generate_dataset/seed", "/generate_dataset/prefix_groups"})
    async with mock.listen() as (base_url, _):
        rendered, _ = await presets.launch_yaml(template, {
            presets.BASE_URL: base_url, presets.MODEL: "mock", presets.TOKENIZER: "fixture",
            presets.SCHEDULER + "max_concurrency": 1,
            presets.SCHEDULER + "stop/session_count": 2, "/application/preparation/cache_warmup/sessions": 1,
        }, catalog=catalog, selection={"id": item["id"], "revision": item["revision"]})
        settings = yaml.safe_load(rendered)
        settings.pop("observation")
        run = await execute_config(settings, tmp_path)

    assert run.status == "succeeded", run.error
    warmup, first, second, third, fourth = mock.requests
    assert warmup.body == first.body
    assert [req.body["messages"][-1]["content"] for req in (first, second, third, fourth)] == [
        "alpha-0", "alpha-1", "beta-0", "beta-1"]
    assert second.body["messages"][1] == {"role": "assistant", "content": "OK"}
    reader = SQLiteResultReader(tmp_path / settings["pipeline"]["saver"]["settings"]["path"])
    assert len(tuple(reader.iter_turn_records(run.id))) == 4
    cache = reader.trials(run.id)[0]["metadata"]["preparation"]["cache_warmup"]
    assert cache["selected_sessions"] == cache["succeeded_requests"] == 1


@pytest.mark.parametrize("live", [True, False], ids=["live", "recorded"])
async def test_first_turns_preserve_formal_history(tmp_path, private_sealing_root, tokenizer_path, live):
    source, database = tmp_path / "sessions.jsonl", tmp_path / "run.sqlite"
    write_rows(source, [
        {"id": label, "conversations": [
            {"from": role, "value": f"{label}-{role}-{turn}"}
            for turn in range(3) for role in ("human", "gpt")
        ]}
        for label in ("alpha", "beta")
    ])
    mock = StatefulCacheMock()
    async with mock.listen() as (base_url, targets):
        settings = config(source, database, base_url, targets,
                          cache_warmup={"source": "first_turns", "sessions": 2}, sessions=2)
        pipeline = settings["pipeline"]
        pipeline["normalization"] = {"plugin": "sharegpt", "settings": {
            "tokenizer_path": str(tokenizer_path), "multi_turn": True, "live_continuation": live,
        }}
        pipeline["executor"]["plugin"] = "openai-chat"
        pipeline["executor"]["settings"]["max_tokens"] = 3
        pipeline["scheduler"]["plugin"] = "session-closed-loop"
        pipeline["scheduler"]["settings"]["max_active_sessions"] = 1
        run = await execute_config(settings, tmp_path)

    assert run.status == "succeeded", run.error
    assert mock.scrapes == {"worker-a": [3, 9], "worker-b": [3, 9]}
    service, alpha_fill, beta_fill, *formal = mock.requests
    assert service.body["cache_salt"] != alpha_fill.body["cache_salt"]
    for index, (label, fill) in enumerate(zip(("alpha", "beta"), (alpha_fill, beta_fill), strict=True)):
        first, second, third = formal[index * 3:index * 3 + 3]
        assert fill.body == first.body
        assert fill.body["messages"] == [{"role": "user", "content": f"{label}-human-0"}]
        assert fill.body["max_tokens"] == 3
        assert first.local_hits == first.input_tokens // 4 * 4
        assert second.body["messages"][1]["content"] == (first.output if live else f"{label}-gpt-0")
        assert third.body["messages"][3]["content"] == (second.output if live else f"{label}-gpt-1")
        assert all(fill.output != message["content"] for message in third.body["messages"])
    reader = SQLiteResultReader(database)
    assert len(tuple(reader.iter_turn_records(run.id))) == 6
    preparation = reader.trials(run.id)[0]["metadata"]["preparation"]
    assert preparation["succeeded_requests"] == 1
    expected = {
        "status": "completed", "source": "first_turns", "selected_sessions": 2,
        "planned_requests": 2, "attempted_requests": 2, "succeeded_requests": 2, "prefix_tokens": None,
        "target_scope": "initial_cycle_0", "input_evidence": "full_request_preserved",
        "backend_verification": "unverified", "failure_reason": None,
    }
    warmup = preparation["cache_warmup"]
    assert {key: warmup[key] for key in expected} == expected
    assert warmup["formal_start_delay_ms"] > 0
    assert warmup["usage"]["input_observed_requests"] == 2


async def test_first_turns_preserve_selected_snapshot_with_existing_history(
    tmp_path, private_sealing_root, tokenizer_path,
):
    source, database = tmp_path / "snapshots.jsonl", tmp_path / "run.sqlite"
    prefix = [{"role": "system", "content": "existing system"},
              {"role": "user", "content": "earlier question"},
              {"role": "assistant", "content": "earlier answer"}]
    rows = []
    for day in (3, 1, 2):
        rows.append({
            "id": f"snapshot-{day}", "token_name": "same-session", "created": f"2026-09-0{day}T00:00:00Z",
            "messages": [*prefix, {"role": "user", "content": f"question-{day}"}],
        })
    write_rows(source, rows)
    mock = StatefulCacheMock()
    async with mock.listen() as (base_url, targets):
        settings = config(source, database, base_url, targets,
                          cache_warmup={"source": "first_turns", "sessions": 1})
        pipeline = settings["pipeline"]
        pipeline["normalization"] = {"plugin": "openai-messages", "settings": {
            "multi_turn": True, "tokenizer_path": str(tokenizer_path),
        }}
        pipeline["executor"]["plugin"] = "openai-chat"
        pipeline["executor"]["settings"]["max_tokens"] = 3
        pipeline["scheduler"]["plugin"] = "session-closed-loop"
        pipeline["scheduler"]["settings"]["max_active_sessions"] = 1
        run = await execute_config(settings, tmp_path)

    assert run.status == "succeeded", run.error
    service, fill, *formal = mock.requests
    assert fill.body == formal[0].body
    assert [item.body["messages"] for item in formal] == [rows[index]["messages"] for index in (1, 2, 0)]
    assert service.body["messages"] == rows[1]["messages"]
    assert service.body["cache_salt"] != fill.body["cache_salt"]


async def test_first_turns_preserve_responses_instructions_tools_and_output_budget(
    tmp_path, private_sealing_root, tokenizer_path,
):
    source, database = tmp_path / "responses.jsonl", tmp_path / "run.sqlite"
    tool = {"type": "function", "name": "lookup", "parameters": {"type": "object"}}
    row = {"id": "responses", "input": "question", "instructions": "system guidance", "tools": [tool]}
    write_rows(source, [row])
    mock = StatefulCacheMock()
    async with mock.listen() as (base_url, targets):
        settings = config(source, database, base_url, targets,
                          cache_warmup={"source": "first_turns", "sessions": 1})
        pipeline = settings["pipeline"]
        pipeline["normalization"] = {"plugin": "openai-responses", "settings": {
            "tokenizer_path": str(tokenizer_path),
        }}
        pipeline["executor"]["plugin"] = "openai-responses"
        request_parameters(settings, max_output_tokens=9)
        run = await execute_config(settings, tmp_path)

    assert run.status == "succeeded", run.error
    service, fill, formal = mock.requests
    assert service.body["cache_salt"] != fill.body["cache_salt"]
    assert fill.body == formal.body
    for key in ("input", "instructions", "tools"):
        assert fill.body[key] == row[key]
    assert formal.body["max_output_tokens"] == 9
    assert fill.local_hits == 0
    assert formal.local_hits == formal.input_tokens // 4 * 4


async def test_first_turns_keep_multimodal_tools_headers_and_capture_implicit_baseline_after_close(
    tmp_path, private_sealing_root, monkeypatch,
):
    source, database = tmp_path / "multimodal.jsonl", tmp_path / "run.sqlite"
    image = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0l"
             "EQVR42mP8/x8AAwMCAO+aWioAAAAASUVORK5CYII=")
    messages = [{"role": "system", "content": "Inspect the image"}, {"role": "user", "content": [
        {"type": "text", "text": "What do you see?"},
        {"type": "image_url", "image_url": {"url": image}},
    ]}]
    tools = [{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}]
    write_rows(source, [{"id": "snapshot", "token_name": "session", "created": "2026-09-01T00:00:00Z",
                         "messages": messages, "tools": tools, "input_tokens": 24,
                         "headers": {"X-Fixture-Route": "route-a"}}])
    mock = StatefulCacheMock(capacity=256)
    events, headers = [], []
    close = RustHttpExecutorRuntime.close

    async def record_close(runtime):
        await close(runtime)
        events.append(("closed", len(mock.requests)))

    async def complete(request):
        headers.append(request.headers.get("X-Fixture-Route"))
        return await mock.complete(request)

    async def metrics(_request):
        events.append(("scraped", len(mock.requests)))
        return web.Response(text=_counter_text("prefix_cache", mock.local["worker-a"]))

    monkeypatch.setattr(RustHttpExecutorRuntime, "close", record_close)
    gateway = web.Application()
    gateway.router.add_get("/v1/models", mock.models)
    gateway.router.add_get("/metrics", metrics)
    gateway.router.add_post("/v1/{protocol:chat}/completions", complete)
    async with TestServer(gateway) as server:
        settings = config(source, database, str(server.make_url("")).rstrip("/"), [],
                          cache_warmup={"source": "first_turns", "sessions": 1})
        del settings["application"]["prefix_cache"]
        pipeline = settings["pipeline"]
        pipeline["normalization"] = {"plugin": "openai-messages"}
        pipeline["executor"]["plugin"] = "openai-chat"
        pipeline["executor"]["settings"]["max_tokens"] = 3
        run = await execute_config(settings, tmp_path)

    assert run.status == "succeeded", run.error
    service, fill, formal = mock.requests
    assert headers == ["route-a"] * 3
    assert fill.body == formal.body
    assert fill.body["messages"] == messages and fill.body["tools"] == tools
    assert fill.body["max_tokens"] == 3 and "headers" not in fill.body
    assert service.body["cache_salt"] != fill.body["cache_salt"]
    assert events == [("closed", 2), ("scraped", 2), ("closed", 3), ("scraped", 3)]
    sqlite = SQLiteResultReader(database)
    trial = sqlite.trials(run.id)[0]
    assert trial["turn_count"] == 1
    assert "route-a" not in json.dumps(trial["metadata"])
    points = sqlite.metric_points(run.id, scope="trial", scope_id=trial["trial_id"], window="overall")
    assert points["prefix_cache_query_tokens"]["statistics"]["value"] == formal.input_tokens
    assert points["prefix_cache_hit_tokens"]["statistics"]["value"] == formal.local_hits > 0


async def test_agentx_timeline_snapshot_uses_first_turns_without_graph_replay(tmp_path, private_sealing_root):
    source, database = tmp_path / "agentx-timeline.parquet", tmp_path / "run.sqlite"
    messages = [[{"role": "user", "content": content}] for content in ("first", "second")]
    budgets = (3, 5)
    rows = [{
        "artifact_version": 3, "trace_source": "agentx", "session_id": f"session-{index}",
        "turn_id": f"turn-{index}", "turn_order_key": 0, "created_at": f"2026-09-0{index + 1}T00:00:00Z",
        "input_kind": "chat", "request_json": json.dumps({"messages": messages[index]}),
        "input_tokens": 3, "source_output_tokens": budgets[index], "requested_output_tokens": budgets[index],
        "causal_json": None, "metadata_json": json.dumps({"source_block_size": 64, "hash_id_scope": "local",
            "trace_mode": "timeline", "source_input_tokens": 2, "input_token_count_method": "local_chat_template"}),
    } for index in (1, 0)]
    pq.write_table(pa.Table.from_pylist(rows, schema=TRACE_SCHEMA), source)
    mock = StatefulCacheMock()
    async with mock.listen() as (base_url, targets):
        settings = config(source, database, base_url, targets,
                          cache_warmup={"source": "first_turns", "sessions": 1}, sessions=2)
        pipeline = settings["pipeline"]
        pipeline["loader"]["settings"]["dataset"] = "parquet"
        pipeline["normalization"] = {"plugin": "agentx"}
        pipeline["selector"] = {"plugin": "trace-timeline"}
        pipeline["executor"]["plugin"] = "openai-chat"
        pipeline["scheduler"] = {"plugin": "trace-timeline", "settings": {
            "max_concurrency": 1, "max_pending_requests": 8, "time_scale": 1e9,
        }}
        run = await execute_config(settings, tmp_path)

    assert run.status == "succeeded", run.error
    service, fill, first, second = mock.requests
    assert service.body["cache_salt"] != fill.body["cache_salt"]
    assert fill.body == first.body
    assert [item.body["messages"] for item in (first, second)] == messages
    assert [item.body["max_tokens"] for item in (first, second)] == list(budgets)
    sqlite = SQLiteResultReader(database)
    records = tuple(sqlite.iter_turn_records(run.id))
    assert [record["requested_output_tokens"] for record in records] == list(budgets)
    trial = sqlite.trials(run.id)[0]
    assert trial["scheduling"]["agentx"] is None
    assert trial["metadata"]["preparation"]["cache_warmup"]["planned_requests"] == 1


async def test_token_prefix_deduplicates_reordered_selected_legacy_parquet(
    tmp_path, private_sealing_root, monkeypatch,
):
    source, database = tmp_path / "data.parquet", tmp_path / "run.sqlite"
    first, second = [10, 11, 12, 13], [20, 21, 22, 23]
    prompts = [[80, 81, 82, 83], second + [24, 25, 26, 27], [90, 91, 92, 93, 94, 95],
               first + [14, 15, 16, 17], first + [18, 19, 16, 17]]
    rows = [{**row, "input_tokens": len(prompt)} for row, prompt in zip(token_rows(prompts), prompts, strict=True)]
    pq.write_table(pa.Table.from_pylist(rows), source)
    original = source.read_bytes()

    class SelectLongest(SelectorPlugin):
        def __init__(self, settings):
            self.limit = settings["limit"]

        def select(self, table):
            with metadata_query(table) as db:
                indices = selection_indices(db, """
                    SELECT input_ordinal FROM metadata WHERE estimated_input_tokens > 4
                    ORDER BY estimated_input_tokens DESC, source_order DESC LIMIT ?
                """, [self.limit])
            return SelectionResult(indices)

    registry = create_registry()
    registry.register(stage="selector", name="fixture-longest", description="Sort and limit fixture inputs",
                      settings_parser=dict)(SelectLongest)
    monkeypatch.setattr("perf_benchmark.app.main.Coordinator", partial(Coordinator, registry=registry))
    mock = StatefulCacheMock()
    async with mock.listen() as (base_url, targets):
        settings = config(source, database, base_url, targets, sessions=3, cache_warmup={
            "source": "token_prefix", "tokens": 4, "max_requests": 2,
        })
        settings["pipeline"]["loader"]["settings"]["dataset"] = "parquet"
        settings["pipeline"]["selector"] = {"plugin": "fixture-longest", "settings": {"limit": 3}}
        run = await execute_config(settings, tmp_path)

    assert run.status == "succeeded", run.error
    assert source.read_bytes() == original
    service, fill_a, fill_b, *formal = mock.requests
    assert service.body["prompt"] == prompts[4]
    assert [(item.body["prompt"], item.body["max_tokens"]) for item in (fill_a, fill_b)] == [(first, 1), (second, 1)]
    assert [(item.body["prompt"], item.body["max_tokens"]) for item in formal] == [
        (prompts[index], 3) for index in (4, 3, 1)
    ]
    assert all(item.body["cache_salt"] == fill_a.body["cache_salt"] for item in (fill_b, *formal))
    sqlite = SQLiteResultReader(database)
    trial = sqlite.trials(run.id)[0]
    assert trial["turn_count"] == 3
    fact = trial["metadata"]["preparation"]["cache_warmup"]
    assert (fact["selected_sessions"], fact["planned_requests"], fact["succeeded_requests"]) == (3, 2, 2)


async def test_cycle_and_repetition_prepare_each_trial_initial_domain(tmp_path, private_sealing_root):
    source, database = tmp_path / "prompts.jsonl", tmp_path / "run.sqlite"
    write_rows(source, token_rows([list(range(12))]))
    mock = StatefulCacheMock()
    async with mock.listen() as (base_url, targets):
        settings = config(source, database, base_url, targets,
                          cache_warmup={"source": "first_turns", "sessions": 1}, sessions=2)
        settings["pipeline"]["scheduler"]["settings"].update(on_exhausted="cycle", repetitions=2)
        run = await execute_config(settings, tmp_path)

    assert run.status == "succeeded", run.error
    assert mock.scrapes == {"worker-a": [2, 4, 6, 8], "worker-b": [2, 4, 6, 8]}
    salts = set()
    for requests in (mock.requests[:4], mock.requests[4:]):
        service, warmup, initial, cycled = requests
        service_salt, initial_salt, cycle_salt = (
            item.body["cache_salt"] for item in (service, initial, cycled)
        )
        assert warmup.body["cache_salt"] == initial_salt
        assert len({service_salt, initial_salt, cycle_salt}) == 3
        salts.update((service_salt, initial_salt, cycle_salt))
        assert [item.local_hits for item in requests] == [0, 0, 12, 0]
    assert len(salts) == 6
    sqlite = SQLiteResultReader(database)
    parquet = SummaryReader(archive.archive_path(database))
    for reader in (sqlite, parquet):
        trials = reader.trials(run.id)
        assert len(trials) == 2
        assert [trial["turn_count"] for trial in trials] == [2, 2]
        for trial in trials:
            fact = trial["metadata"]["preparation"]["cache_warmup"]
            assert fact["selected_sessions"] == fact["succeeded_requests"] == 1
            assert fact["target_scope"] == "initial_cycle_0"


async def test_formal_retry_keeps_cache_warmup_domain(tmp_path, private_sealing_root):
    source, database = tmp_path / "prompts.jsonl", tmp_path / "run.sqlite"
    write_rows(source, token_rows([list(range(12))]))
    mock = StatefulCacheMock(fail_requests=(2,))
    async with mock.listen() as (base_url, targets):
        settings = config(source, database, base_url, targets, cache_warmup={
            "source": "token_prefix", "tokens": 8, "max_requests": 1,
        })
        settings["pipeline"]["scheduler"]["settings"]["retry"] = {"max_attempts": 2, "delay_s": 0}
        run = await execute_config(settings, tmp_path)

    assert run.status == "succeeded", run.error
    service, fill, failed, retried = mock.requests
    assert failed.body == retried.body
    assert fill.body["cache_salt"] == retried.body["cache_salt"] != service.body["cache_salt"]
    assert retried.local_hits == 8
    assert mock.scrapes == {"worker-a": [2, 4], "worker-b": [2, 4]}
    sqlite = SQLiteResultReader(database)
    assert [attempt["status"] for attempt in sqlite.iter_attempt_records(run.id)] == ["failed", "succeeded"]
    assert [turn["status"] for turn in sqlite.iter_turn_records(run.id)] == ["succeeded"]


async def test_shared_metrics_can_include_unrelated_formal_window_traffic(tmp_path, private_sealing_root):
    source, database = tmp_path / "prompts.jsonl", tmp_path / "run.sqlite"
    write_rows(source, token_rows([list(range(12))]))
    unrelated = {"model": "mock", "cache_salt": "other-workload", "prompt": list(range(12))}

    async def add_unrelated_traffic(number):
        if number == 2:
            async with aiohttp.ClientSession() as client:
                async with client.post(f"{base_url}/v1/completions", json=unrelated) as response:
                    assert response.status == 200

    mock = StatefulCacheMock(before_response=add_unrelated_traffic)
    async with mock.listen() as (base_url, targets):
        settings = config(source, database, base_url, targets, cache_warmup={
            "source": "token_prefix", "tokens": 8, "max_requests": 1,
        })
        run = await execute_config(settings, tmp_path)

    assert run.status == "succeeded", run.error
    assert [request.local_hits for request in mock.requests] == [0, 0, 8, 0]
    assert mock.scrapes == {"worker-a": [2, 4], "worker-b": [2, 4]}
    sqlite = SQLiteResultReader(database)
    trial = sqlite.trials(run.id, include_diagnostics=True)[0]
    assert trial["turn_count"] == 1
    assert trial["metadata"]["preparation"]["cache_warmup"]["backend_verification"] == "unverified"
    points = sqlite.metric_points(run.id, scope="trial", scope_id=trial["trial_id"], window="overall")
    assert points["total_prompt_tokens"]["statistics"]["value"] == 12
    assert points["prefix_cache_query_tokens"]["statistics"]["value"] == 24
    assert points["prefix_cache_hit_tokens"]["statistics"]["value"] == 8


@pytest.mark.parametrize(("failure", "planned", "attempted", "succeeded", "requests"), [
    ("preflight", None, 0, 0, 0), ("service", 2, 0, 0, 1), ("cache", 2, 2, 1, 3),
])
async def test_failed_preparation_preserves_partial_fact_without_formal_traffic(
    tmp_path, private_sealing_root, failure, planned, attempted, succeeded, requests,
):
    source, database = tmp_path / "prompts.jsonl", tmp_path / "run.sqlite"
    write_rows(source, token_rows([list(range(12)), list(range(12, 24))]))
    mock = StatefulCacheMock(fail_requests={"preflight": (), "service": (0,), "cache": (2,)}[failure])
    async with mock.listen() as (base_url, targets):
        settings = config(source, database, base_url, targets, sessions=2, cache_warmup={
            "source": "token_prefix", "tokens": 8, "max_requests": 1 if failure == "preflight" else 2,
        })
        with pytest.raises(PreparationFailed):
            await execute_config(settings, tmp_path)

    assert mock.models_checks == (0 if failure == "preflight" else 1)
    assert len(mock.requests) == requests
    assert mock.scrapes == {"worker-a": [], "worker-b": []}
    sqlite = SQLiteResultReader(database)
    (run_id,) = sqlite.run_ids()
    assert sqlite.summary(run_id)["status"] == "failed"
    for reader in (sqlite, SummaryReader(archive.archive_path(database))):
        trial = reader.trials(run_id)[0]
        assert trial["status"] == "failed" and trial["turn_count"] == 0
        fact = trial["metadata"]["preparation"]["cache_warmup"]
        assert fact["status"] == ("not_started" if failure == "service" else "failed")
        assert (fact["planned_requests"], fact["attempted_requests"], fact["succeeded_requests"]) == (
            planned, attempted, succeeded,
        )
        assert fact["backend_verification"] == "unverified"


@pytest.mark.parametrize("direct", [False, True], ids=["token", "task-cancel"])
async def test_cache_warmup_cancellation_preserves_attempt_without_formal_traffic(
    tmp_path, private_sealing_root, monkeypatch, direct,
):
    source, database = tmp_path / "prompts.jsonl", tmp_path / "run.sqlite"
    write_rows(source, token_rows([list(range(12))]))
    token = CancellationToken()
    release_response = asyncio.Event()
    reason = "cancelled" if direct else "test_cancel_cache_warmup"
    prepare_task = None

    if direct:
        prepare = ServicePreparation.prepare

        async def prepare_in_task(self, *args):
            nonlocal prepare_task
            prepare_task = asyncio.create_task(prepare(self, *args))
            try:
                return await prepare_task
            except PreparationCancelled:
                # Only tell the Coordinator once preparation has independently
                # classified the direct cancellation with no benchmark token.
                assert not token.is_cancelled()
                token.cancel(reason)
                raise

        monkeypatch.setattr(ServicePreparation, "prepare", prepare_in_task)

    async def stop_before_cache_response(number):
        if number == 1:
            if direct:
                prepare_task.cancel()
            else:
                token.cancel(reason)
            await release_response.wait()

    mock = StatefulCacheMock(before_response=stop_before_cache_response)
    async with mock.listen() as (base_url, targets):
        settings = config(source, database, base_url, targets, cache_warmup={
            "source": "token_prefix", "tokens": 8, "max_requests": 1,
        })
        try:
            async with asyncio.timeout(10):
                run = await execute_config(settings, tmp_path, cancellation=token)
        finally:
            release_response.set()

    assert run.status == "cancelled"
    assert len(mock.requests) == 2
    assert mock.scrapes == {"worker-a": [], "worker-b": []}
    sqlite = SQLiteResultReader(database)
    assert tuple(sqlite.iter_turn_records(run.id)) == ()
    assert tuple(sqlite.iter_attempt_records(run.id)) == ()
    trial = sqlite.trials(run.id)[0]
    assert trial["status"] == "cancelled"
    fact = trial["metadata"]["preparation"]["cache_warmup"]
    assert fact["status"] == "cancelled"
    assert fact["attempted_requests"] == 1 and fact["succeeded_requests"] == 0
    assert fact["failure_reason"] == reason


async def test_mock_block_identity_and_capacity_depend_on_received_requests():
    base = list(range(12))
    mock = StatefulCacheMock(routes=(FIRST_RANK,) * 7 + (SECOND_RANK, FIRST_RANK), capacity=4)
    async with mock.listen() as (base_url, _targets), aiohttp.ClientSession() as client:
        url = f"{base_url}/v1/completions"
        for prompt, salt, model in (
            (base[:8], "trial-a", "mock"),
            (base, "trial-a", "mock"),
            ([12, *base[1:]], "trial-a", "mock"),
            (base, "trial-b", "mock"),
            (base, "trial-b", "other-model"),
            (base[:8], "trial-a", "mock"),
            (list(range(20, 32)), "other-workload", "mock"),
            (base, "trial-a", "mock"),
            (base, "trial-a", "mock"),
        ):
            async with client.post(url, json={"prompt": prompt, "cache_salt": salt, "model": model}) as response:
                assert response.status == 200
    assert [item.local_hits for item in mock.requests] == [0, 8, 0, 0, 0, 0, 0, 0, 0]


async def test_mock_templates_include_system_and_tool_changes_in_cached_identity():
    mock = StatefulCacheMock()
    async with mock.listen() as (base_url, _targets), aiohttp.ClientSession() as client:
        for protocol in ("chat", "responses"):
            if protocol == "chat":
                url = f"{base_url}/v1/chat/completions"
                body = {"messages": [{"role": "system", "content": "alpha"},
                                     {"role": "user", "content": "question"}]}
                changed_system = {"messages": [{"role": "system", "content": "omega"}, body["messages"][1]]}
            else:
                url = f"{base_url}/v1/responses"
                body = {"instructions": "alpha", "input": "question"}
                changed_system = {"instructions": "omega"}
            body.update(model="mock", cache_salt=protocol, tools=[{"type": "function", "name": "lookup"}])
            first = len(mock.requests)
            for request in (body, body, {**body, **changed_system},
                            {**body, "tools": [{"type": "function", "name": "search"}]}):
                async with client.post(url, json=request) as response:
                    assert response.status == 200
            cold, identical, system, tools = mock.requests[first:]
            assert cold.local_hits == 0
            assert identical.local_hits == identical.input_tokens // 4 * 4
            assert system.local_hits < identical.local_hits
            assert tools.local_hits < identical.local_hits
