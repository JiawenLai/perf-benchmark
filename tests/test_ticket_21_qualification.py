from __future__ import annotations

import asyncio
import json
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

import pytest
from aiohttp import payload, web

from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.core.runtime import RequestSpec
from perf_benchmark.plugins.protocol.openai_chat.runtime import OpenAIChatEncoder, OpenAIChatTarget
from perf_benchmark.protocols.transport import AioHttpTransport
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.schema import ResultDatabase
from result_facts_support import STEADY_POLICY, run_facts, trial_facts


pytestmark = pytest.mark.qualification


def _write_messages(path: Path, count: int, content_size: int = 128) -> None:
    content = "x" * content_size
    with path.open("w", encoding="utf-8") as stream:
        for index in range(count):
            stream.write(
                json.dumps(
                    {
                        "id": f"request-{index}",
                        "token_name": "qualification-user",
                        "created": f"2026-08-10T00:00:{index % 60:02d}Z",
                        "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                        "messages": [{"role": "user", "content": content}],
                    },
                    separators=(",", ":"),
                )
                + "\n"
            )


def _prepare_child(source: Path, work_dir: Path, count: int) -> dict[str, float | int | str]:
    script = f"""
import json, resource, sys, time
from pathlib import Path
from perf_benchmark.application.preparation.dataset_preparation import preparation_config
from perf_benchmark.corpus.engine import CorpusEngine
from perf_benchmark.datasets.preparation.routes import resolve_preparation_route
from perf_benchmark.datasets.preparation.configuration import derive_preparation_intent
from perf_benchmark.plugins.host.contracts import DefinitionCompileContext
from perf_benchmark.plugins.host.registry import plugin_registry
from perf_benchmark.scheduling.specs import FixedConcurrencyConfig

source = Path({str(source)!r})
work = Path({str(work_dir)!r})
dataset = plugin_registry().create(
    'dataset',
    'openai-messages-dataset',
    {{'path': source, 'work_dir': work, 'memory_budget_mb': 64, 'prefetch_mb': 32}},
    context=DefinitionCompileContext(work / 'facts.sqlite'),
)
config = preparation_config(dataset.provider.config, FixedConcurrencyConfig(concurrency=1))
route = resolve_preparation_route(derive_preparation_intent(config), dataset_provider=dataset.provider)
preparer = CorpusEngine(work)
started = time.perf_counter()
first = preparer.prepare(config, route=route, global_seed=2024, dataset_identity=dataset.manifest())
first_s = time.perf_counter() - started
started = time.perf_counter()
second = preparer.prepare(config, route=route, global_seed=2024, dataset_identity=dataset.manifest())
second_s = time.perf_counter() - started
rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
rss_mb = rss / (1024 * 1024) if sys.platform == 'darwin' else rss / 1024
print(json.dumps({{'count': {count}, 'identity_equal': first.artifact_identity == second.artifact_identity, 'cache_status': second.cache_status, 'first_s': first_s, 'cache_hit_s': second_s, 'rss_mb': rss_mb}}))
"""
    import subprocess

    completed = subprocess.run(
        [sys.executable, "-c", script],
        check=True,
        capture_output=True,
        text=True,
        timeout=900,
    )
    lines = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
    return json.loads(lines[-1])


def test_canonical_preparation_rss_is_bounded_and_cache_hit_is_recorded(tmp_path: Path) -> None:
    evidence = []
    for count in (4_000, 8_000):
        source = tmp_path / f"large-{count}.jsonl"
        _write_messages(source, count=count)
        evidence.append(_prepare_child(source, tmp_path / f"work-{count}", count))

    assert all(item["identity_equal"] is True for item in evidence)
    assert all(item["cache_status"] == "hit" for item in evidence)
    assert all(item["cache_hit_s"] < item["first_s"] for item in evidence)
    rss_values = [item["rss_mb"] for item in evidence]
    assert max(rss_values) < 256
    assert max(rss_values) - min(rss_values) < 64
    print(json.dumps(evidence, sort_keys=True))


def _request_spec(text: str, ordinal: int | str = "qualification") -> RequestSpec:
    suffix = str(ordinal)
    return RequestSpec(
        run_id="qualification-run",
        trial_id="qualification-trial",
        request_id=f"qualification-request-{suffix}",
        attempt_id=f"qualification-attempt-{suffix}",
        source_request_id=f"qualification-source-{suffix}",
        session_id=None,
        turn_id=None,
        input=ChatInput((Message("user", text),)),
        max_output_tokens=1,
        metadata={},
        scheduled_offset_ns=0,
        monotonic_origin_ns=0,
    )


