"""Mock vLLM: warmup moves prefix-cache counters, official results stay on the measured window."""

import json
import sqlite3
from time import perf_counter_ns

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from perf_benchmark.app.main import execute_config
from perf_benchmark.app.results import create_app
from perf_benchmark.corpus.prefix_cache import (
    prefix_cache_counter_delta,
    prefix_cache_counter_window,
)
from perf_benchmark.plugins.metrics.standard.distribution_calculations import FORMULA_VERSION
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, archive
from perf_benchmark.plugins.saver.sqlite.parquet_reader import SummaryReader

PROMPT_TOKENS = 5
HIT_TOKENS = 2
FORMAL_TURNS = 2


def _exposition(queries, hits):
    return (
        "# TYPE vllm:prefix_cache_hits_total counter\n"
        f'vllm:prefix_cache_hits_total{{engine="0",model_name="mock"}} {hits}\n'
        "# TYPE vllm:prefix_cache_queries_total counter\n"
        f'vllm:prefix_cache_queries_total{{engine="0",model_name="mock"}} {queries}\n'
    )


def _record(samples, queries, hits):
    samples.append((perf_counter_ns(), _exposition(queries, hits)))


def _legacy(queries, hits):
    return (
        "# TYPE vllm:gpu_prefix_cache_hits_total counter\n"
        f'vllm:gpu_prefix_cache_hits_total{{engine="0"}} {hits}\n'
        "# TYPE vllm:gpu_prefix_cache_queries_total counter\n"
        f'vllm:gpu_prefix_cache_queries_total{{engine="0"}} {queries}\n'
    )


async def _mock_vllm(samples, *, metrics_status=200, legacy=False, advance_counters=True):
    counters = {"queries": 0, "hits": 0, "scrapes": 0}
    seen = []

    async def metrics(_request):
        counters["scrapes"] += 1
        if metrics_status != 200:
            return web.Response(status=metrics_status, text="unavailable")
        text = _legacy(counters["queries"], counters["hits"]) if legacy else _exposition(
            counters["queries"], counters["hits"],
        )
        return web.Response(text=text)

    async def models(_request):
        return web.json_response({"data": [{"id": "mock"}]})

    async def complete(request):
        seen.append(await request.json())
        if advance_counters:
            counters["queries"] += PROMPT_TOKENS
            counters["hits"] += HIT_TOKENS
        _record(samples, counters["queries"], counters["hits"])
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n')
        await response.write(
            b'data: {"choices":[{"delta":{},"finish_reason":"stop"}],'
            b'"usage":{"prompt_tokens":5,"completion_tokens":2,"total_tokens":7}}\n\n'
        )
        await response.write(b"data: [DONE]\n\n")
        return response

    app = web.Application()
    app.router.add_get("/metrics", metrics)
    app.router.add_get("/v1/models", models)
    app.router.add_post("/v1/chat/completions", complete)
    server = TestServer(app)
    await server.start_server()
    return server, seen, counters


