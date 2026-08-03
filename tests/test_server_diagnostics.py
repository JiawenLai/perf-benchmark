from __future__ import annotations

from contextlib import asynccontextmanager
import json
import sqlite3

import pytest
from aiohttp import web

from perf_benchmark.protocols.server_diagnostics import (
    configured_server_diagnostics_bindings,
)
from perf_benchmark.application import run_benchmark
from perf_benchmark.config import (
    DatasetConfig,
    EffectiveConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    HuggingFaceSourceConfig,
    LocalTokenizerConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.core.resource_identity import ResolvedHubRevision
from perf_benchmark.datasets.io import hub_cache


@asynccontextmanager
async def _service(*, metric_status: int = 200, metric_type: str = "text/plain"):
    async def metrics(_request):
        return web.Response(
            text="# TYPE requests_total counter\nrequests_total 1\n",
            status=metric_status,
            content_type=metric_type,
        )

    app = web.Application()
    app.router.add_get("/metrics", metrics)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    try:
        yield f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
    finally:
        await runner.cleanup()


@asynccontextmanager
async def _benchmark_service(*, metric_status: int = 200):
    state = {
        "requests": 0,
        "metric_reads": 0,
        "model_reads": 0,
        "request_models": [],
    }

    async def models(_request):
        state["model_reads"] += 1
        return web.json_response({"data": [{"id": "model"}]})

    async def chat(request):
        payload = await request.json()
        state["requests"] += 1
        state["request_models"].append(payload["model"])
        return web.json_response(
            {
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        )

    async def metrics(_request):
        state["metric_reads"] += 1
        return web.Response(
            text=f"# TYPE requests_total counter\nrequests_total {state['requests']}\n",
            status=metric_status,
            content_type="text/plain",
        )

    app = web.Application()
    app.router.add_get("/v1/models", models)
    app.router.add_post("/v1/chat/completions", chat)
    app.router.add_get("/metrics", metrics)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    try:
        yield f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}", state
    finally:
        await runner.cleanup()


def _target(base_url: str, **diagnostics) -> TargetConfig:
    return TargetConfig(
        base_url=base_url,
        model="model",
        protocol={"kind": "openai-chat", "stream": False},
        server_diagnostics=(
            {
                "kind": "prometheus-counters",
                "metric_names": ("requests_total",),
                **diagnostics,
            },
        ),
    )


@pytest.mark.asyncio
async def test_prometheus_probe_requires_http_and_media_contract() -> None:
    async with _service(metric_status=404) as base_url:
        factory = configured_server_diagnostics_bindings(_target(base_url))[0].factory
        collector = factory()
        assert (await collector.probe())["reason"] == "http_404"
        assert factory() is not collector
        assert factory().failure is None

    async with _service(metric_type="application/json") as base_url:
        collector = configured_server_diagnostics_bindings(_target(base_url))[0].factory()
        assert (await collector.probe())["reason"] == "content_type"

    async with _service() as base_url:
        collector = configured_server_diagnostics_bindings(_target(base_url))[0].factory()
        result = await collector.probe()

    assert result["status"] == "available"
    assert result["content_type"] == "text/plain"


@pytest.mark.asyncio
async def test_trial_persists_exact_counter_delta(
    tmp_path, write_jsonl
) -> None:
    source = write_jsonl(
        "requests.jsonl",
        [{"id": "one", "messages": [{"role": "user", "content": "hello"}]}],
    )
    result_db = tmp_path / "results.db"
    async with _benchmark_service() as (base_url, state):
        await run_benchmark(
            EffectiveConfig(
                target=_target(base_url),
                dataset=DatasetConfig(
                    path=source,
                    adapter={"kind": "openai-messages"},
                    work_dir=tmp_path / "work",
                ),
                workload=FixedConcurrencyConfig(concurrency=1),
                warmup={"kind": "disabled"},
                results=ResultsConfig(database=result_db, reporters=()),
            )
        )

    with sqlite3.connect(result_db) as connection:
        manifest = json.loads(
            connection.execute("SELECT manifest_json FROM runs").fetchone()[0]
        )
        diagnostics = json.loads(
            connection.execute("SELECT diagnostics_json FROM trials").fetchone()[0]
        )["server_diagnostics"]["prometheus-counters[0]"]
    assert manifest["server_diagnostics_probe"]["plugins"]["prometheus-counters[0]"][
        "status"
    ] == "available"
    assert diagnostics["metrics"]["requests_total"]["delta"] == 1
    assert state == {
        "requests": 1,
        "metric_reads": 3,
        "model_reads": 1,
        "request_models": ["model"],
    }


@pytest.mark.asyncio
async def test_unavailable_probe_disables_trial_diagnostic_captures(
    tmp_path, write_jsonl
) -> None:
    source = write_jsonl(
        "unavailable-metrics.jsonl",
        [{"id": "one", "messages": [{"role": "user", "content": "hello"}]}],
    )
    result_db = tmp_path / "unavailable-metrics.db"
    async with _benchmark_service(metric_status=404) as (base_url, state):
        result = await run_benchmark(
            EffectiveConfig(
                target=_target(base_url),
                dataset=DatasetConfig(
                    path=source,
                    adapter={"kind": "openai-messages"},
                    work_dir=tmp_path / "unavailable-metrics-work",
                ),
                workload=FixedConcurrencyConfig(concurrency=1),
                warmup={"kind": "disabled"},
                results=ResultsConfig(database=result_db, reporters=()),
            )
        )

    with sqlite3.connect(result_db) as connection:
        manifest = json.loads(
            connection.execute("SELECT manifest_json FROM runs").fetchone()[0]
        )
        diagnostics = json.loads(
            connection.execute("SELECT diagnostics_json FROM trials").fetchone()[0]
        )
    assert result.summary.succeeded == 1
    assert manifest["server_diagnostics_probe"]["plugins"]["prometheus-counters[0]"][
        "reason"
    ] == "http_404"
    assert diagnostics["server_diagnostics"] == {}
    assert state == {
        "requests": 1,
        "metric_reads": 1,
        "model_reads": 1,
        "request_models": ["model"],
    }


@pytest.mark.asyncio
async def test_duplicate_diagnostic_kinds_persist_each_binding_fact(
    tmp_path, write_jsonl
) -> None:
    source = write_jsonl(
        "duplicate-diagnostics.jsonl",
        [{"id": "one", "messages": [{"role": "user", "content": "hello"}]}],
    )
    result_db = tmp_path / "duplicate-diagnostics.db"
    async with _benchmark_service() as (base_url, state):
        await run_benchmark(
            EffectiveConfig(
                target=TargetConfig(
                    base_url=base_url,
                    model="model",
                    protocol={"kind": "openai-chat", "stream": False},
                    server_diagnostics=(
                        {
                            "kind": "prometheus-counters",
                            "metric_names": ("requests_total",),
                        },
                        {
                            "kind": "prometheus-counters",
                            "metric_names": ("requests_total",),
                        },
                    ),
                ),
                dataset=DatasetConfig(
                    path=source,
                    adapter={"kind": "openai-messages"},
                    work_dir=tmp_path / "duplicate-diagnostics-work",
                ),
                workload=FixedConcurrencyConfig(concurrency=1),
                warmup={"kind": "disabled"},
                results=ResultsConfig(database=result_db, reporters=()),
            )
        )

    with sqlite3.connect(result_db) as connection:
        manifest = json.loads(
            connection.execute("SELECT manifest_json FROM runs").fetchone()[0]
        )
        diagnostics = json.loads(
            connection.execute("SELECT diagnostics_json FROM trials").fetchone()[0]
        )["server_diagnostics"]
    expected = {"prometheus-counters[0]", "prometheus-counters[1]"}
    assert set(manifest["server_diagnostics_probe"]["plugins"]) == expected
    assert set(diagnostics) == expected
    assert all(item["plugin"] == "prometheus-counters" for item in diagnostics.values())
    assert all(item["metrics"]["requests_total"]["delta"] == 1 for item in diagnostics.values())
    assert state["metric_reads"] == 6


@pytest.mark.asyncio
async def test_application_stops_when_required_diagnostic_probe_is_unavailable(
    tmp_path, write_jsonl
) -> None:
    source = write_jsonl(
        "required-diagnostics.jsonl",
        [{"id": "one", "messages": [{"role": "user", "content": "hello"}]}],
    )
    async with _benchmark_service(metric_status=404) as (base_url, state):
        with pytest.raises(ValueError, match="server diagnostics unavailable: http_404"):
            await run_benchmark(
                EffectiveConfig(
                    target=_target(base_url, on_unavailable="error"),
                    dataset=DatasetConfig(
                        path=source,
                        adapter={"kind": "openai-messages"},
                        work_dir=tmp_path / "required-diagnostics-work",
                    ),
                    workload=FixedConcurrencyConfig(concurrency=1),
                    warmup={"kind": "disabled"},
                    results=ResultsConfig(
                        database=tmp_path / "required-diagnostics.db", reporters=()
                    ),
                )
            )

    assert state["requests"] == 0
    assert state["model_reads"] == 1
    assert state["metric_reads"] == 1


@pytest.mark.asyncio
async def test_impossible_fixed_concurrency_makes_no_target_diagnostics_or_mysql_calls(
    tmp_path, write_jsonl, monkeypatch
) -> None:
    source = write_jsonl(
        "insufficient.jsonl",
        [{"id": "one", "messages": [{"role": "user", "content": "hello"}]}],
    )
    mysql_checks: list[str] = []
    monkeypatch.setattr(
        "perf_benchmark.application._check_mysql_connection",
        lambda config, _plugin=None: mysql_checks.append(config.host),
    )
    result_db = tmp_path / "results.db"
    async with _benchmark_service() as (base_url, state):
        with pytest.raises(ValueError) as captured:
            await run_benchmark(
                EffectiveConfig(
                    target=_target(base_url),
                    dataset=DatasetConfig(
                        path=source,
                        adapter={"kind": "openai-messages"},
                        work_dir=tmp_path / "work",
                    ),
                    workload=FixedConcurrencyConfig(concurrency=2),
                    warmup={"kind": "disabled"},
                    results=ResultsConfig(
                        database=result_db,
                        reporters=(),
                        sinks=({"kind": "mysql", "host": "mysql.invalid"},),
                    ),
                )
            )

    message = str(captured.value)
    assert "eligible_count=1" in message
    assert "warmup_reserved=0" in message
    assert "measured_reserved=2" in message
    assert "required=2" in message
    assert "configured_target=2" in message
    assert state == {
        "requests": 0,
        "metric_reads": 0,
        "model_reads": 0,
        "request_models": [],
    }
    assert mysql_checks == []
    assert not result_db.exists()
    assert tuple((tmp_path / "work").glob("prepared-*.db"))


@pytest.mark.asyncio
async def test_impossible_fixed_active_sessions_makes_no_external_calls(
    tmp_path, write_jsonl, monkeypatch
) -> None:
    source = write_jsonl(
        "insufficient-sessions.jsonl",
        [
            {
                "id": f"one-{turn}",
                "conversation_id": "one",
                "created": turn,
                "messages": [{"role": "user", "content": f"hello-{turn}"}],
            }
            for turn in range(2)
        ],
    )
    mysql_checks: list[str] = []
    monkeypatch.setattr(
        "perf_benchmark.application._check_mysql_connection",
        lambda config, _plugin=None: mysql_checks.append(config.host),
    )
    result_db = tmp_path / "session-results.db"
    async with _benchmark_service() as (base_url, state):
        with pytest.raises(ValueError) as captured:
            await run_benchmark(
                EffectiveConfig(
                    target=_target(base_url),
                    dataset=DatasetConfig(
                        path=source,
                        adapter={"kind": "openai-messages"},
                        builder={"kind": "conversation-trace"},
                        work_dir=tmp_path / "session-work",
                    ),
                    selection={"measured_count": 1},
                    workload=FixedActiveSessionsConfig(
                        active_sessions=2,
                        max_in_flight_requests=2,
                        think_time={"kind": "zero"},
                    ),
                    warmup={"kind": "disabled"},
                    results=ResultsConfig(
                        database=result_db,
                        reporters=(),
                        sinks=({"kind": "mysql", "host": "mysql.invalid"},),
                    ),
                )
            )

    message = str(captured.value)
    assert "eligible_count=1" in message
    assert "warmup_reserved=0" in message
    assert "measured_reserved=2" in message
    assert "required=2" in message
    assert "configured_target=2" in message
    assert state == {
        "requests": 0,
        "metric_reads": 0,
        "model_reads": 0,
        "request_models": [],
    }
    assert mysql_checks == []
    assert not result_db.exists()
    assert tuple((tmp_path / "session-work").glob("prepared-*.db"))


@pytest.mark.asyncio
async def test_skip_first_turn_rejects_sessions_without_executable_turns_before_io(
    tmp_path, write_jsonl, monkeypatch
) -> None:
    source = write_jsonl(
        "empty-after-skip.jsonl",
        [
            {
                "id": "one-0",
                "conversation_id": "one",
                "created": 0,
                "messages": [{"role": "user", "content": "recorded first turn"}],
            }
        ],
    )
    mysql_checks: list[str] = []
    monkeypatch.setattr(
        "perf_benchmark.application._check_mysql_connection",
        lambda config, _plugin=None: mysql_checks.append(config.host),
    )
    result_db = tmp_path / "skip-first-results.db"
    async with _benchmark_service() as (base_url, state):
        with pytest.raises(ValueError) as captured:
            await run_benchmark(
                EffectiveConfig(
                    target=_target(base_url),
                    dataset=DatasetConfig(
                        path=source,
                        adapter={"kind": "openai-messages"},
                        builder={"kind": "conversation-trace"},
                        work_dir=tmp_path / "skip-first-work",
                    ),
                    selection={"measured_count": 1},
                    workload=FixedActiveSessionsConfig(
                        active_sessions=1,
                        max_in_flight_requests=1,
                        skip_first_turn=True,
                        think_time={"kind": "zero"},
                    ),
                    warmup={"kind": "disabled"},
                    results=ResultsConfig(
                        database=result_db,
                        reporters=(),
                        sinks=({"kind": "mysql", "host": "mysql.invalid"},),
                    ),
                )
            )

    message = str(captured.value)
    assert "eligible_count=0" in message
    assert "configured_target=1" in message
    assert state == {
        "requests": 0,
        "metric_reads": 0,
        "model_reads": 0,
        "request_models": [],
    }
    assert mysql_checks == []
    assert not result_db.exists()


@pytest.mark.asyncio
async def test_length_pair_selectors_are_frozen_in_component_graph(tmp_path, write_jsonl) -> None:
    source = write_jsonl(
        "length-pairs.jsonl",
        [
            {"id": "two", "prompt": "two", "input_len": 2, "output_len": 1},
            {"id": "three", "prompt": "three", "input_len": 3, "output_len": 1},
        ],
    )
    result_db = tmp_path / "length-pairs.db"
    async with _benchmark_service() as (base_url, _state):
        await run_benchmark(
            EffectiveConfig(
                target=TargetConfig(
                    base_url=base_url,
                    model="model",
                    protocol={"kind": "openai-chat", "stream": False},
                ),
                dataset=DatasetConfig(
                    path=source,
                    adapter={"kind": "gsm8k"},
                    work_dir=tmp_path / "length-pairs-work",
                ),
                selection={"measured_count": 1},
                workload=FixedConcurrencyConfig(concurrency=1),
                trials={
                    "kind": "sweep",
                    "concurrencies": (1,),
                    "length_pairs": ((2, 1), (3, 1)),
                },
                warmup={"kind": "disabled"},
                results=ResultsConfig(database=result_db, reporters=()),
            )
        )

    with sqlite3.connect(result_db) as connection:
        manifest = json.loads(
            connection.execute("SELECT manifest_json FROM runs").fetchone()[0]
        )
    graphs = manifest["trial_preparation"]["selection_component_graphs"]
    assert len(graphs) == 2
    assert len({item["component_graph_hash"] for item in graphs.values()}) == 2
    ranges = set()
    for item in graphs.values():
        bindings = item["component_graph"]
        selector_index = next(
            index
            for index, binding in enumerate(bindings)
            if binding["slot"] == "selector" and binding["plugin"] == "input-token-range"
        )
        protocol_index = next(
            index for index, binding in enumerate(bindings) if binding["slot"] == "protocol-client"
        )
        assert selector_index < protocol_index
        config = bindings[selector_index]["config"]
        ranges.add((config["minimum"], config["maximum"]))
    assert ranges == {(2, 2), (3, 3)}
    assert all(binding["plugin"] != "input-token-range" for binding in manifest["component_graph"])


@pytest.mark.asyncio
async def test_auto_tokenizer_with_empty_target_model_fails_before_target_io(
    tmp_path, write_jsonl
) -> None:
    source = write_jsonl(
        "auto-tokenizer.jsonl",
        [{"id": "one", "question": "What is 2+2?", "answer": "4"}],
    )
    async with _benchmark_service() as (base_url, state):
        with pytest.raises(ValueError) as captured:
            await run_benchmark(
                EffectiveConfig(
                    target=TargetConfig(base_url=base_url, model=""),
                    dataset=DatasetConfig(
                        path=source,
                        adapter={"kind": "gsm8k"},
                        tokenizer={"kind": "auto", "on_unmatched": "error"},
                        work_dir=tmp_path / "auto-work",
                    ),
                    selection={
                        "measured_count": 1,
                        "selectors": ({"kind": "input-token-range", "minimum": 1},),
                    },
                    workload=FixedConcurrencyConfig(concurrency=1),
                    warmup={"kind": "disabled"},
                    results=ResultsConfig(
                        database=tmp_path / "auto-results.db", reporters=()
                    ),
                )
            )

    message = str(captured.value)
    assert "dataset.tokenizer.kind='auto'" in message
    assert "explicit target model" in message
    assert "exact local tokenizer" in message
    assert state == {
        "requests": 0,
        "metric_reads": 0,
        "model_reads": 0,
        "request_models": [],
    }


@pytest.mark.asyncio
async def test_auto_tokenizer_on_non_token_adapter_reports_capability_error_before_target_io(
    tmp_path, write_jsonl
) -> None:
    source = write_jsonl(
        "invalid-auto-tokenizer.jsonl",
        [{"id": "one", "messages": [{"role": "user", "content": "hello"}]}],
    )
    async with _benchmark_service() as (base_url, state):
        with pytest.raises(ValueError, match="does not accept dataset.tokenizer"):
            await run_benchmark(
                EffectiveConfig(
                    target=TargetConfig(base_url=base_url, model=""),
                    dataset=DatasetConfig(
                        path=source,
                        adapter={"kind": "openai-messages"},
                        tokenizer={"kind": "auto", "on_unmatched": "error"},
                        work_dir=tmp_path / "invalid-auto-work",
                    ),
                    workload=FixedConcurrencyConfig(concurrency=1),
                    warmup={"kind": "disabled"},
                    results=ResultsConfig(
                        database=tmp_path / "invalid-auto-results.db", reporters=()
                    ),
                )
            )

    assert state == {
        "requests": 0,
        "metric_reads": 0,
        "model_reads": 0,
        "request_models": [],
    }


@pytest.mark.asyncio
async def test_auto_tokenizer_without_token_eligibility_resolves_after_model_discovery(
    tmp_path, write_jsonl, monkeypatch
) -> None:
    source = write_jsonl(
        "deferred-auto-tokenizer.jsonl",
        [
            {
                "id": "one",
                "prompt": "already tokenized",
                "input_len": 2,
                "output_len": 1,
            }
        ],
    )
    resolved_models: list[str] = []

    def resolve(dataset, model):
        resolved_models.append(model)
        return dataset.model_copy(
            update={
                "tokenizer": LocalTokenizerConfig(
                    path=tmp_path / "resolved-tokenizer",
                    fingerprint="sha256:test",
                    source_model=model,
                )
            }
        )

    monkeypatch.setattr(
        "perf_benchmark.application.resolve_dataset_tokenizer", resolve
    )
    async with _benchmark_service() as (base_url, state):
        result = await run_benchmark(
            EffectiveConfig(
                target=TargetConfig(
                    base_url=base_url,
                    model="",
                    protocol={"kind": "openai-chat", "stream": False},
                ),
                dataset=DatasetConfig(
                    path=source,
                    adapter={"kind": "gsm8k"},
                    tokenizer={"kind": "auto", "on_unmatched": "error"},
                    work_dir=tmp_path / "deferred-auto-work",
                ),
                selection={
                    "measured_count": 1,
                    "selectors": (
                        {"kind": "input-token-range", "minimum": 2, "maximum": 2},
                    ),
                },
                workload=FixedConcurrencyConfig(concurrency=1),
                warmup={"kind": "disabled"},
                results=ResultsConfig(
                    database=tmp_path / "deferred-auto-results.db", reporters=()
                ),
            )
        )

    with sqlite3.connect(tmp_path / "deferred-auto-results.db") as connection:
        manifest = json.loads(
            connection.execute("SELECT manifest_json FROM runs").fetchone()[0]
        )
    adapter_binding = next(
        binding
        for binding in manifest["component_graph"]
        if binding["slot"] == "record-adapter"
    )
    assert result.summary.succeeded == 1
    assert resolved_models == ["model"]
    assert manifest["effective_config"]["dataset"]["tokenizer"]["source_model"] == "model"
    assert adapter_binding["config"]["tokenizer"] is None
    assert state == {
        "requests": 1,
        "metric_reads": 0,
        "model_reads": 1,
        "request_models": ["model"],
    }


@pytest.mark.asyncio
async def test_empty_model_is_discovered_after_allocation_and_frozen_in_manifest(
    tmp_path, write_jsonl
) -> None:
    source = write_jsonl(
        "discover-model.jsonl",
        [{"id": "one", "messages": [{"role": "user", "content": "hello"}]}],
    )
    result_db = tmp_path / "discovered.db"
    async with _benchmark_service() as (base_url, state):
        result = await run_benchmark(
            EffectiveConfig(
                target=TargetConfig(
                    base_url=base_url,
                    model="",
                    protocol={"kind": "openai-chat", "stream": False},
                ),
                dataset=DatasetConfig(
                    path=source,
                    adapter={"kind": "openai-messages"},
                    work_dir=tmp_path / "discover-work",
                ),
                selection={"measured_count": 1},
                workload=FixedConcurrencyConfig(concurrency=1),
                warmup={"kind": "disabled"},
                results=ResultsConfig(database=result_db, reporters=()),
            )
        )

    with sqlite3.connect(result_db) as connection:
        manifest = json.loads(
            connection.execute("SELECT manifest_json FROM runs").fetchone()[0]
        )
    preparation = manifest["trial_preparation"]
    allocation = preparation["trials"][0]
    assert result.summary.succeeded == 1
    assert manifest["target_model"] == "model"
    assert manifest["effective_config"]["target"]["model"] == "model"
    assert manifest["snapshot_id"] == preparation["prepared_snapshot_id"]
    assert allocation["selection_id"] in manifest["selection"]
    assert allocation["configured_target"] == 1
    assert allocation["measured"]["count"] == 1
    assert allocation["measured"]["ids_hash"]
    assert allocation["allocation_hash"]
    assert state == {
        "requests": 1,
        "metric_reads": 0,
        "model_reads": 1,
        "request_models": ["model"],
    }


@pytest.mark.asyncio
async def test_run_benchmark_freezes_warmup_and_disjoint_repetition_ranges(
    tmp_path, write_jsonl
) -> None:
    source = write_jsonl(
        "repetitions.jsonl",
        [
            {"id": str(index), "messages": [{"role": "user", "content": str(index)}]}
            for index in range(10)
        ],
    )
    result_db = tmp_path / "repetitions.db"
    async with _benchmark_service() as (base_url, state):
        result = await run_benchmark(
            EffectiveConfig(
                target=TargetConfig(
                    base_url=base_url,
                    model="model",
                    protocol={"kind": "openai-chat", "stream": False},
                ),
                dataset=DatasetConfig(
                    path=source,
                    adapter={"kind": "openai-messages"},
                    work_dir=tmp_path / "repetitions-work",
                ),
                selection={"measured_count": 2, "measured_allocation": "reuse"},
                workload=FixedConcurrencyConfig(concurrency=1),
                trials={
                    "kind": "sweep",
                    "concurrencies": (1, 3),
                    "repetitions": 2,
                    "repetition_allocation": "disjoint_selection",
                },
                warmup={"kind": "request-count", "count": 1, "concurrency": 1},
                results=ResultsConfig(database=result_db, reporters=()),
            )
        )

    with sqlite3.connect(result_db) as connection:
        manifest = json.loads(
            connection.execute("SELECT manifest_json FROM runs").fetchone()[0]
        )
    trials = manifest["trial_preparation"]["trials"]
    assert len(result.trials) == 4
    assert [trial["repetition_index"] for trial in trials] == [1, 2, 1, 2]
    assert trials[0]["point_id"] == trials[1]["point_id"]
    assert trials[2]["point_id"] == trials[3]["point_id"]
    assert trials[0]["point_id"] != trials[2]["point_id"]
    assert [trial["warmup"]["start"] for trial in trials] == [0, 1, 2, 3]
    assert [
        (trial["measured"]["start"], trial["measured"]["count"])
        for trial in trials
    ] == [(4, 2), (6, 2), (4, 3), (7, 3)]
    assert all(trial["warmup"]["ids_hash"] for trial in trials)
    assert all(trial["measured"]["ids_hash"] for trial in trials)
    assert state == {
        "requests": 14,
        "metric_reads": 0,
        "model_reads": 1,
        "request_models": ["model"] * 14,
    }


@pytest.mark.asyncio
async def test_remote_dataset_prepare_may_download_before_local_supply_failure(
    tmp_path, monkeypatch
) -> None:
    hub_calls: list[str] = []
    mysql_checks: list[str] = []

    def resolve(_repository: str, requested: str) -> ResolvedHubRevision:
        hub_calls.append(f"resolve:{requested}")
        return ResolvedHubRevision(requested, "resolved-commit", "apache-2.0")

    def download(source, destination):
        hub_calls.append(f"download:{source['resolved_revision']}")
        (destination / "data.jsonl").write_text(
            '{"id":"one","messages":[{"role":"user","content":"hello"}]}\n',
            encoding="utf-8",
        )
        return "resolved-commit"

    monkeypatch.setitem(hub_cache._REVISION_RESOLVERS, "modelscope", resolve)
    monkeypatch.setitem(hub_cache._DOWNLOADERS, "modelscope", download)
    monkeypatch.setattr(
        "perf_benchmark.application._check_mysql_connection",
        lambda config, _plugin=None: mysql_checks.append(config.host),
    )
    result_db = tmp_path / "remote-results.db"
    async with _benchmark_service() as (base_url, state):
        with pytest.raises(ValueError, match="configured_target=2"):
            await run_benchmark(
                EffectiveConfig(
                    target=_target(base_url),
                    dataset=DatasetConfig(
                        reader={"kind": "huggingface"},
                        adapter={"kind": "openai-messages"},
                        huggingface=HuggingFaceSourceConfig(
                            dataset="owner/name",
                            split="train",
                            revision="requested-revision",
                            hub_priority=("modelscope",),
                            cache_dir=tmp_path / "runtime-datasets",
                        ),
                        work_dir=tmp_path / "remote-work",
                    ),
                    selection={"measured_count": 1},
                    workload=FixedConcurrencyConfig(concurrency=2),
                    warmup={"kind": "disabled"},
                    results=ResultsConfig(
                        database=result_db,
                        reporters=(),
                        sinks=({"kind": "mysql", "host": "mysql.invalid"},),
                    ),
                )
            )

    assert hub_calls == ["resolve:requested-revision", "download:resolved-commit"]
    assert state == {
        "requests": 0,
        "metric_reads": 0,
        "model_reads": 0,
        "request_models": [],
    }
    assert mysql_checks == []
    assert not result_db.exists()
    assert tuple((tmp_path / "remote-work").glob("prepared-*.db"))