@pytest.mark.asyncio
async def test_one_million_token_request_keeps_one_canonical_body_and_one_wire_body(
    monkeypatch,
) -> None:
    text = "token " * 1_000_000
    assert text.count("token") == 1_000_000
    spec = _request_spec(text)
    request = OpenAIChatEncoder().encode(
        spec,
        OpenAIChatTarget(base_url="http://127.0.0.1", model="qualification"),
    )
    assert request.json_body is not None
    assert request.json_body["messages"][0]["content"] == text
    captured: list[bytes] = []
    original_payload = payload.JsonPayload.__init__

    def record_payload(instance, value, *args, **kwargs):
        original_payload(instance, value, *args, **kwargs)
        captured.append(instance._value)

    monkeypatch.setattr(payload.JsonPayload, "__init__", record_payload)

    async def handler(incoming):
        wire_body = await incoming.read()
        assert wire_body.count(text.encode()) == 1
        return web.Response()

    app = web.Application(client_max_size=16 * 1024 * 1024)
    app.router.add_post("/", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    transport = AioHttpTransport()
    try:
        request = request.__class__(
            f"http://127.0.0.1:{port}/", request.headers, request.json_body, timeout_s=5
        )
        async with transport.send(request, attempt_id="qualification-attempt") as response:
            assert response.status == 200
    finally:
        await transport.close()
        await runner.cleanup()

    assert len(captured) == 1
    assert captured[0].count(text.encode()) == 1
    assert len(captured[0]) < len(text.encode()) * 2


@pytest.mark.asyncio
async def test_thousand_concurrency_uses_bounded_feed_and_fact_queues(
    tmp_path: Path, monkeypatch
) -> None:
    import perf_benchmark.results.ingestion as ingestion_module

    ingestion = PersistedFactIngestion(
        ResultDatabase(tmp_path / "facts.db"), batch_size=32, queue_size=64
    )
    write_started, allow_write = threading.Event(), threading.Event()
    original_write = ingestion_module._write_batch

    def blocking_write(database, batch):
        write_started.set()
        allow_write.wait()
        original_write(database, batch)

    monkeypatch.setattr(ingestion_module, "_write_batch", blocking_write)
    await ingestion.start()
    try:
        ingestion.begin_run(
            "qualification-run",
            effective_config={},
            run_facts=run_facts(),
        )
        ingestion.begin_trial(
            "qualification-trial",
            "qualification-run",
            workload_kind="fixed-concurrency",
            config={"concurrency": 1},
            projection_policy={"steady": STEADY_POLICY},
            trial_facts=trial_facts(),
        )
        producers = [asyncio.create_task(ingestion.ingest(_event(index))) for index in range(1_000)]
        # The qualification suite can run after a large number of subprocess
        # and SQLite tests; allow startup scheduling slack without changing the
        # bounded-queue assertions below.
        assert await asyncio.to_thread(write_started.wait, 10)
        for _ in range(1_000):
            if ingestion.queue_high_water == ingestion.queue.maxsize:
                break
            await asyncio.sleep(0)
        assert ingestion.queue_high_water == ingestion.queue.maxsize
        assert sum(not producer.done() for producer in producers) > ingestion.queue.maxsize
        allow_write.set()
        await asyncio.gather(*producers)
        assert ingestion.queue_high_water <= 64
    finally:
        allow_write.set()
        await ingestion.close()


def _event(index: int):
    from perf_benchmark.core.events import EventEnvelope, RequestCompleted, RunPhase
    from perf_benchmark.core.runtime import RequestResult, RequestOutcome

    return EventEnvelope(
        event_id=f"event-{index}",
        sequence=index,
        schema_version=1,
        run_id="qualification-run",
        trial_id="qualification-trial",
        phase=RunPhase.STEADY,
        wall_time=datetime.now(timezone.utc),
        monotonic_offset_ns=index,
        payload=RequestCompleted(
            f"request-{index}",
            RequestResult(
                spec=_request_spec("x", index),
                outcome=RequestOutcome.SUCCESS,
                scheduled_offset_ns=0,
                started_offset_ns=1,
                first_output_offset_ns=2,
                completed_offset_ns=3,
                http_status=200,
            ),
        ),
    )
