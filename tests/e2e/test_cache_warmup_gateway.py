"""A single ingress owns routing; request delivery cannot certify rank residency."""

import asyncio
from collections import Counter
import json

import pytest

from benchmarks.cache_warmup_mock import (
    FIRST_RANK, OTHER_NODE, RANKS, SECOND_RANK, StatefulCacheMock, config, token_rows, write_rows,
)
from perf_benchmark.app.main import execute_config
from perf_benchmark.app.preparation import PreparationFailed
from perf_benchmark.core.tokenization import ModelTokenizer
from perf_benchmark.corpus.synthetic import generate_synthetic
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


async def _execute(directory, mock, *, policy=None):
    database = directory / "run.sqlite"
    async with mock.listen() as (base_url, targets):
        settings = config(_source(directory), database, base_url, targets,
                          cache_warmup=policy or _policy(), sessions=6)
        run = await execute_config(settings, directory)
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


@pytest.mark.parametrize("concurrency", [1, 2, 4])
@pytest.mark.parametrize("source,fill_tokens,output_tokens", [("token_prefix", 8, 1), ("first_turns", 12, 3)])
async def test_single_ingress_repeats_preserve_inputs_salt_and_independent_concurrency(
    tmp_path, private_sealing_root, concurrency, source, fill_tokens, output_tokens,
):
    first_wave = asyncio.Event()
    async def overlap(number):
        if 1 <= number <= concurrency:
            if number == concurrency:
                first_wave.set()
            await asyncio.wait_for(first_wave.wait(), 2)

    prepare_count = 7  # service + two prefixes, each repeated three times
    mock = StatefulCacheMock(routes=(FIRST_RANK,) * prepare_count + FORMAL_ROUTES,
                             before_response=overlap, delay=0.005)
    run, reader, trial = await _execute(tmp_path, mock, policy=_policy(source, repeats=3, concurrency=concurrency))
    assert run.status == "succeeded", run.error
    service, fills, formal = mock.requests[0], mock.requests[1:prepare_count], mock.requests[prepare_count:]
    assert Counter(tuple(row.body["prompt"]) for row in fills) == {
        tuple(PROMPTS[0][:fill_tokens]): 3, tuple(PROMPTS[1][:fill_tokens]): 3,
    }
    if concurrency == 1:
        assert [row.body["prompt"] for row in fills] == [PROMPTS[0][:fill_tokens]] * 3 + [PROMPTS[1][:fill_tokens]] * 3
    assert {row.destination for row in mock.requests} == {"shared_endpoint"}
    assert [row.body["prompt"] for row in formal] == PROMPTS * 3
    assert {row.body["max_tokens"] for row in fills} == {output_tokens}
    assert {row.body["cache_salt"] for row in fills + formal} == {formal[0].body["cache_salt"]}
    assert service.body["cache_salt"] != formal[0].body["cache_salt"]
    assert mock.models_checks == 1
    assert mock.max_active_requests == concurrency and mock.active_requests == 0
    assert mock.scrapes == {target: [prepare_count, prepare_count + 6] for target in RANKS}
    preparation = trial["metadata"]["preparation"]
    fact = preparation["cache_warmup"]
    assert fact["status"] == "completed" and fact["input_count"] == fact["covered_inputs"] == 2
    assert fact["planned_requests"] == fact["attempted_requests"] == fact["succeeded_requests"] == 6
    assert fact["repeats"] == 3 and fact["concurrency"] == concurrency
    assert fact["dispatch_order"] == "input_repeat"
    assert fact["usage"] == {"input_tokens": 6 * fill_tokens, "output_tokens": 6 * output_tokens,
                             "input_observed_requests": 6, "output_observed_requests": 6}
    assert "http://" not in json.dumps(preparation)
    assert preparation["duration_ms"] >= fact["duration_ms"] > 0
    assert fact["completed_ns"] < formal[0].received_ns
    assert 0 < fact["formal_start_delay_ms"] < (formal[0].received_ns - fact["completed_ns"]) / 1e6
    _assert_unverified(fact)
    _assert_formal_only(run, reader, trial, hit_tokens=fill_tokens * 2)
    archived = SummaryReader(archive.archive_path(tmp_path / "run.sqlite"))
    assert archived.trials(run.id)[0]["metadata"]["preparation"] == preparation


@pytest.mark.parametrize("balanced", [False, True])
async def test_service_routing_decides_rank_coverage_with_identical_client_policy(
    tmp_path, private_sealing_root, balanced,
):
    fills = (FIRST_RANK, SECOND_RANK, OTHER_NODE) * 2 if balanced else (FIRST_RANK,) * 6
    mock = StatefulCacheMock(routes=(FIRST_RANK,) + fills + FORMAL_ROUTES)
    run, reader, trial = await _execute(tmp_path, mock, policy=_policy(repeats=3))
    assert run.status == "succeeded", run.error
    assert [row.local_hits for row in mock.requests[7:]] == ([8] * 6 if balanced else [8, 8, 0, 0, 0, 0])
    fact = trial["metadata"]["preparation"]["cache_warmup"]
    assert fact["covered_inputs"] == 2 and fact["succeeded_requests"] == 6
    _assert_unverified(fact)
    _assert_formal_only(run, reader, trial, hit_tokens=48 if balanced else 16)


