from __future__ import annotations

import json
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from aiohttp import web

from perf_benchmark.application import run_benchmark
from perf_benchmark.application.components import create_run_snapshot
from perf_benchmark.config.benchmark_definition import compile_mapping
from perf_benchmark.datasets.preparation.routes import resolve_profile_binding
from perf_benchmark.results.reports import ReportQueryService


def _definition(tmp_path: Path, base_url: str) -> dict[str, object]:
    return {
        "benchmark": {
            "seed": 19,
            "fact_store": {"database": str(tmp_path / "facts.sqlite")},
        },
        "activations": [
            {
                "name": "corpus-under-test",
                "plugin": "builtin/jsonl-dataset",
                "config": {
                    "path": str(tmp_path / "requests.jsonl"),
                    "profile": "openai-messages",
                },
            },
            {
                "name": "selection-under-test",
                "plugin": "builtin/selection",
            },
            {
                "name": "load-under-test",
                "plugin": "builtin/fixed-concurrency",
                "config": {
                    "concurrency": 1,
                    "measured_candidates_count": 1,
                    "warmup": {"kind": "disabled"},
                },
            },
            {
                "name": "api-under-test",
                "plugin": "builtin/openai-chat",
                "config": {
                    "base_url": base_url,
                    "model": "local-model",
                    "stream": False,
                },
            },
        ],
    }


def _session_definition(tmp_path: Path, base_url: str) -> dict[str, object]:
    return {
        "benchmark": {
            "seed": 23,
            "fact_store": {"database": str(tmp_path / "session-facts.sqlite")},
        },
        "activations": [
            {
                "name": "conversation-corpus",
                "plugin": "builtin/sharegpt-dataset",
                "config": {"path": str(tmp_path / "sessions.jsonl")},
            },
            {"name": "session-selection", "plugin": "builtin/selection"},
            {
                "name": "session-load",
                "plugin": "builtin/fixed-active-sessions",
                "config": {
                    "active_sessions": 1,
                    "max_in_flight_requests": 1,
                    "think_time": {"kind": "zero"},
                    "context": {"kind": "recorded"},
                    "skip_first_turn": False,
                    "max_request_turns": 2,
                    "error_policy": "end-session",
                    "on_exhaustion": "stop",
                    "ready_selection": "round-robin",
                    "session_reselection_probability": 0,
                    "measured_candidates_count": 1,
                    "repetitions": 1,
                    "allocation": {
                        "points": "reuse",
                        "repetitions": "disjoint",
                        "on_exhaustion": "cycle",
                    },
                    "warmup": {"kind": "disabled"},
                },
            },
            {
                "name": "session-api",
                "plugin": "builtin/openai-chat",
                "config": {
                    "base_url": base_url,
                    "model": "local-model",
                    "stream": False,
                },
            },
        ],
    }


@asynccontextmanager
async def _chat_server():
    calls = 0

    async def handler(_request: web.Request) -> web.Response:
        nonlocal calls
        calls += 1
        return web.json_response(
            {
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        )

    app = web.Application()
    app.router.add_post("/v1/chat/completions", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}", lambda: calls
    finally:
        await runner.cleanup()


def test_definition_factories_freeze_normalized_plugin_provenance(tmp_path: Path) -> None:
    config = compile_mapping(_definition(tmp_path, "http://127.0.0.1:9"))
    profile = resolve_profile_binding(
        config.dataset.profile,
        config.dataset.profile_settings,
    )

    snapshot = create_run_snapshot(
        config,
        profile_binding=profile,
        input_kind=profile.definition.capabilities.input_kinds[0],
    )

    assert [item["name"] for item in snapshot.plugin_set] == [
        "corpus-under-test",
        "selection-under-test",
        "load-under-test",
        "api-under-test",
    ]
    assert snapshot.plugin_set[2]["config"]["concurrency"] == 1
    assert snapshot.plugin_set[3]["manifest"]["factory"].endswith(
        "openai_chat.OpenAIChatPluginFactory"
    )
    assert {item["contract"] for item in snapshot.contract_bindings} == {
        "dataset",
        "selection",
        "workload",
        "protocol",
    }
    with pytest.raises(TypeError):
        snapshot.plugin_set[0]["config"]["path"] = "other.jsonl"


@pytest.mark.asyncio
async def test_definition_executes_local_run_and_persists_complete_facts(
    tmp_path: Path,
) -> None:
    (tmp_path / "requests.jsonl").write_text(
        json.dumps(
            {
                "id": "request-1",
                "messages": [{"role": "user", "content": "hello"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                "token_name": "user-1",
                "created": "2026-08-20T00:00:00Z",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    async with _chat_server() as (base_url, calls):
        config = compile_mapping(_definition(tmp_path, base_url))
        result = await run_benchmark(config, run_id="plugin-run")

    assert calls() == 1
    assert result.summary.offered == result.summary.succeeded == 1
    with sqlite3.connect(result.result_db) as connection:
        run = connection.execute(
            "SELECT status,provenance_json FROM runs WHERE run_id='plugin-run'"
        ).fetchone()
        trial = connection.execute(
            "SELECT trial_id, status FROM trials WHERE run_id='plugin-run'"
        ).fetchone()
        attempts = connection.execute(
            "SELECT COUNT(*) FROM request_results WHERE trial_id LIKE 'plugin-run%'"
        ).fetchone()[0]

    assert run[0] == trial[1] == "completed"
    provenance = json.loads(run[1])
    assert [item["name"] for item in provenance["plugin_bindings"]] == [
        "corpus-under-test",
        "selection-under-test",
        "load-under-test",
        "api-under-test",
    ]
    assert attempts == 1
    report = ReportQueryService(result.result_db).load_trial(trial[0])
    assert report.status == report.run_status == "completed"
    assert report.trial_facts["selection_id"]
    assert report.trial_facts["prepared_workload_identity"]
    assert report.summary


@pytest.mark.asyncio
async def test_session_plugins_execute_turns_and_persist_session_facts(tmp_path: Path) -> None:
    (tmp_path / "sessions.jsonl").write_text(
        json.dumps(
            {
                "id": "conversation-1",
                "conversations": [
                    {"from": "human", "value": "first question"},
                    {"from": "gpt", "value": "first answer"},
                    {"from": "human", "value": "second question"},
                    {"from": "gpt", "value": "second answer"},
                ],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    async with _chat_server() as (base_url, calls):
        config = compile_mapping(_session_definition(tmp_path, base_url))
        result = await run_benchmark(config, run_id="session-plugin-run")

    assert calls() == 2
    assert result.summary.offered == result.summary.succeeded == 2
    with sqlite3.connect(result.result_db) as connection:
        session = connection.execute(
            "SELECT source_unit_id,outcome,turns_started,turns_completed FROM session_results"
        ).fetchone()
        turns = connection.execute(
            "SELECT COUNT(*),COUNT(DISTINCT session_id),COUNT(DISTINCT turn_id) "
            "FROM request_results WHERE session_id IS NOT NULL"
        ).fetchone()
        runtime = connection.execute(
            "SELECT trial_session_supply,active_session_capacity FROM session_runtime_facts"
        ).fetchone()

    assert session == ("conversation-1", "success", 2, 2)
    assert turns == (2, 1, 2)
    assert runtime == (1, 1)
