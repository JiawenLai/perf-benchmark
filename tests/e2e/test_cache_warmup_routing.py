"""Independent rank/cache oracles for routed preparation over real HTTP."""

import asyncio
from collections import Counter
import json

import aiohttp
import pytest

from benchmarks.cache_warmup_mock import (
    FIRST_RANK, OTHER_NODE, RANKS, SECOND_RANK, StatefulCacheMock, config, token_rows, write_rows,
)
from perf_benchmark.app.main import execute_config
from perf_benchmark.app.preparation import PreparationFailed
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, archive
from perf_benchmark.plugins.saver.sqlite.parquet_reader import SummaryReader
from perf_benchmark.runtime.cancellation import CancellationToken


PROMPTS = [list(range(12)), list(range(100, 112))]
FORMAL_ROUTES = (FIRST_RANK, FIRST_RANK, SECOND_RANK, SECOND_RANK, OTHER_NODE, OTHER_NODE)


def _source(directory):
    source = directory / "inputs.jsonl"
    write_rows(source, token_rows(PROMPTS * 3))
    return source


def _policy(source="token_prefix", **settings):
    content = ({"source": "token_prefix", "tokens": 8, "max_requests": 2} if source == "token_prefix"
               else {"source": "first_turns", "sessions": 2})
    return {**content, **settings}


async def _execute(directory, mock, *, policy=None, explicit=True, cancellation=None):
    source, database = _source(directory), directory / "run.sqlite"
    async with mock.listen() as (base_url, targets):
        selected = policy or _policy()
        if explicit:
            selected = {**selected, "destinations": mock.destinations}
        settings = config(source, database, base_url, targets, cache_warmup=selected, sessions=6)
        run = await execute_config(settings, directory, cancellation=cancellation)
    reader = SQLiteResultReader(database)
    return run, reader, reader.trials(run.id, include_diagnostics=True)[0]


def _assert_unverified(fact):
    assert fact["actual_route_verification"] == fact["backend_verification"] == "unverified"
    assert fact["target_scope"] == "initial_cycle_0"


def _assert_formal_only(run, reader, trial, *, hit_tokens):
    assert len(tuple(reader.iter_turn_records(run.id))) == 6
    assert len(tuple(reader.iter_attempt_records(run.id))) == 6
    points = reader.metric_points(run.id, scope="trial", scope_id=trial["trial_id"], window="overall")
    assert points["total_prompt_tokens"]["statistics"]["value"] == 72
    assert points["total_completion_tokens"]["statistics"]["value"] == 18
    assert points["prefix_cache_query_tokens"]["statistics"]["value"] == 72
    assert points["prefix_cache_hit_tokens"]["statistics"]["value"] == hit_tokens


async def test_direct_mock_destinations_force_rank_and_share_gateway_cache():
    mock = StatefulCacheMock(routes=(FIRST_RANK,) * 4)
    async with mock.listen() as (base_url, _targets), aiohttp.ClientSession() as client:
        body = {"model": "mock", "cache_salt": "shared", "prompt": list(range(8))}
        for target in mock.destinations:
            async with client.post(target["base_url"] + "/v1/completions", json=body) as response:
                assert response.status == 200
        async with client.post(base_url + "/v1/completions", json=body) as response:
            assert response.status == 200
    expected = {(target, rank) for target, ranks in RANKS.items() for rank in ranks}
    assert {(row.target, row.rank) for row in mock.requests[:3]} == expected
    assert [row.local_hits for row in mock.requests] == [0, 0, 0, 8]
    assert Counter(row.destination for row in mock.requests)["shared_endpoint"] == 1


