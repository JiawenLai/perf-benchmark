from __future__ import annotations

import json
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from aiohttp import web

from perf_benchmark.application import run_benchmark
from perf_benchmark.config import (
    AppendActualOutputContextConfig,
    DatasetConfig,
    EffectiveConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    OutputConfig,
    TargetConfig,
    WarmupConfig,
)
from perf_benchmark.core.events import (
    PhaseChanged,
    RequestCompleted,
    RequestStarted,
    RunPhase,
    TrialCompleted,
    TrialDraining,
    TrialStarted,
)
from perf_benchmark.datasets.pipeline.feed import SqliteWorkloadFeed
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.engine.load_engine import LoadEngine


def test_warmup_ratio_is_a_typed_alternative_to_request_count() -> None:
    config = WarmupConfig(ratio=0.25, concurrency=2, data_source="trial-prefix")

    assert config.requests is None
    assert config.ratio == 0.25
    with pytest.raises(ValueError, match="exactly one"):
        WarmupConfig(
            requests=1,
            ratio=0.25,
            concurrency=2,
            data_source="trial-prefix",
        )


@pytest.mark.asyncio
async def test_event_publisher_can_freeze_warmup_phase() -> None:
    events = []
    publisher = EventPublisher(events.append, default_phase=RunPhase.WARMUP)

    await publisher.publish("run", "trial", RequestStarted("request"))
    await publisher.change_phase("run", "trial", RunPhase.STEADY)

    assert events[0].phase is RunPhase.WARMUP
    assert events[1].payload == PhaseChanged(RunPhase.WARMUP, RunPhase.STEADY)


