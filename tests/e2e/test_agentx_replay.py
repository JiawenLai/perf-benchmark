"""Prepared causal input → repeated whole trees → HTTP → authoritative results."""
import asyncio
from collections import Counter
from dataclasses import asdict
import json
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from perf_benchmark.core.causal import CausalNode, Dependency
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader


def snapshot_source(tmp_path, *, branches=("main",), turns=4):
    rows = []
    for branch in branches:
        for index in range(turns):
            node_id = f"{branch}-{index}"
            node = CausalNode("source-tree", node_id, branch, 0, index * 2_000_000,
                             (Dependency(f"{branch}-{index - 1}", "completed", 0),) if index else ())
            rows.append({
                "artifact_version": 3, "trace_source": "agentx", "input_kind": "chat",
                "session_id": branch, "source_session_id": branch, "turn_id": node_id,
                "turn_order_key": index,
                "request_json": json.dumps({"messages": [{"role": "user", "content": f"{branch}-{index}"}]}),
                "input_tokens": 1, "source_output_tokens": 2, "requested_output_tokens": 2,
                "created_at": "2026-01-01T00:00:00+00:00", "causal_json": json.dumps(asdict(node)),
                "metadata_json": json.dumps({"source_block_size": 64, "hash_id_scope": "local",
                                              "trace_mode": "causal", "correlation_id": branch,
                                              "source_input_tokens": 1,
                                              "input_token_count_method": "local_chat_template"}),
            })
    source = tmp_path / "snapshot.parquet"
    pq.write_table(pa.Table.from_pylist(rows), source)
    return source


def snapshot_config(tmp_path, source, server, *, warmup_requests=1, warmup_timeout=1, duration=.08):
    return {"name": "agentx-snapshot", "seed": 42, "pipeline": {
        "loader": {"plugin": "hf-datasets", "settings": {
            "dataset": "parquet", "split": "train", "data_files": str(source)}},
        "normalization": {"plugin": "agentx", "settings": {}},
        "selector": {"plugin": "trace-causal", "settings": {}},
        "executor": {"plugin": "openai-chat", "settings": {
            "base_url": str(server.make_url("")).rstrip("/"), "model": "mock", "cache_isolation": "salt"}},
        "scheduler": {"plugin": "agentx-replay", "settings": {
            "max_active_graphs": 1, "max_concurrency": 2, "duration_s": duration,
            "trajectory_start_min_ratio": .5, "trajectory_start_max_ratio": .5,
            "cache_warmup_requests_per_lane": warmup_requests, "warmup_timeout_s": warmup_timeout}},
        "metrics": {"plugin": "standard", "settings": {}},
        "saver": {"plugin": "sqlite", "settings": {"path": str(tmp_path / "snapshot.sqlite")}},
        "exporter": {},
    }}


def chat_response(body):
    chunk = {"choices": [{"index": 0, "delta": {"content": "ok"}, "finish_reason": "length"}],
             "usage": {"prompt_tokens": 1, "completion_tokens": body["max_tokens"]}}
    return web.Response(text="data: " + json.dumps(chunk) + "\n\ndata: [DONE]\n\n",
                        content_type="text/event-stream")


async def saved_results(database):
    def read():
        reader = SQLiteResultReader(Path(database))
        run_id, = reader.run_ids()
        run = reader.run_record(run_id)
        trial = reader.trials(run_id)[0]
        turns = list(reader.iter_turn_records(run_id))
        attempts = list(reader.iter_attempt_records(run_id))
        measurements = reader.measurements(run_id, scope="trial", scope_id=trial["trial_id"])
        points = reader.metric_points(run_id, scope="trial", scope_id=trial["trial_id"], window="agentx_profiling")
        return run, trial, turns, attempts, measurements, points
    return await asyncio.to_thread(read)