@pytest.mark.parametrize("source,fill_tokens,output_tokens", [("token_prefix", 8, 1), ("first_turns", 12, 3)])
async def test_all_destination_inputs_repeat_with_same_domain_and_bounded_concurrency(
    tmp_path, private_sealing_root, source, fill_tokens, output_tokens,
):
    prepare_count = 13  # service + 2 inputs x 3 direct destinations x 2 passes
    mock = StatefulCacheMock(routes=(FIRST_RANK,) * prepare_count + FORMAL_ROUTES, delay=0.02)
    run, reader, trial = await _execute(tmp_path, mock, policy=_policy(source, repeats=2, concurrency=2))
    assert run.status == "succeeded", run.error
    service, fills, formal = mock.requests[0], mock.requests[1:prepare_count], mock.requests[prepare_count:]
    expected = {(target, rank, tuple(prompt[:fill_tokens])): 2
                for target, ranks in RANKS.items() for rank in ranks for prompt in PROMPTS}
    assert Counter((row.target, row.rank, tuple(row.body["prompt"])) for row in fills) == expected
    assert [row.body["prompt"] for row in formal] == PROMPTS * 3
    assert {row.body["max_tokens"] for row in fills} == {output_tokens}
    assert {row.body["cache_salt"] for row in fills + formal} == {formal[0].body["cache_salt"]}
    assert service.body["cache_salt"] != formal[0].body["cache_salt"]
    assert mock.models_checks == 4
    assert mock.max_active_requests == 2
    assert mock.active_requests == 0
    assert mock.scrapes == {target: [prepare_count, prepare_count + 6] for target in RANKS}
    fact = trial["metadata"]["preparation"]["cache_warmup"]
    assert fact["status"] == "completed" and fact["input_count"] == 2
    assert fact["routing_mode"] == "explicit_destinations"
    assert fact["planned_requests"] == fact["attempted_requests"] == fact["succeeded_requests"] == 12
    assert fact["repeats"] == fact["concurrency"] == 2
    assert fact["output_policy"] == ("one_token" if source == "token_prefix" else "preserve")
    for destination in fact["destinations"]:
        assert destination["planned_requests"] == destination["attempted_requests"] == destination["succeeded_requests"] == 4
        assert destination["covered_inputs"] == 2
        assert destination["replica"] in {f"{target}-rank-{rank}" for target, rank in mock.caches}
        assert "base_url" not in destination
    assert fact["usage"] == {"input_tokens": 12 * fill_tokens, "output_tokens": 12 * output_tokens,
                             "input_observed_requests": 12, "output_observed_requests": 12}
    preparation = trial["metadata"]["preparation"]
    assert all(destination["base_url"] not in json.dumps(preparation) for destination in mock.destinations)
    assert preparation["service_usage"] == {"input_tokens": 12, "output_tokens": 3,
                                             "input_observed_requests": 1, "output_observed_requests": 1}
    assert preparation["duration_ms"] >= fact["duration_ms"] > 0
    assert fact["completed_ns"] < formal[0].received_ns
    assert fact["formal_start_delay_ms"] > 0
    assert fact["formal_start_delay_ms"] < (formal[0].received_ns - fact["completed_ns"]) / 1e6
    assert [row.local_hits for row in formal] == [fill_tokens] * 6
    _assert_unverified(fact)
    _assert_formal_only(run, reader, trial, hit_tokens=fill_tokens * 6)
    archived = SummaryReader(archive.archive_path(tmp_path / "run.sqlite"))
    assert archived.trials(run.id)[0]["metadata"]["preparation"] == preparation


async def test_shared_repetitions_do_not_establish_rank_coverage(tmp_path, private_sealing_root):
    prepare_count = 7  # service + 2 inputs x 3 repetitions through a sticky gateway
    mock = StatefulCacheMock(routes=(FIRST_RANK,) * prepare_count + FORMAL_ROUTES)
    run, reader, trial = await _execute(tmp_path, mock, policy=_policy(repeats=3), explicit=False)
    assert run.status == "succeeded", run.error
    fills, formal = mock.requests[1:prepare_count], mock.requests[prepare_count:]
    assert {(row.target, row.rank) for row in fills} == {FIRST_RANK}
    assert [row.local_hits for row in formal] == [8, 8, 0, 0, 0, 0]
    fact = trial["metadata"]["preparation"]["cache_warmup"]
    assert fact["routing_mode"] == "shared_endpoint" and fact["succeeded_requests"] == 6
    assert len(fact["destinations"]) == 1
    assert fact["destinations"][0]["covered_inputs"] == 2
    assert fact["destinations"][0]["replica"] is None
    _assert_unverified(fact)
    _assert_formal_only(run, reader, trial, hit_tokens=16)


async def test_direct_destinations_forwarding_to_one_rank_remain_unverified(tmp_path, private_sealing_root):
    prepare_count = 7
    overrides = {(target, rank): FIRST_RANK for target, ranks in RANKS.items() for rank in ranks}
    mock = StatefulCacheMock(routes=(FIRST_RANK,) * prepare_count + FORMAL_ROUTES, direct_routes=overrides)
    run, reader, trial = await _execute(tmp_path, mock)
    assert run.status == "succeeded", run.error
    fills, formal = mock.requests[1:prepare_count], mock.requests[prepare_count:]
    assert len({row.destination for row in fills}) == 3
    assert {(row.target, row.rank) for row in fills} == {FIRST_RANK}
    assert [row.local_hits for row in formal] == [8, 8, 0, 0, 0, 0]
    fact = trial["metadata"]["preparation"]["cache_warmup"]
    assert fact["succeeded_requests"] == 6
    assert [target["covered_inputs"] for target in fact["destinations"]] == [2, 2, 2]
    _assert_unverified(fact)
    _assert_formal_only(run, reader, trial, hit_tokens=16)