@asynccontextmanager
async def _chat_server(call_count: list[int]):
    async def handler(_request: web.Request):
        call_count[0] += 1
        return web.json_response(
            {
                "choices": [{"message": {"content": "ok"}}],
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
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_application_warmup_uses_trial_prefix_but_excludes_results(
    tmp_path: Path, write_jsonl, monkeypatch
) -> None:
    source = write_jsonl(
        "requests.jsonl",
        [
            {
                "id": f"request-{index}",
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(3)
        ],
    )
    result_db = tmp_path / "results.db"
    calls = [0]
    events = []
    policies = []
    feeds = []
    run_trial = LoadEngine.run_trial

    async def record_run_trial(self, trial):
        assert isinstance(trial.feed, SqliteWorkloadFeed)
        feeds.append(trial.feed)
        policies.append(trial.policy)
        return await run_trial(self, trial)

    class RecordingPublisher(EventPublisher):
        async def publish(self, *args, **kwargs):
            event = await super().publish(*args, **kwargs)
            events.append(event)
            return event

    monkeypatch.setattr(
        "perf_benchmark.application.subscribers.EventPublisher", RecordingPublisher
    )
    monkeypatch.setattr(LoadEngine, "run_trial", record_run_trial)
    async with _chat_server(calls) as base_url:
        result = await run_benchmark(
            EffectiveConfig(
                target=TargetConfig(base_url=base_url, model="m", stream=False),
                dataset=DatasetConfig(path=source, work_dir=tmp_path / "work"),
                workload=FixedConcurrencyConfig(concurrency=2),
                warmup=WarmupConfig(
                    requests=2,
                    concurrency=1,
                    data_source="trial-prefix",
                ),
                output=OutputConfig(result_db=result_db, console=False),
            )
        )

    assert calls[0] == 5
    assert len(policies) == 2
    assert policies[0] is not policies[1]
    assert result.summary.total == result.summary.succeeded == 3
    lifecycle = [
        event
        for event in events
        if isinstance(event.payload, (TrialStarted, PhaseChanged, TrialDraining, TrialCompleted))
    ]
    assert [type(event.payload) for event in lifecycle] == [
        TrialStarted,
        PhaseChanged,
        PhaseChanged,
        TrialDraining,
        TrialCompleted,
    ]
    completed_phases = [
        event.phase for event in events if isinstance(event.payload, RequestCompleted)
    ]
    assert completed_phases.count(RunPhase.WARMUP) == 2
    assert completed_phases.count(RunPhase.STEADY) == 3
    for feed in feeds:
        with pytest.raises(RuntimeError, match="closed"):
            await feed.fetch_units_async()
    with sqlite3.connect(result_db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM request_results").fetchone()[0] == 3
        manifest = json.loads(connection.execute("SELECT manifest_json FROM runs").fetchone()[0])
        diagnostics = json.loads(
            connection.execute("SELECT diagnostics_json FROM trials").fetchone()[0]
        )
    scheduling = manifest["scheduling"][result.trial_id]
    assert [item["kind"] for item in scheduling["warmup"]] == ["request"]
    assert scheduling["warmup"][0]["scheduling_contract_version"] == "2"
    assert scheduling["measured"]["scheduling_contract_version"] == "2"
    assert scheduling["warmup"][0]["scheduling_policy_hash"] != scheduling["measured"][
        "scheduling_policy_hash"
    ]
    windows = diagnostics["online_metrics"]["phase_windows"]
    assert set(windows) == {"warmup", "steady", "drain"}
    assert windows["warmup"]["ended_offset_ns"] == windows["steady"]["started_offset_ns"]
    assert windows["steady"]["ended_offset_ns"] == windows["drain"]["started_offset_ns"]


@asynccontextmanager
async def _recording_chat_server(requests: list[list[dict[str, str]]]):
    async def handler(request: web.Request):
        messages = (await request.json())["messages"]
        requests.append(messages)
        answer = f"answer:{messages[-1]['content']}"
        return web.json_response(
            {
                "choices": [{"message": {"content": answer}}],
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
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_session_first_turn_warmup_is_two_phase_and_seeds_steady_context(
    tmp_path: Path, write_jsonl, monkeypatch, feed_resource_tracker
) -> None:
    source = write_jsonl(
        "conversations.jsonl",
        [
            {
                "id": f"{conversation}-{turn}",
                "conversation_id": conversation,
                "created": turn,
                "messages": [{"role": "user", "content": f"question-{conversation}-{turn}"}],
            }
            for conversation in ("a", "b")
            for turn in range(2)
        ],
    )
    result_db = tmp_path / "session-results.db"
    requests: list[list[dict[str, str]]] = []
    policies = []
    feeds = []
    run_trial = LoadEngine.run_trial

    async def record_run_trial(self, trial):
        policies.append(trial.policy)
        feeds.append(trial.feed)
        return await run_trial(self, trial)

    monkeypatch.setattr(LoadEngine, "run_trial", record_run_trial)

    async with _recording_chat_server(requests) as base_url:
        result = await run_benchmark(
            EffectiveConfig(
                target=TargetConfig(base_url=base_url, model="m", stream=False),
                dataset=DatasetConfig(
                    path=source,
                    work_dir=tmp_path / "work",
                    builder="conversation",
                ),
                workload=FixedActiveSessionsConfig(
                    active_sessions=2,
                    max_in_flight_requests=2,
                    think_time={"kind": "zero"},
                    context=AppendActualOutputContextConfig(),
                    warmup_first_turn=True,
                ),
                output=OutputConfig(result_db=result_db, console=False),
            )
        )

    assert [len(messages) for messages in requests] == [1, 1, 3, 3]
    assert len(policies) == 2
    assert policies[0] is not policies[1]
    assert all(isinstance(feed, SqliteWorkloadFeed) for feed in feeds)
    assert len(feeds) == 2
    feed_resource_tracker.assert_released_once(2)
    for feed in feeds:
        with pytest.raises(RuntimeError, match="closed"):
            await feed.fetch_units_async()
    assert all(
        messages[1]["content"] == f"answer:{messages[0]['content']}" for messages in requests[2:]
    )
    assert result.summary.total == result.summary.succeeded == 2
    assert result.summary.sessions_started == result.summary.sessions_completed == 2
    with sqlite3.connect(result_db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM request_results").fetchone()[0] == 2
        manifest = json.loads(connection.execute("SELECT manifest_json FROM runs").fetchone()[0])
    scheduling = manifest["scheduling"][result.trial_id]
    assert [item["kind"] for item in scheduling["warmup"]] == ["first-turn"]
    assert scheduling["warmup"][0]["scheduling_contract_version"] == "2"
    assert scheduling["measured"]["scheduling_contract_version"] == "2"
    assert [item["name"] for item in manifest["components"]["event_subscribers"]] == [
        "online-metrics",
        "first-turn-state",
        "sqlite-result-store",
    ]
    assert not list((tmp_path / "work").glob("first-turn-*.db*"))