def _dataset(path):
    rows = [
        {
            "id": f"request-{index}",
            "token_name": "session",
            "created": "2026-09-04T00:00:00Z",
            "messages": [{"role": "user", "content": f"prompt {index}"}],
            "usage": {"prompt_tokens": PROMPT_TOKENS, "completion_tokens": 2},
        }
        for index in range(FORMAL_TURNS)
    ]
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def _config(source, base_url, database, warmup_requests, adapter="vllm"):
    config = {
        "name": "prefix-cache-window",
        "logging": {"level": "WARNING", "stream": "stderr"},
        "pipeline": {
            "loader": {
                "plugin": "hf-datasets",
                "settings": {
                    "dataset": "json",
                    "data_files": [str(source)],
                    "split": "train",
                    "batch_rows": 8,
                },
            },
            "normalization": {"plugin": "openai-messages", "settings": {}},
            "selector": {
                "plugin": "token-length",
                "settings": {"input_tokens_gt": 0, "output_tokens_lt": 1000, "limit": FORMAL_TURNS},
            },
            "executor": {
                "plugin": "openai-chat",
                "settings": {
                    "base_url": base_url,
                    "model": "mock",
                    "max_tokens": 3,
                    "extra_body": {},
                },
            },
            "scheduler": {
                "plugin": "turn-closed-loop",
                "settings": {
                    "max_concurrency": 1,
                    "stop": {"session_count": FORMAL_TURNS},
                    "on_exhausted": "error",
                },
            },
            "metrics": {"plugin": "standard", "settings": {"memory_limit": "64MB"}},
            "saver": {"plugin": "sqlite", "settings": {"path": str(database)}},
            "exporter": {},
        },
    }
    if warmup_requests is not None:
        config["pipeline"]["executor"]["settings"]["cache_isolation"] = "salt"
        config["application"] = {
            "preparation": {
                "adapter": adapter,
                "exclusive": True,
                "warmup_requests": warmup_requests,
            },
        }
    return config


def _measured_start(database):
    with sqlite3.connect(database) as connection:
        value = connection.execute("SELECT MIN(start_ns) FROM turns").fetchone()[0]
    assert value is not None
    return value


async def _runs_view(root, run_id):
    async with TestClient(TestServer(create_app(root))) as client:
        listed = await (await client.get("/api/runs")).json()
        detail = await (await client.get(f"/api/runs/{run_id}")).json()
        requests = await (await client.get(f"/api/runs/{run_id}/requests")).json()
        metrics = await (await client.get(f"/api/runs/{run_id}/metrics")).json()
    return listed, detail, requests, metrics


async def test_explicit_zero_warmup_requests_matches_tip(tmp_path):
    """warmup_requests: 0 matches tip 41bdf865: reject it, send no traffic, leave counters at 0."""
    root = tmp_path / "zero"
    root.mkdir()
    source, database = root / "prompts.jsonl", root / "run.sqlite"
    _dataset(source)
    samples = []
    server, seen, counters = await _mock_vllm(samples)
    _record(samples, 0, 0)
    try:
        config = _config(source, str(server.make_url("")).rstrip("/"), database, 0)
        with pytest.raises(ValueError, match="warmup_requests must be a positive integer"):
            await execute_config(config, root)
    finally:
        await server.close()
    assert seen == []
    assert counters["scrapes"] == 0
    assert samples == [(samples[0][0], _exposition(0, 0))]
    assert not database.exists()


@pytest.mark.parametrize("warmup_requests", [2, None])
async def test_mock_vllm_query_tokens_follow_measured_requests(tmp_path, warmup_requests):
    label = "warmup" if warmup_requests else "plain"
    await _assert_measured_window(tmp_path / label, warmup_requests)