@pytest.mark.parametrize("prefix_control", [{"shared_prefix_tokens": 8}, {"shared_prefix_ratio": "25%"}])
async def test_generated_pool_warms_exact_prefixes_of_the_formal_inputs(
    tmp_path, private_sealing_root, tokenizer_path, prefix_control,
):
    import pyarrow.parquet as pq
    from transformers import AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(tokenizer_path, local_files_only=True)
    tokenizer.add_tokens(["alpha", "beta", "gamma", "delta", "epsilon"])
    tokenizer.save_pretrained(tokenizer_path)
    directory = tmp_path / "generated"
    directory.mkdir()
    recipe = {"model": {"path": str(tokenizer_path), "context_tokens": 256},
              "mode": "tokenid", "tokenize_prompt": True, "sessions": 6, "seed": 42,
              "input": 32, "output_tokens": 3, "prefix_groups": 2, **prefix_control}
    manifest = await asyncio.to_thread(generate_synthetic, recipe, ModelTokenizer(str(tokenizer_path)), directory)
    prompts = [row["prompt"] for row in pq.read_table(directory / "data.parquet").to_pylist()]
    assert len({tuple(prompt[:8]) for prompt in prompts}) == 2
    mock = StatefulCacheMock()
    database = tmp_path / "generated.sqlite"
    async with mock.listen() as (base_url, targets):
        settings = config(directory / "data.parquet", database, base_url, targets, sessions=6,
                          service_requests=0, cache_warmup=_policy(repeats=2, tokens=manifest["shared_prefix_tokens"]))
        settings["pipeline"]["loader"]["settings"]["dataset"] = "parquet"
        run = await execute_config(settings, tmp_path)
    assert run.status == "succeeded", run.error
    assert [row.body["prompt"] for row in mock.requests[:4]] == [prompts[0][:8]] * 2 + [prompts[1][:8]] * 2
    assert [row.body["prompt"] for row in mock.requests[4:]] == prompts
    assert [row.body["max_tokens"] for row in mock.requests] == [1] * 4 + [3] * 6
    assert len({row.body["cache_salt"] for row in mock.requests}) == 1
    reader = SQLiteResultReader(database)
    assert len(tuple(reader.iter_turn_records(run.id))) == 6


async def test_ingress_failure_preserves_partial_coverage_and_prevents_formal_traffic(tmp_path, private_sealing_root):
    mock = StatefulCacheMock(fail_requests=(2,))
    with pytest.raises(PreparationFailed):
        await _execute(tmp_path, mock, policy=_policy(repeats=3))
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
    assert fact["covered_inputs"] == 1
    assert fact["usage"]["input_tokens"] == 8 and fact["usage"]["input_observed_requests"] == 1
    assert fact["formal_start_delay_ms"] is None
    _assert_unverified(fact)


async def test_parallel_ingress_cancellation_stops_workers_and_preserves_partial_facts(tmp_path, private_sealing_root):
    token, release = CancellationToken(), asyncio.Event()
    async def block_cache(number):
        if number in (1, 2):
            if number == 2:
                token.cancel("stop_parallel_preparation")
            await release.wait()

    mock = StatefulCacheMock(before_response=block_cache)
    database = tmp_path / "run.sqlite"
    async with mock.listen() as (base_url, targets):
        settings = config(_source(tmp_path), database, base_url, targets, sessions=6,
                          cache_warmup=_policy(repeats=3, concurrency=2))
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
    assert fact["covered_inputs"] == 0 and fact["formal_start_delay_ms"] is None
    _assert_unverified(fact)


async def test_successful_deliveries_do_not_prove_residency_after_eviction(tmp_path, private_sealing_root):
    fills = (FIRST_RANK, SECOND_RANK, OTHER_NODE) * 2
    mock = StatefulCacheMock(routes=(FIRST_RANK,) + fills + FORMAL_ROUTES, capacity=3)
    run, reader, trial = await _execute(tmp_path, mock, policy=_policy("first_turns", repeats=3))
    assert run.status == "succeeded", run.error
    assert [row.local_hits for row in mock.requests[7:]] == [0] * 6
    fact = trial["metadata"]["preparation"]["cache_warmup"]
    assert fact["succeeded_requests"] == 6 and fact["covered_inputs"] == 2
    _assert_unverified(fact)
    _assert_formal_only(run, reader, trial, hit_tokens=0)


async def test_healthy_metrics_targets_do_not_prove_all_ranks_observed(tmp_path, private_sealing_root):
    fills = (FIRST_RANK, SECOND_RANK, OTHER_NODE) * 2
    mock = StatefulCacheMock(routes=(FIRST_RANK,) + fills + FORMAL_ROUTES, hidden_ranks=(SECOND_RANK,))
    run, reader, trial = await _execute(tmp_path, mock, policy=_policy(repeats=3))
    assert run.status == "succeeded", run.error
    assert [row.local_hits for row in mock.requests[7:]] == [8] * 6
    diagnostics = trial["diagnostics"]["prefix_cache"]
    assert diagnostics["coverage"]["local"] == {"expected": 2, "observed": 2}
    assert [row["engine"] for row in diagnostics["targets"][0]["local"]["series"]] == ["0"]
    _assert_unverified(trial["metadata"]["preparation"]["cache_warmup"])
    points = reader.metric_points(run.id, scope="trial", scope_id=trial["trial_id"], window="overall")
    assert points["total_prompt_tokens"]["statistics"]["value"] == 72
    assert points["prefix_cache_query_tokens"]["statistics"]["value"] == 48