async def test_destination_failure_preserves_partial_coverage_and_prevents_formal_traffic(
    tmp_path, private_sealing_root,
):
    mock = StatefulCacheMock(fail_requests=(2,))
    with pytest.raises(PreparationFailed):
        await _execute(tmp_path, mock)
    assert len(mock.requests) == 3
    assert mock.scrapes == {target: [] for target in RANKS}
    reader = SQLiteResultReader(tmp_path / "run.sqlite")
    run_id, = reader.run_ids()
    assert reader.summary(run_id)["status"] == "failed"
    trial = reader.trials(run_id)[0]
    assert trial["turn_count"] == 0
    fact = trial["metadata"]["preparation"]["cache_warmup"]
    assert (fact["status"], fact["planned_requests"], fact["attempted_requests"], fact["succeeded_requests"]) == (
        "failed", 6, 2, 1,
    )
    assert [target["covered_inputs"] for target in fact["destinations"]] == [1, 0, 0]
    assert fact["usage"]["input_tokens"] == 8 and fact["usage"]["input_observed_requests"] == 1
    assert fact["formal_start_delay_ms"] is None
    _assert_unverified(fact)


async def test_parallel_destination_cancellation_keeps_partial_facts_and_stops_workers(
    tmp_path, private_sealing_root,
):
    token = CancellationToken()
    release = asyncio.Event()

    async def block_cache(number):
        if number in (1, 2):
            if number == 2:
                token.cancel("stop_parallel_preparation")
            await release.wait()

    mock = StatefulCacheMock(before_response=block_cache)
    database = tmp_path / "run.sqlite"
    async with mock.listen() as (base_url, targets):
        settings = config(_source(tmp_path), database, base_url, targets, sessions=6,
                          cache_warmup=_policy(concurrency=2, destinations=mock.destinations))
        try:
            async with asyncio.timeout(10):
                run = await execute_config(settings, tmp_path, cancellation=token)
        finally:
            release.set()
    reader = SQLiteResultReader(database)
    trial = reader.trials(run.id)[0]
    assert run.status == "cancelled"
    assert len(mock.requests) == 3 and mock.max_active_requests == 2
    assert mock.scrapes == {target: [] for target in RANKS}
    assert tuple(reader.iter_turn_records(run.id)) == tuple(reader.iter_attempt_records(run.id)) == ()
    fact = trial["metadata"]["preparation"]["cache_warmup"]
    assert (fact["status"], fact["attempted_requests"], fact["succeeded_requests"]) == ("cancelled", 2, 0)
    assert [target["covered_inputs"] for target in fact["destinations"]] == [0, 0, 0]
    assert fact["formal_start_delay_ms"] is None
    _assert_unverified(fact)


async def test_all_successful_deliveries_do_not_prove_residency_after_eviction(tmp_path, private_sealing_root):
    prepare_count = 7
    mock = StatefulCacheMock(routes=(FIRST_RANK,) * prepare_count + FORMAL_ROUTES, capacity=3)
    run, reader, trial = await _execute(tmp_path, mock, policy=_policy("first_turns"))
    assert run.status == "succeeded", run.error
    assert [row.local_hits for row in mock.requests[prepare_count:]] == [0] * 6
    fact = trial["metadata"]["preparation"]["cache_warmup"]
    assert fact["succeeded_requests"] == 6
    assert [target["covered_inputs"] for target in fact["destinations"]] == [2, 2, 2]
    _assert_unverified(fact)
    _assert_formal_only(run, reader, trial, hit_tokens=0)


async def test_all_metrics_targets_healthy_does_not_prove_all_ranks_observed(tmp_path, private_sealing_root):
    prepare_count = 7
    mock = StatefulCacheMock(routes=(FIRST_RANK,) * prepare_count + FORMAL_ROUTES, hidden_ranks=(SECOND_RANK,))
    run, reader, trial = await _execute(tmp_path, mock)
    assert run.status == "succeeded", run.error
    assert [row.local_hits for row in mock.requests[prepare_count:]] == [8] * 6
    diagnostics = trial["diagnostics"]["prefix_cache"]
    assert diagnostics["coverage"]["local"] == {"expected": 2, "observed": 2}
    worker_a = diagnostics["targets"][0]
    assert len(worker_a["local"]["series"]) == 1
    assert worker_a["local"]["series"][0]["engine"] == "0"
    fact = trial["metadata"]["preparation"]["cache_warmup"]
    _assert_unverified(fact)
    points = reader.metric_points(run.id, scope="trial", scope_id=trial["trial_id"], window="overall")
    assert points["total_prompt_tokens"]["statistics"]["value"] == 72
    assert points["prefix_cache_query_tokens"]["statistics"]["value"] == 48