@pytest.mark.parametrize(("warmup_requests", "second_target_available"), [(2, True), (None, False)])
async def test_explicit_prefix_cache_targets_publish_trial_evidence(
    tmp_path, monkeypatch, warmup_requests, second_target_available,
):
    sealing_root = tmp_path / "sealing-coordination"
    sealing_root.mkdir()
    monkeypatch.setattr(archive, "_sealing_root", lambda: sealing_root)
    source, database = tmp_path / "prompts.jsonl", tmp_path / "run.sqlite"
    _dataset(source)
    executor, seen, implicit = await _mock_vllm([])
    scrapes = {"prefill-a": [], "prefill-b": []}

    async def metrics(request):
        target = request.match_info["target"]
        requests = len(seen)
        scrapes[target].append((requests, request.headers.get("Authorization")))
        if target == "prefill-b":
            if not second_target_available:
                return web.Response(status=503)
            return web.Response(text=_exposition(1 + 9 * requests, 1 + 3 * requests))

        return web.Response(text=(
            '# TYPE vllm:prefix_cache_queries_total counter\n'
            f'vllm:prefix_cache_queries_total{{model_name="mock",engine="0"}} {5 + 5 * requests}\n'
            f'vllm:prefix_cache_queries_total{{model_name="mock",engine="1"}} {8 + requests}\n'
            '# TYPE vllm:prefix_cache_hits_total counter\n'
            f'vllm:prefix_cache_hits_total{{model_name="mock",engine="0"}} {2 + 2 * requests}\n'
            f'vllm:prefix_cache_hits_total{{model_name="mock",engine="1"}} {4 + requests}\n'
            '# TYPE vllm:external_prefix_cache_queries_total counter\n'
            f'vllm:external_prefix_cache_queries_total{{model_name="mock",engine="0"}} {2 + 2 * requests}\n'
            '# TYPE vllm:external_prefix_cache_hits_total counter\n'
            f'vllm:external_prefix_cache_hits_total{{model_name="mock",engine="0"}} {1 + requests}\n'
        ))

    app = web.Application()
    app.router.add_get("/{target}/metrics", metrics)
    try:
        async with TestServer(app) as endpoints:
            config = _config(source, str(executor.make_url("")).rstrip("/"), database, warmup_requests)
            config.setdefault("application", {})["prefix_cache"] = {
                "targets": [{"name": name, "url": str(endpoints.make_url(f"/{name}/metrics"))} for name in scrapes],
                "timeout_seconds": 5,
            }
            monkeypatch.setenv("TEST_PREFIX_CACHE_EXECUTOR_KEY", "fixture-only-key")
            config["pipeline"]["executor"]["settings"]["api_keys"] = [{"env": "TEST_PREFIX_CACHE_EXECUTOR_KEY"}]
            run = await execute_config(config, tmp_path)
    finally:
        await executor.close()

    assert run.status == "succeeded"
    assert implicit["scrapes"] == 0
    first_scrape = warmup_requests or 0
    assert scrapes["prefill-a"] == scrapes["prefill-b"] == [(first_scrape, None), (first_scrape + 2, None)]

    reader = SQLiteResultReader(database)
    trial = reader.trials(run.id)[0]
    assert trial["status"] == "succeeded"
    trial_id = trial["trial_id"]
    async with TestClient(TestServer(create_app(tmp_path))) as client:
        response = await client.get(f"/api/runs/{run.id}/evidence")
        assert response.status == 200
        evidence = (await response.json())["trials"][0]["prefix_cache"]
    assert evidence["source"] == "vllm_prometheus"
    assert evidence["coverage"] == {
        "local": {"observed": 2 if second_target_available else 1, "expected": 2},
        "external": {"observed": 1, "expected": 2},
    }
    targets = {target["name"]: target for target in evidence["targets"]}
    assert set(targets) == {"prefill-a", "prefill-b"}
    assert targets["prefill-a"]["local"] == {"reason": None, "series": [
        {"model_name": "mock", "engine": "0", "query_tokens": 10, "hit_tokens": 4, "hit_rate": 0.4},
        {"model_name": "mock", "engine": "1", "query_tokens": 2, "hit_tokens": 2, "hit_rate": 1.0},
    ]}
    assert targets["prefill-a"]["external"] == {"reason": None, "series": [
        {"model_name": "mock", "engine": "0", "query_tokens": 4, "hit_tokens": 2, "hit_rate": 0.5},
    ]}
    assert targets["prefill-b"]["external"]["reason"]
    assert targets["prefill-b"]["external"]["series"] == []

    permanent = SummaryReader(archive.archive_path(database))
    for result in (reader, permanent):
        assert "diagnostics" not in result.trials(run.id)[0]
        with_diagnostics = result.trials(run.id, include_diagnostics=True)[0]
        measurements = result.measurements(run.id, scope="trial", scope_id=trial_id)
        assert with_diagnostics["diagnostics"] == measurements["diagnostics"]
        assert with_diagnostics["diagnostics"]["prefix_cache"] == evidence
        stored = result.metric_points(run.id, scope="trial", scope_id=trial_id, window="overall")
        for name, value in (("query_tokens", 30), ("hit_tokens", 12), ("hit_rate", 0.4)):
            point = stored[f"prefix_cache_{name}"]
            if second_target_available:
                assert point["availability"] == "available"
                assert point["statistics"]["value"] == value
            else:
                assert point["availability"] == "unavailable"
                assert point["unavailable_reason"] == "prefix_cache_partial_target_coverage"
                assert point["statistics"]["value"] is None
    if second_target_available:
        assert targets["prefill-b"]["local"] == {"reason": None, "series": [
            {"model_name": "mock", "engine": "0", "query_tokens": 18, "hit_tokens": 6, "hit_rate": 1 / 3},
        ]}
    else:
        assert targets["prefill-b"]["local"] == {"reason": "prefix_cache_metrics_http_failed", "series": []}