@pytest.fixture
def resource_closes(monkeypatch):
    from perf_benchmark.runtime.http.request import PreparedRequest, RequestRuntime
    from perf_benchmark.runtime.http.rust_executor import RustHttpExecutorRuntime

    preparations, prepared_closes, runtime_closes, runtimes = Counter(), Counter(), Counter(), []
    prepare = RequestRuntime._prepare
    close_prepared, close_runtime = PreparedRequest.close, RustHttpExecutorRuntime._close

    async def prepare_request(runtime, value, spec):
        prepared = await prepare(runtime, value, spec)
        preparations[prepared.input.turn.id, prepared.input.attempt] += 1
        return prepared

    async def prepared_close(prepared):
        prepared_closes[prepared.input.turn.id, prepared.input.attempt] += 1
        await close_prepared(prepared)

    async def runtime_close(runtime):
        runtime_closes[id(runtime)] += 1
        runtimes.append(runtime)
        await close_runtime(runtime)

    monkeypatch.setattr(RequestRuntime, "_prepare", prepare_request)
    monkeypatch.setattr(PreparedRequest, "close", prepared_close)
    monkeypatch.setattr(RustHttpExecutorRuntime, "_close", runtime_close)

    def assert_closed(attempts):
        assert preparations and prepared_closes == preparations
        assert all(count == 1 for count in preparations.values())
        assert {(attempt["turn_id"], attempt["attempt"]) for attempt in attempts} <= preparations.keys()
        assert list(runtime_closes.values()) == [1]
        assert len(runtimes) == 1
        runtime = runtimes[0]
        assert runtime.native.active_count == 0
        assert not runtime._prepared and not runtime._preparations and not runtime._background
    return assert_closed


def isolated_request(body, mode):
    content = body["messages"][0]["content"]
    if mode == "salt":
        return body["cache_salt"], content
    marker, prompt = content.split("\n\n", 1)
    assert marker.startswith("[rid:") and marker.endswith("]") and "cache_salt" not in body
    return marker, prompt


@pytest.mark.parametrize("mode", ["salt", "first_turn_prefix"])
async def test_graph_replay_has_unique_facts_shared_tree_isolation_and_saved_derived_metrics(tmp_path, mode):
    nodes = [CausalNode("source-tree", "parent", "parent", 0, 0),
             CausalNode("source-tree", "child", "child", 0, 0, (Dependency("parent", "completed", 0),))]
    rows = []
    for node in nodes:
        rows.append({
            "artifact_version": 3, "trace_source": "agentx", "input_kind": "chat",
            "session_id": node.branch_id, "source_session_id": node.branch_id,
            "turn_id": node.node_id, "turn_order_key": 0,
            "request_json": json.dumps({"messages": [{"role": "user", "content": node.node_id}]}),
            "input_tokens": 1, "source_output_tokens": 2, "requested_output_tokens": 2,
            "created_at": "2026-01-01T00:00:00+00:00",
            "causal_json": json.dumps(asdict(node)),
            "metadata_json": json.dumps({"source_block_size": 64, "hash_id_scope": "local",
                                          "trace_mode": "causal", "correlation_id": node.branch_id,
                                          "source_input_tokens": 1,
                                          "input_token_count_method": "local_chat_template"}),
        })
    source = tmp_path / "prepared.parquet"
    pq.write_table(pa.Table.from_pylist(rows), source)
    received = []

    async def complete(request):
        body = await request.json()
        received.append(body)
        await asyncio.sleep(.002)
        return chat_response(body)

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    report = tmp_path / "report.html"
    async with TestServer(app) as server:
        config = {"name": "agentx-tree-replay", "seed": 42, "pipeline": {
            "loader": {"plugin": "hf-datasets", "settings": {"dataset": "parquet", "split": "train", "data_files": str(source)}},
            "normalization": {"plugin": "agentx", "settings": {}},
            "selector": {"plugin": "trace-causal", "settings": {}},
            "executor": {"plugin": "openai-chat", "settings": {
                "base_url": str(server.make_url("")).rstrip("/"), "model": "mock", "cache_isolation": mode}},
            "scheduler": {"plugin": "agentx-replay", "settings": {"max_active_graphs": 1, "max_concurrency": 2,
                                                                      "duration_s": .15}},
            "metrics": {"plugin": "standard", "settings": {}},
            "saver": {"plugin": "sqlite", "settings": {"path": str(tmp_path / "result.sqlite")}},
            "exporter": {"plugins": [{"plugin": "html", "settings": {"output": str(report)}}]},
        }}
        run = await Coordinator().execute(config, base_dir=tmp_path)
    assert run.status == "succeeded"
    assert len(received) >= 4
    scopes = {}
    for request in received:
        scope, prompt = isolated_request(request, mode)
        scopes.setdefault(scope, []).append(prompt)
    assert len(scopes) >= 2
    assert all(prompts == ["parent", "child"] for prompts in list(scopes.values())[:-1])
    reader = await asyncio.to_thread(SQLiteResultReader, Path(run.artifacts["database"]))
    records = await asyncio.to_thread(lambda: list(reader.iter_turn_records(run.id)))
    assert len({record["turn_id"] for record in records}) == len(received)
    points = await asyncio.to_thread(reader.metric_points, run.id, scope="trial", scope_id=run.trial_ids[0], window="agentx_profiling")
    assert points["agentx_output_token_throughput"]["statistics"]["value"] > 0
    measurements = await asyncio.to_thread(reader.measurements, run.id, scope="trial", scope_id=run.trial_ids[0])
    assert measurements["diagnostics"]["agentx"]["submission_valid"] is False
    assert report.exists()


