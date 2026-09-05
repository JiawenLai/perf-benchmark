from __future__ import annotations
from typing import Any

import asyncio
import json
import sqlite3
from threading import enumerate as active_threads

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.pipeline.hooks import HookRegistry, HookSpec
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader
from perf_benchmark.runtime.cancellation import CancellationToken


def _config(
    source,
    normalization,
    normalization_settings,
    base_url,
    database,
) -> dict[str, Any]:
    multi_turn = bool(normalization_settings.get("multi_turn"))
    scheduler = {
        "plugin": "multi-turn-closed-loop" if multi_turn else "single-turn-closed-loop",
        "settings": {
            **({"max_active_sessions": 1} if multi_turn else {}),
            "max_concurrency": 1,
            "stop": {"session_count": 1},
            "on_exhausted": "error",
        },
    }
    return {
        "name": f"e2e-{normalization}",
        "logging": {"level": "WARNING", "stream": "stderr"},
        "pipeline": {
            "loader": {
                "plugin": "hf-datasets",
                "settings": {
                    "dataset": "json",
                    "data_files": [str(source)],
                    "split": "train",
                    "batch_rows": 2,
                },
            },
            "normalization": {
                "plugin": normalization,
                "settings": normalization_settings,
            },
            "selector": {
                "plugin": "token-length",
                "settings": {
                    "input_tokens_gt": 0,
                    "output_tokens_lt": 1000,
                    "limit": 1,
                },
            },
            "executor": {
                "plugin": "openai-chat",
                "settings": {
                    "base_url": base_url,
                    "model": "mock",
                    "request_defaults": {"max_tokens": 3},
                },
            },
            "scheduler": scheduler,
            "metrics": {
                "plugin": "standard",
                "settings": {"memory_limit": "64MB"},
            },
            "saver": {"plugin": "sqlite", "settings": {"path": str(database)}},
            "exporter": {"plugin": "console", "settings": {}},
        },
    }


async def _mock_server(requests):
    async def complete(request):
        requests.append(await request.json())
        answer = f"measured-{len(requests)}"
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(
            f'data: {{"choices":[{{"delta":{{"content":"{answer}"}}}}]}}\n\n'.encode()
        )
        await response.write(
            b'data: {"choices":[{"delta":{},"finish_reason":"stop"}],'
            b'"usage":{"prompt_tokens":5,"completion_tokens":2,"total_tokens":7}}\n\n'
        )
        await response.write(b"data: [DONE]\n\n")
        return response

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    server = TestServer(app)
    await server.start_server()
    return server


def _write(path, record):
    path.write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")


async def test_cycle_replays_receive_distinct_tool_generated_cache_salts(tmp_path):
    requests = []
    source, database = tmp_path / "cycle.jsonl", tmp_path / "cycle.db"
    _write(
        source,
        {
            "id": "request",
            "token_name": "session",
            "created": "2026-09-04T00:00:00Z",
            "messages": [{"role": "user", "content": "same prompt"}],
            "usage": {"prompt_tokens": 2, "completion_tokens": 2},
        },
    )
    server = await _mock_server(requests)
    try:
        config = _config(
            source,
            "openai-messages",
            {},
            str(server.make_url("")).rstrip("/"),
            database,
        )
        config["pipeline"]["scheduler"]["settings"].update(
            stop={"session_count": 3}, on_exhausted="cycle"
        )
        run = await Coordinator().execute(config, base_dir=tmp_path)
    finally:
        await server.close()

    assert run.status == "succeeded"
    assert len(requests) == 3
    assert "cache_salt" not in requests[0]
    replay_salts = [request["cache_salt"] for request in requests[1:]]
    assert len(set(replay_salts)) == 2
    assert all(
        request["messages"] == [{"role": "user", "content": "same prompt"}] for request in requests
    )
    assert all(salt.encode() not in database.read_bytes() for salt in replay_salts)

    def turn_metadata():
        with sqlite3.connect(database) as connection:
            return [
                json.loads(row[0])
                for row in connection.execute(
                    "SELECT metadata_json FROM turns ORDER BY rowid"
                ).fetchall()
            ]

    metadata = await asyncio.to_thread(turn_metadata)
    assert "cache_salt_applied" not in metadata[0]
    assert [item["cache_salt_applied"] for item in metadata[1:]] == [True, True]