async def _assert_measured_window(root, warmup_requests):
    root.mkdir()
    source, database = root / "prompts.jsonl", root / "run.sqlite"
    _dataset(source)
    samples = []
    server, seen, counters = await _mock_vllm(samples)
    _record(samples, 0, 0)
    try:
        config = _config(source, str(server.make_url("")).rstrip("/"), database, warmup_requests)
        run = await execute_config(config, root)
    finally:
        await server.close()

    measured_queries = PROMPT_TOKENS * FORMAL_TURNS
    measured_hits = HIT_TOKENS * FORMAL_TURNS
    assert run.status == "succeeded"
    assert len(seen) == FORMAL_TURNS + (warmup_requests or 0)
    reader = SQLiteResultReader(database)
    turns = tuple(reader.iter_turn_records(run.id))
    assert len(turns) == FORMAL_TURNS
    assert sum(turn["usage"]["prompt_tokens"] for turn in turns) == measured_queries
    assert all("warmup" not in turn["turn_id"] for turn in turns)
    if warmup_requests:
        preparation = reader.trials(run.id)[0]["metadata"]["preparation"]
        assert (preparation["planned_requests"], preparation["succeeded_requests"]) == (2, 2)

    listed, detail, requests, metrics = await _runs_view(root, run.id)
    assert [item["id"] for item in listed["items"]] == [run.id]
    assert detail["items"][0]["succeeded_turns"] == FORMAL_TURNS
    assert requests["total"] == FORMAL_TURNS
    assert sum(item["input_tokens"] for item in requests["items"]) == measured_queries
    prompt_totals = [
        item["value"]
        for item in metrics["items"]
        if item["metric"] == "total_prompt_tokens" and item["statistic"] == "value"
    ]
    assert prompt_totals and set(prompt_totals) == {measured_queries}

    measured_start = _measured_start(database)
    window = prefix_cache_counter_window(samples, measured_start)
    whole_run = prefix_cache_counter_delta(samples[0][1], samples[-1][1])
    assert window["query_tokens"] == measured_queries
    assert window["hit_tokens"] == measured_hits
    assert window["hit_rate"] == measured_hits / measured_queries
    if warmup_requests:
        assert whole_run["query_tokens"] == measured_queries + PROMPT_TOKENS * warmup_requests
        assert window["query_tokens"] != whole_run["query_tokens"]
        assert counters["scrapes"] >= 2
    else:
        assert window == whole_run
        assert counters["scrapes"] == 0
    _assert_published_prefix(
        run, database, metrics,
        available=bool(warmup_requests),
        queries=measured_queries,
        hits=measured_hits,
    )
    await _assert_overall_window_only(root, run, database)