@pytest.mark.parametrize("mode", ["salt", "first_turn_prefix"])
async def test_snapshot_warmup_handoff_preserves_cache_scope_and_excludes_warmup(tmp_path, mode):
    source = snapshot_source(tmp_path, branches=("request",))
    received = []

    async def complete(request):
        body = await request.json()
        received.append(body)
        await asyncio.sleep(.002)
        return chat_response(body)

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    async with TestServer(app) as server:
        config = snapshot_config(tmp_path, source, server, duration=.12)
        config["pipeline"]["executor"]["settings"]["cache_isolation"] = mode
        run = await Coordinator().execute(config, base_dir=tmp_path)
    assert run.status == "succeeded", (run.error, [(body["messages"], body["max_tokens"]) for body in received[:5]])
    assert [(isolated_request(body, mode)[1], body["max_tokens"]) for body in received[:3]] == [
        ("request-1", 2), ("request-2", 1), ("request-3", 2),
    ]
    assert len({isolated_request(body, mode)[0] for body in received[:3]}) == 1
    assert isolated_request(received[3], mode)[1] == "request-0"
    assert isolated_request(received[3], mode)[0] != isolated_request(received[2], mode)[0]
    reader = await asyncio.to_thread(SQLiteResultReader, Path(run.artifacts["database"]))
    records = await asyncio.to_thread(lambda: list(reader.iter_turn_records(run.id)))
    warmup = [record for record in records if record["measurements"]["request"]["phase"] == "warmup"]
    assert len(warmup) == 2
    stored = await asyncio.to_thread(reader.measurements, run.id, scope="trial", scope_id=run.trial_ids[0])
    diagnostics = stored["diagnostics"]["agentx"]
    assert diagnostics["succeeded"] == len(received) - 2
    assert diagnostics["submission_valid"] is not True


async def test_warmup_timeout_fails_and_releases_an_inflight_real_request(tmp_path, resource_closes):
    source = snapshot_source(tmp_path)
    entered, release = asyncio.Event(), asyncio.Event()
    received = []

    async def complete(request):
        body = await request.json()
        received.append(body)
        entered.set()
        await release.wait()
        return chat_response(body)

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    async with TestServer(app) as server:
        config = snapshot_config(tmp_path, source, server, warmup_timeout=.2)
        try:
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(Coordinator().execute(config, base_dir=tmp_path), 10)
        finally:
            release.set()
    assert entered.is_set(), "timeout must interrupt an admitted HTTP request"
    run, trial, turns, attempts, measurements, points = await saved_results(tmp_path / "snapshot.sqlite")
    assert run.status == "failed", run.error
    assert trial["status"] == trial["execution_status"] == "failed"
    assert trial["scheduling"]["termination_reason"] == "warmup_timeout"
    assert trial["scheduling"]["agentx"] is None
    assert len(received) == len(turns) == len(attempts) == 1
    assert turns[0]["status"] == attempts[0]["status"] == "cancelled"
    assert turns[0]["measurements"]["request"]["phase"] == "warmup"
    assert attempts[0]["measurements"]["phase"] == "warmup"
    assert points == {} and measurements["diagnostics"]["agentx"] is None
    resource_closes(attempts)