@pytest.mark.parametrize(
    "tail, expected",
    [
        (b"data: [DONE]\r\n\r\n", "succeeded"),
        (b"", "failed"),
        (b"data: [DONE]\r\n", "failed"),
        (b'data: {"private-response-body": bad}\r\n\r\n', "failed"),
        (b'data: {"error":{"message":"private-response-body"}}\r\n\r\n', "failed"),
    ],
)
async def test_stream_completion_and_safe_partial_results_are_persisted(
    tmp_path,
    caplog,
    capsys,
    tail,
    expected,
):
    release = asyncio.Event()

    async def complete(request):
        await request.read()
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(
            b'\xef\xbb\xbf: ping\r\nevent: message\r\ndata: {"choices":\r\n'
            b'data: [{"delta":{"content":"private-response-body"}}]}\r\n\r\n'
            b'data: {"choices":[{"delta":{},"finish_reason":"stop"}],'
            b'"usage":{"prompt_tokens":1,"completion_tokens":2}}\r\n\r\n' + tail
        )
        if expected == "succeeded":
            # Completion must not wait for HTTP EOF after a full DONE event.
            await release.wait()
        return response

    source, database = tmp_path / "stream.jsonl", tmp_path / "stream.db"
    _write(
        source,
        {
            "id": "request",
            "token_name": "session",
            "created": "2026-09-03T00:00:00Z",
            "messages": [{"role": "user", "content": "private-request-body"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 2},
        },
    )
    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    async with TestServer(app) as server:
        config = _config(source, "openai-messages", {}, str(server.make_url("")), database)
        try:
            run = await asyncio.wait_for(Coordinator().execute(config, base_dir=tmp_path), 30)
        finally:
            release.set()

    def read_results():
        reader = SQLiteResultReader(database)
        summary = reader.summary(run.id)
        (trial,) = reader.trials(run.id)
        points = reader.metric_points(
            run.id,
            scope="trial",
            scope_id=trial["trial_id"],
            window="overall",
            names={"succeeded", "failed"},
        )
        return summary, trial, points

    summary, trial, points = await asyncio.to_thread(read_results)
    assert run.status == summary["status"] == trial["status"] == expected
    assert summary["turn_count"] == summary["session_count"] == 1
    assert points[expected]["statistics"]["value"] == 1
    assert run.event_counts["request.first_output"] == 1
    output = capsys.readouterr()
    for secret in ("private-request-body", "private-response-body"):
        assert secret.encode() not in database.read_bytes()
        assert secret not in str(run.diagnostics) + caplog.text + output.out + output.err


@pytest.mark.parametrize("stop", ["disconnect", "cancel"])
async def test_interrupted_http_stream_keeps_partial_results_and_closes_resources(
    tmp_path,
    monkeypatch,
    caplog,
    capsys,
    stop,
):
    finished = asyncio.Event()
    cancellation = CancellationToken()

    async def complete(request):
        await request.read()
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(
            b'data: {"choices":[{"delta":{"content":"private-partial-body"}}],'
            b'"usage":{"completion_tokens":2}}\n\n'
            b'data: {"test_barrier":true}\n\n'
        )
        # A real Go reader consumes the prefix while this server keeps the body open.
        await asyncio.sleep(0.1)
        if stop == "cancel":
            cancellation.cancel("user cancellation")
        else:
            request.transport.close()
        await finished.wait()
        return response

    source, database = tmp_path / "interrupted.jsonl", tmp_path / "interrupted.db"
    _write(
        source,
        {
            "id": "request",
            "token_name": "session",
            "created": "2026-09-03T00:00:00Z",
            "messages": [{"role": "user", "content": "question"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 2},
        },
    )
    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    async with TestServer(app) as server:
        config = _config(source, "openai-messages", {}, str(server.make_url("")), database)
        try:
            execution = Coordinator().execute(
                config,
                base_dir=tmp_path,
                cancellation=cancellation,
            )
            run = await asyncio.wait_for(execution, 30)
            assert run.status == ("cancelled" if stop == "cancel" else "failed")
        finally:
            finished.set()

    def read_results():
        with sqlite3.connect(database) as connection:
            ((run_id,),) = connection.execute("SELECT run_id FROM runs")
            (row,) = connection.execute("SELECT status,usage_json,measurements_json FROM turns")
        reader = SQLiteResultReader(database)
        (trial,) = reader.trials(run_id)
        return reader.summary(run_id), trial, row

    summary, trial, (status, usage, measurements) = await asyncio.to_thread(read_results)
    expected = "cancelled" if stop == "cancel" else "failed"
    assert summary["status"] == trial["status"] == status == expected
    assert summary["turn_count"] == summary["session_count"] == 1
    assert json.loads(usage)["completion_tokens"] == 2
    measured = json.loads(measurements)["request"]
    assert measured["output_event_count"] == 1
    assert measured["first_output_ns"] == measured["last_output_ns"]
    assert measured["first_output_ns"] is not None
    assert b"private-partial-body" not in database.read_bytes()
    output = capsys.readouterr()
    assert "private-partial-body" not in caplog.text + output.out + output.err
    assert not any(thread.name.startswith("perf-stream-decoder") for thread in active_threads())


async def test_gsm8k_mock_openai_e2e(tmp_path, tokenizer_path) -> None:
    source = tmp_path / "gsm8k.jsonl"
    _write(source, {"question": "What is two plus two?", "answer": "4"})
    requests = []
    server = await _mock_server(requests)
    try:
        run = await Coordinator().execute(
            _config(
                source,
                "gsm8k",
                {"tokenizer_path": str(tokenizer_path)},
                str(server.make_url("")).rstrip("/"),
                tmp_path / "gsm8k.db",
            ),
            base_dir=tmp_path,
        )
    finally:
        await server.close()
    assert run.status == "succeeded"
    assert "\\boxed{}" in requests[0]["messages"][0]["content"]


async def test_sharegpt_recorded_and_live_mock_openai_e2e(
    tmp_path,
    tokenizer_path,
) -> None:
    source = tmp_path / "sharegpt.jsonl"
    _write(
        source,
        {
            "id": "conversation",
            "conversations": [
                {"from": "human", "value": "first"},
                {"from": "gpt", "value": "recorded-first"},
                {"from": "human", "value": "second"},
                {"from": "gpt", "value": "recorded-second"},
            ],
        },
    )
    recorded_requests = []
    server = await _mock_server(recorded_requests)
    try:
        recorded = await Coordinator().execute(
            _config(
                source,
                "sharegpt",
                {"tokenizer_path": str(tokenizer_path), "multi_turn": True},
                str(server.make_url("")).rstrip("/"),
                tmp_path / "sharegpt-recorded.db",
            ),
            base_dir=tmp_path,
        )
    finally:
        await server.close()
    assert recorded.status == "succeeded"
    assert recorded_requests[1]["messages"][1]["content"] == "recorded-first"

    live_requests = []
    server = await _mock_server(live_requests)
    try:
        live = await Coordinator().execute(
            _config(
                source,
                "sharegpt",
                {
                    "tokenizer_path": str(tokenizer_path),
                    "multi_turn": True,
                    "live_continuation": True,
                },
                str(server.make_url("")).rstrip("/"),
                tmp_path / "sharegpt-live.db",
            ),
            base_dir=tmp_path,
        )
    finally:
        await server.close()
    assert live.status == "succeeded"
    assert live_requests[1]["messages"][1]["content"] == "measured-1"


async def test_openai_messages_snapshot_mock_openai_e2e(tmp_path) -> None:
    source = tmp_path / "messages.jsonl"
    _write(
        source,
        {
            "id": "request",
            "token_name": "source-session",
            "created": "2026-08-31T12:00:00Z",
            "messages": [
                {"role": "system", "content": "system"},
                {
                    "role": "user",
                    "content": "use the tool",
                },
            ],
            "tools": [
                {
                    "type": "function",
                    "function": {"name": "lookup", "parameters": {"type": "object"}},
                }
            ],
            "tool_choice": "auto",
            "usage": {"prompt_tokens": 11, "completion_tokens": 7},
        },
    )
    requests = []
    server = await _mock_server(requests)
    try:
        run = await Coordinator().execute(
            _config(
                source,
                "openai-messages",
                {},
                str(server.make_url("")).rstrip("/"),
                tmp_path / "messages.db",
            ),
            base_dir=tmp_path,
        )
    finally:
        await server.close()
    assert run.status == "succeeded"
    assert requests[0]["messages"][0]["role"] == "system"
    assert requests[0]["tools"][0]["function"]["name"] == "lookup"
    assert requests[0]["tool_choice"] == "auto"


async def test_http_error_body_and_credentials_never_reach_results_or_hooks(
    tmp_path, monkeypatch
):
    secret = "HTTP_ERROR_BODY_MUST_NOT_ESCAPE"
    observed = []
    authorization = []

    class Observer:
        def __init__(self, settings):
            pass

        async def handle(self, event, payload, ctx):
            observed.append(str(payload))

    async def complete(request):
        authorization.append(request.headers.get("Authorization"))
        return web.Response(status=401, text=secret)

    source = tmp_path / "error.jsonl"
    _write(
        source,
        {
            "id": "request",
            "token_name": "session",
            "created": "2026-08-31T12:00:00Z",
            "messages": [{"role": "user", "content": "hello"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        },
    )
    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    server = TestServer(app)
    await server.start_server()
    database = tmp_path / "error.db"
    config = _config(source, "openai-messages", {}, str(server.make_url("")).rstrip("/"), database)
    monkeypatch.setenv("PERF_TEST_API_KEY", "PRIVATE_AUTH_TOKEN")
    config["pipeline"]["executor"]["settings"]["api_key_env"] = "PERF_TEST_API_KEY"
    config["hooks"] = {"events": {"request.failed": [{"hook": "observer"}]}}
    registry = HookRegistry()
    registry.register(HookSpec("observer", Observer, "observe safe failure"))
    try:
        run = await Coordinator(hook_registry=registry).execute(config, base_dir=tmp_path)
    finally:
        await server.close()
    assert run.status == "failed"
    assert authorization == ["Bearer PRIVATE_AUTH_TOKEN"]
    assert secret not in str(observed)
    assert "PRIVATE_AUTH_TOKEN" not in str(observed)

    def errors():
        with sqlite3.connect(database) as connection:
            return connection.execute("SELECT error,measurements_json FROM turns").fetchone()

    error, measurements = await asyncio.to_thread(errors)
    assert "401" in error and secret not in error
    assert json.loads(measurements)["request"]["http_status"] == 401
    assert secret.encode() not in database.read_bytes()
    assert b"PRIVATE_AUTH_TOKEN" not in database.read_bytes()


@pytest.mark.parametrize("cancel", [False, True])
async def test_running_pipeline_commits_results_and_cancellation_keeps_only_admitted_work(
    tmp_path, cancel
):
    blocked, release = asyncio.Event(), asyncio.Event()
    requests = 0

    async def complete(request):
        nonlocal requests
        requests += 1
        if requests == 2:
            blocked.set()
            await release.wait()
        return web.json_response(
            {
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        )

    class SlowBrokenHook:
        def __init__(self, settings):
            pass

        async def handle(self, event, payload, ctx):
            await asyncio.sleep(0.02)
            raise RuntimeError("observer failed")

    source = tmp_path / "ongoing.jsonl"
    source.write_text(
        "".join(
            json.dumps(
                {
                    "id": f"request-{index}",
                    "token_name": f"session-{index}",
                    "created": "2026-08-31T12:00:00Z",
                    "messages": [{"role": "user", "content": "hello"}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                }
            )
            + "\n"
            for index in range(10)
        )
    )
    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    server = TestServer(app)
    await server.start_server()
    database = tmp_path / "ongoing.db"
    config = _config(source, "openai-messages", {}, str(server.make_url("")).rstrip("/"), database)
    config["pipeline"]["selector"]["settings"]["limit"] = 10
    config["pipeline"]["scheduler"]["settings"]["stop"] = {"session_count": 10}
    config["pipeline"]["executor"]["settings"]["stream"] = False
    config["hooks"] = {"queue_capacity": 1, "events": {"turn.completed": [{"hook": "broken"}]}}
    hooks = HookRegistry()
    hooks.register(HookSpec("broken", SlowBrokenHook, "slow observer"))
    cancellation = CancellationToken()

    def committed():
        with sqlite3.connect(database) as connection:
            return connection.execute("SELECT status,metrics_json FROM turns").fetchall()

    task = asyncio.create_task(
        Coordinator(hook_registry=hooks).execute(
            config,
            base_dir=tmp_path,
            cancellation=cancellation,
        )
    )
    try:
        await asyncio.wait_for(blocked.wait(), 5)

        async def wait_for_first_result():
            while not (rows := await asyncio.to_thread(committed)):
                await asyncio.sleep(0.01)
            return rows

        rows = await asyncio.wait_for(wait_for_first_result(), 5)
        assert not task.done()
        assert rows[0][0] == "succeeded"
        assert json.loads(rows[0][1])["e2e"]["availability"] == "available"
        if cancel:
            cancellation.cancel("user cancellation")
        else:
            release.set()
        run = await asyncio.wait_for(task, 10)
        rows = await asyncio.to_thread(committed)
        assert run.status == ("cancelled" if cancel else "succeeded")
        assert 1 <= len(rows) < 10 if cancel else len(rows) == 10
        assert run.handler_failure_count > 0
        assert run.counts["turns"] == len(rows)
    finally:
        release.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await server.close()


async def test_request_preparation_error_is_a_tool_failure_without_fake_attempt(tmp_path):
    from perf_benchmark.plugins import create_registry
    from perf_benchmark.plugins.executor.openai_chat import OpenAIChatExecutor

    class Broken(OpenAIChatExecutor):
        def build_request(self, value, settings):
            raise RuntimeError("request preparation bug")

    registry = create_registry()
    registry.register(
        stage="executor",
        name="broken",
        description="fail in preparation",
        settings_parser=registry.resolve("executor", "openai-chat").settings_parser,
    )(Broken)
    source, database = tmp_path / "preparation.jsonl", tmp_path / "preparation.db"
    _write(
        source,
        {
            "id": "request",
            "token_name": "session",
            "created": "2026-09-03T00:00:00Z",
            "messages": [{"role": "user", "content": "question"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 2},
        },
    )
    config = _config(source, "openai-messages", {}, "http://127.0.0.1:1", database)
    config["pipeline"]["executor"]["plugin"] = "broken"
    with pytest.raises(RuntimeError, match="request preparation bug"):
        await Coordinator(registry).execute(config, base_dir=tmp_path)
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT status FROM runs").fetchone() == ("failed",)
        assert connection.execute("SELECT count(*) FROM attempts").fetchone() == (0,)
        assert connection.execute("SELECT count(*) FROM turns").fetchone() == (0,)


async def test_execution_worker_death_fails_run_and_keeps_committed_turn(tmp_path):
    from perf_benchmark.plugins import create_registry
    from perf_benchmark.plugins.executor.openai_chat import OpenAIChatExecutor
    from perf_benchmark.runtime.go_executor import GoWorkerError

    runtimes = []

    class Captured(OpenAIChatExecutor):
        async def create_runtime(self, trial, ctx):
            runtime = await super().create_runtime(trial, ctx)
            runtimes.append(runtime)
            return runtime

    registry = create_registry()
    registry.register(
        stage="executor", name="captured", description="capture managed worker",
        settings_parser=registry.resolve("executor", "openai-chat").settings_parser,
    )(Captured)
    source, database = tmp_path / "worker.jsonl", tmp_path / "worker.db"
    source.write_text("".join(json.dumps({
        "id": f"request-{index}", "token_name": f"session-{index}",
        "created": "2026-09-03T00:00:00Z", "messages": [{"role": "user", "content": "question"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 2},
    }) + "\n" for index in range(2)))
    calls = 0
    finished = asyncio.Event()

    def committed():
        with sqlite3.connect(database) as connection:
            return connection.execute("SELECT count(*) FROM turns WHERE status='succeeded'").fetchone()[0]

    async def complete(request):
        nonlocal calls
        await request.read()
        calls += 1
        if calls == 1:
            return web.Response(body=b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n',
                                content_type="text/event-stream")
        async with asyncio.timeout(5):
            while not await asyncio.to_thread(committed):
                await asyncio.sleep(.01)
        process = runtimes[0].worker.process
        assert process is not None
        process.kill()
        await finished.wait()
        return web.Response()

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    async with TestServer(app) as server:
        config = _config(source, "openai-messages", {}, str(server.make_url("")), database)
        config["pipeline"]["selector"]["settings"]["limit"] = 2
        config["pipeline"]["scheduler"]["settings"]["stop"] = {"session_count": 2}
        config["pipeline"]["executor"]["plugin"] = "captured"
        try:
            with pytest.raises(GoWorkerError):
                await asyncio.wait_for(Coordinator(registry).execute(config, base_dir=tmp_path), 15)
        finally:
            finished.set()
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT status FROM runs").fetchone() == ("failed",)
        assert connection.execute("SELECT count(*) FROM turns WHERE status='succeeded'").fetchone() == (1,)
    assert calls == 2
    assert runtimes[0].worker.pending == {}
    assert runtimes[0].worker.process.returncode is not None