def _assert_published_prefix(run, database, metrics, *, available, queries, hits):
    reader = SQLiteResultReader(database)
    trial_id = reader.trials(run.id)[0]["trial_id"]
    stored = reader.metric_points(run.id, scope="trial", scope_id=trial_id, window="overall")
    api = {
        item["metric"]: item for item in metrics["items"]
        if item["scope"] == "trial" and item["statistic"] == "value"
        and item["metric"].startswith("prefix_cache_")
    }
    names = ("prefix_cache_query_tokens", "prefix_cache_hit_tokens", "prefix_cache_hit_rate")
    assert set(api) == set(names)
    usage = stored["total_cached_tokens"]
    assert usage["availability"] == "unavailable"
    assert stored["token_cache_token_hit_rate"]["source"] != "vllm_prometheus"
    for name in names:
        point, row = stored[name], api[name]
        assert point["formula_version"] == row["formula_version"] == FORMULA_VERSION
        if not available:
            assert point["availability"] == row["availability"] == "unavailable"
            assert point["unavailable_reason"] == row["reason"] == "prefix_cache_not_configured"
            assert point["statistics"]["value"] is None and row["value"] is None
            continue
        if name == "prefix_cache_hit_rate":
            assert point["statistics"]["value"] == row["value"] == hits / queries
        else:
            expected = queries if name.endswith("query_tokens") else hits
            assert point["statistics"]["value"] == row["value"] == expected
        assert point["availability"] == row["availability"] == "available"
        assert point["source"] == row["source"] == "vllm_prometheus"
        assert point["unavailable_reason"] is None and row["reason"] is None


async def _run_unavailable(tmp_path, *, metrics_status=200, legacy=False, skip_baseline=False, adapter="vllm"):
    root = tmp_path / "unavailable"
    root.mkdir()
    source, database = root / "prompts.jsonl", root / "run.sqlite"
    _dataset(source)
    samples = []
    server, _seen, counters = await _mock_vllm(samples, metrics_status=metrics_status, legacy=legacy)
    if skip_baseline:
        from perf_benchmark.integrations.prefix_cache_observation import PrefixCacheWatch
        original = PrefixCacheWatch.scrape
        calls = {"n": 0}

        def scrape(self):
            calls["n"] += 1
            if calls["n"] == 1:
                return
            original(self)

        PrefixCacheWatch.scrape = scrape
    try:
        config = _config(source, str(server.make_url("")).rstrip("/"), database, 2, adapter=adapter)
        run = await execute_config(config, root)
    finally:
        if skip_baseline:
            PrefixCacheWatch.scrape = original
        await server.close()
    assert run.status == "succeeded"
    _listed, _detail, _requests, metrics = await _runs_view(root, run.id)
    reader = SQLiteResultReader(database)
    trial_id = reader.trials(run.id)[0]["trial_id"]
    stored = reader.metric_points(run.id, scope="trial", scope_id=trial_id, window="overall")
    return run, stored, metrics, counters


def _prefix_rows(metrics):
    return {
        item["metric"]: item for item in metrics["items"]
        if item["scope"] == "trial" and item["statistic"] == "value"
        and item["metric"].startswith("prefix_cache_")
    }


def _assert_unavailable(stored, metrics, reason):
    api = _prefix_rows(metrics)
    assert metrics["summary"][0]["run_status"] == "succeeded"
    for name in ("prefix_cache_query_tokens", "prefix_cache_hit_tokens", "prefix_cache_hit_rate"):
        point, row = stored[name], api[name]
        assert point["formula_version"] == row["formula_version"] == FORMULA_VERSION
        assert point["availability"] == row["availability"] == "unavailable"
        assert point["unavailable_reason"] == row["reason"] == reason
        assert point["statistics"]["value"] is None and row["value"] is None


