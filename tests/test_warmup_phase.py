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
from perf_benchmark.engine.events import EventPublisher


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


def test_request_and_first_turn_warmups_are_explicitly_mutually_exclusive(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValueError, match="warmup currently requires independent"):
        EffectiveConfig(
            target=TargetConfig(base_url="http://unused", model="model"),
            dataset=DatasetConfig(
                path=tmp_path / "unused.jsonl", work_dir=tmp_path / "work"
            ),
            workload=FixedActiveSessionsConfig(
                active_sessions=1,
                max_in_flight_requests=1,
                think_time={"kind": "zero"},
                context=AppendActualOutputContextConfig(),
                warmup_first_turn=True,
            ),
            warmup=WarmupConfig(
                requests=1,
                concurrency=1,
                data_source="trial-prefix",
            ),
            output=OutputConfig(result_db=tmp_path / "results.db"),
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
async def test_application_enters_one_trial_lifecycle_with_request_warmup(
    tmp_path: Path, write_jsonl, monkeypatch, feed_resource_tracker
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

    class RecordingPublisher(EventPublisher):
        async def publish(self, *args, **kwargs):
            event = await super().publish(*args, **kwargs)
            events.append(event)
            return event

    monkeypatch.setattr(
        "perf_benchmark.application.subscribers.EventPublisher", RecordingPublisher
    )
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
    feed_resource_tracker.assert_released_once(2)
    with sqlite3.connect(result_db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM trials").fetchone()[0] == 1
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