async def test_warmup_http_failure_cancels_other_inflight_branch_and_keeps_failure(tmp_path, resource_closes):
    source = snapshot_source(tmp_path, branches=("fail", "blocked"))
    blocked_entered, release = asyncio.Event(), asyncio.Event()
    received = []

    async def complete(request):
        body = await request.json()
        received.append(body)
        if body["messages"][0]["content"] == "blocked-1":
            blocked_entered.set()
            await release.wait()
            return chat_response(body)
        assert body["messages"][0]["content"] == "fail-1"
        await blocked_entered.wait()
        return web.json_response({"error": {"message": "test warmup failure"}}, status=500)

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    async with TestServer(app) as server:
        config = snapshot_config(tmp_path, source, server)
        try:
            with pytest.raises(ExceptionGroup) as failure:
                await asyncio.wait_for(Coordinator().execute(config, base_dir=tmp_path), 10)
        finally:
            release.set()
    assert blocked_entered.is_set()
    assert failure.value.subgroup(lambda error: isinstance(error, RuntimeError) and "warmup request" in str(error))
    run, trial, turns, attempts, measurements, points = await saved_results(tmp_path / "snapshot.sqlite")
    assert run.status == "failed", run.error
    assert trial["status"] == trial["execution_status"] == "failed"
    assert trial["scheduling"]["termination_reason"] == "scheduler_failed"
    assert trial["scheduling"]["agentx"] is None
    assert len(received) == len(turns) == len(attempts) == 2
    assert Counter(turn["status"] for turn in turns) == {"failed": 1, "cancelled": 1}
    assert Counter(attempt["status"] for attempt in attempts) == {"failed": 1, "cancelled": 1}
    for record in turns:
        assert record["measurements"]["request"]["phase"] == "warmup"
    for record in attempts:
        assert record["measurements"]["phase"] == "warmup"
    assert points == {} and measurements["diagnostics"]["agentx"] is None
    resource_closes(attempts)


async def test_warmup_quota_spans_recycled_graphs_before_profiling(tmp_path, resource_closes):
    source = snapshot_source(tmp_path)
    received = []

    async def complete(request):
        body = await request.json()
        received.append(body)
        await asyncio.sleep(.002)
        return chat_response(body)

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    async with TestServer(app) as server:
        config = snapshot_config(tmp_path, source, server, warmup_requests=8)
        run = await asyncio.wait_for(Coordinator().execute(config, base_dir=tmp_path), 10)
    assert run.status == "succeeded", run.error
    assert [(body["messages"][0]["content"], body["max_tokens"]) for body in received[:10]] == [
        ("main-1", 2), ("main-2", 1), ("main-3", 1),
        ("main-0", 1), ("main-1", 1), ("main-2", 1), ("main-3", 1),
        ("main-0", 1), ("main-1", 1), ("main-2", 2),
    ]
    salts = [body["cache_salt"] for body in received]
    assert len(set(salts[:3])) == len(set(salts[3:7])) == len(set(salts[7:10])) == 1
    assert len({salts[0], salts[3], salts[7]}) == 3
    _, trial, turns, attempts, measurements, points = await saved_results(run.artifacts["database"])
    assert trial["status"] == trial["execution_status"] == "succeeded"
    assert trial["scheduling"]["termination_reason"] == "duration_elapsed"
    assert trial["scheduling"]["agentx"]["warmup_completed"] is True
    assert trial["scheduling"]["agentx"]["offered_graphs"] >= 3
    warmup = [turn for turn in turns if turn["measurements"]["request"]["phase"] == "warmup"]
    profiling = [turn for turn in turns if turn["measurements"]["request"]["phase"] == "profiling"]
    assert len(warmup) == 9 and len(profiling) >= 1
    assert len(turns) == len(attempts) == len(received)
    diagnostics = measurements["diagnostics"]["agentx"]
    assert diagnostics["succeeded"] == len(profiling) == len(received) - 9
    assert points["agentx_output_token_throughput"]["statistics"]["value"] == pytest.approx(
        2 * len(profiling) / diagnostics["observation_duration_s"],
    )
    resource_closes(attempts)