def _assert_zero_queries(stored, metrics):
    api = _prefix_rows(metrics)
    assert set(api) == {
        "prefix_cache_query_tokens", "prefix_cache_hit_tokens", "prefix_cache_hit_rate",
    }
    assert stored["token_cache_token_hit_rate"]["source"] != "vllm_prometheus"
    for name in ("prefix_cache_query_tokens", "prefix_cache_hit_tokens"):
        point, row = stored[name], api[name]
        assert point["formula_version"] == row["formula_version"] == FORMULA_VERSION
        assert point["availability"] == row["availability"] == "available"
        assert point["statistics"]["value"] == row["value"] == 0
        assert point["source"] == row["source"] == "vllm_prometheus"
        assert point["unavailable_reason"] is None and row["reason"] is None
    point, row = stored["prefix_cache_hit_rate"], api["prefix_cache_hit_rate"]
    assert point["formula_version"] == row["formula_version"] == FORMULA_VERSION
    assert point["availability"] == row["availability"] == "unavailable"
    assert point["unavailable_reason"] == row["reason"] == "prefix_cache_zero_queries"
    assert point["statistics"]["value"] is None and row["value"] is None


async def _metrics_for_window(root, run_id, window):
    async with TestClient(TestServer(create_app(root))) as client:
        payload = await (await client.get(
            f"/api/runs/{run_id}/metrics", params={"window": window},
        )).json()
    return payload


async def _assert_overall_window_only(root, run, database):
    reader = SQLiteResultReader(database)
    trial_id = reader.trials(run.id)[0]["trial_id"]
    windows = reader.metric_windows(run.id, scope="trial", scope_id=trial_id)
    assert any(row["window"] == "last30s" and row["availability"] == "available" for row in windows)
    stored = reader.metric_points(run.id, scope="trial", scope_id=trial_id, window="last30s")
    metrics = await _metrics_for_window(root, run.id, "last30s")
    _assert_unavailable(stored, metrics, "prefix_cache_overall_window_only")


async def test_missing_baseline_scrape_stays_unavailable(tmp_path):
    _run, stored, metrics, _counters = await _run_unavailable(tmp_path, skip_baseline=True)
    _assert_unavailable(stored, metrics, "prefix_cache_baseline_missing")


async def test_metrics_http_failure_stays_unavailable(tmp_path):
    _run, stored, metrics, counters = await _run_unavailable(tmp_path, metrics_status=500)
    assert counters["scrapes"] >= 1
    _assert_unavailable(stored, metrics, "prefix_cache_metrics_http_failed")


async def test_legacy_block_counters_stay_unavailable(tmp_path):
    _run, stored, metrics, counters = await _run_unavailable(tmp_path, legacy=True)
    assert counters["scrapes"] >= 2
    _assert_unavailable(stored, metrics, "prefix_cache_legacy_block_counters")


async def test_sglang_preparation_does_not_scrape_vllm_counters(tmp_path):
    _run, stored, metrics, counters = await _run_unavailable(tmp_path, adapter="sglang")
    assert counters["scrapes"] == 0
    _assert_unavailable(stored, metrics, "prefix_cache_not_configured")


async def test_prefix_cache_endpoint_missing_on_metrics_404(tmp_path):
    run, stored, metrics, counters = await _run_unavailable(tmp_path, metrics_status=404)
    assert run.status == "succeeded"
    assert counters["scrapes"] >= 1
    _assert_unavailable(stored, metrics, "prefix_cache_endpoint_missing")


async def test_prefix_cache_zero_queries_keeps_token_counts(tmp_path):
    root = tmp_path / "zero-queries"
    root.mkdir()
    source, database = root / "prompts.jsonl", root / "run.sqlite"
    _dataset(source)
    samples = []
    server, _seen, counters = await _mock_vllm(samples, advance_counters=False)
    try:
        config = _config(source, str(server.make_url("")).rstrip("/"), database, 2)
        run = await execute_config(config, root)
    finally:
        await server.close()
    assert run.status == "succeeded"
    assert counters["scrapes"] >= 2
    _listed, _detail, _requests, metrics = await _runs_view(root, run.id)
    reader = SQLiteResultReader(database)
    trial_id = reader.trials(run.id)[0]["trial_id"]
    stored = reader.metric_points(run.id, scope="trial", scope_id=trial_id, window="overall")
    _assert_zero_queries(stored, metrics)
    await _assert_overall_window_only(root, run, database)
