"""One YAML owns dataset warmup and formal requests, without a render endpoint."""

import asyncio
import json
from pathlib import Path
import threading

import pytest
import yaml

from benchmarks.cache_warmup_mock import StatefulCacheMock, config, write_rows
from perf_benchmark.app.main import execute_config, run_config
from perf_benchmark.app.preparation import PreparationFailed
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, archive
from perf_benchmark.plugins.saver.sqlite.parquet_reader import SummaryReader
from perf_benchmark.runtime.cancellation import CancellationToken


@pytest.fixture(autouse=True)
def warmup_payloads_close_once(monkeypatch):
    from perf_benchmark.app import cache_warmup_dataset

    stores = []
    original = cache_warmup_dataset.BlobStore
    class TrackedStore(original):
        def __init__(self):
            super().__init__()
            self.close_count = 0
            stores.append(self)

        def close(self):
            self.close_count += 1
            super().close()

    monkeypatch.setattr(cache_warmup_dataset, "BlobStore", TrackedStore)
    yield
    assert all(store.close_count == 1 for store in stores)


def settings_for(tmp_path, tokenizer_path, base_url, targets, *, service_requests=0):
    def rows(prefix, count, budget=None):
        return [dict(id=f"{prefix}-{i}", token_name=f"{prefix}-{i}", created=0,
                     messages=[{"role": "user", "content": f"shared {prefix} {i}"}],
                     **({"requested_output_tokens": budget} if budget is not None else {}))
                for i in range(count)]

    write_rows(tmp_path / "prefix.jsonl", rows("warmup", 4, budget=9))
    write_rows(tmp_path / "formal.jsonl", rows("formal", 2))
    normalization = {"plugin": "openai-messages", "settings": {"tokenizer_path": str(tokenizer_path)}}
    policy = {
        "source": "dataset", "sessions": 4, "max_tokens": 1, "concurrency": 2,
        "dataset": {
            "loader": {"plugin": "hf-datasets", "settings": {
                "dataset": "json", "data_files": ["prefix.jsonl"], "split": "train", "batch_rows": 2,
            }},
            "normalization": normalization,
            "selector": {"plugin": "all"},
        },
    }
    settings = config("formal.jsonl", tmp_path / "run.sqlite", base_url, targets,
                      cache_warmup=policy, sessions=2, service_requests=service_requests)
    settings["seed"] = 2402
    pipeline = settings["pipeline"]
    pipeline["normalization"] = normalization
    pipeline["executor"]["plugin"] = "openai-chat"
    pipeline["executor"]["settings"]["max_tokens"] = 3
    return settings


@pytest.mark.parametrize("service_requests", [0, 1])
async def test_one_yaml_runs_dataset_warmup_before_formal_window(
    tmp_path, private_sealing_root, tokenizer_path, capsys, service_requests,
):
    active_at_formal = []
    paired_warmup = asyncio.Event()
    first_wave = 0
    async def observe(number):
        nonlocal first_wave
        if service_requests <= number < service_requests + 2:
            first_wave += 1
            if first_wave == 2:
                paired_warmup.set()
            await asyncio.wait_for(paired_warmup.wait(), timeout=2)
        if number >= 4 + service_requests:
            active_at_formal.append(mock.active_requests)

    mock = StatefulCacheMock(delay=0.01, before_response=observe)
    async with mock.listen() as (base_url, targets):
        settings = settings_for(tmp_path, tokenizer_path, base_url, targets, service_requests=service_requests)
        path = tmp_path / "run.yaml"
        path.write_text(yaml.safe_dump(settings), encoding="utf-8")
        original = (tmp_path / "prefix.jsonl").read_bytes()
        assert await run_config(path) == 0
    report = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    run_id = report["run_id"]
    assert report["status"] == "succeeded"
    assert (tmp_path / "prefix.jsonl").read_bytes() == original
    assert not mock.render_requests
    assert len(mock.requests) == service_requests + 4 + 2
    warmup = mock.requests[service_requests:service_requests + 4]
    formal = mock.requests[service_requests + 4:]
    assert sorted(r.body["messages"][0]["content"] for r in warmup) == [f"shared warmup {i}" for i in range(4)]
    assert [r.body["max_tokens"] for r in warmup] == [1] * 4
    assert [r.body["max_tokens"] for r in formal] == [3] * 2
    assert len({r.body["cache_salt"] for r in (*warmup, *formal)}) == 1
    if service_requests:
        assert mock.requests[0].body["cache_salt"] != formal[0].body["cache_salt"]
    assert mock.max_active_requests == 2 and active_at_formal == [1, 1]
    database = tmp_path / "run.sqlite"
    sqlite = SQLiteResultReader(database)
    assert tuple(sqlite.run_ids()) == (run_id,)
    assert len(tuple(sqlite.iter_turn_records(run_id))) == 2
    assert len(tuple(sqlite.iter_attempt_records(run_id))) == 2
    for reader in (sqlite, SummaryReader(archive.archive_path(database))):
        trial, = reader.trials(run_id)
        preparation = trial["metadata"]["preparation"]
        assert preparation["succeeded_requests"] == service_requests
        cache = preparation["cache_warmup"]
        assert cache["source"] == "dataset"
        assert cache["input_evidence"] == "dataset_requests_preserved"
        assert cache["planned_requests"] == cache["succeeded_requests"] == 4
        assert cache["max_output_tokens"] == 1
        assert cache["usage"]["output_tokens"] == 4
        assert cache["backend_verification"] == "unverified"
        assert trial["scheduling"]["offering_started_ns"] > warmup[-1].received_ns
        points = reader.metric_points(run_id, scope="trial", scope_id=trial["trial_id"], window="overall")
        assert points["total_completion_tokens"]["statistics"]["value"] == 6
        assert points["total_prompt_tokens"]["statistics"]["value"] == sum(r.input_tokens for r in formal)


@pytest.mark.parametrize("failure", ["missing_file", "insufficient_rows", "multi_turn", "http"])
async def test_warmup_failure_never_sends_formal_requests(
    tmp_path, private_sealing_root, tokenizer_path, failure,
):
    mock = StatefulCacheMock(fail_requests=(0,) if failure == "http" else ())
    async with mock.listen() as (base_url, targets):
        settings = settings_for(tmp_path, tokenizer_path, base_url, targets)
        policy = settings["application"]["preparation"]["cache_warmup"]
        if failure == "missing_file":
            policy["dataset"]["loader"]["settings"]["data_files"] = ["missing.jsonl"]
        elif failure == "insufficient_rows":
            policy["sessions"] = 5
        elif failure == "multi_turn":
            write_rows(tmp_path / "prefix.jsonl", [{"id": "conversation", "conversations": [
                {"from": "human", "value": "shared warmup"},
                {"from": "gpt", "value": "recorded answer"},
                {"from": "human", "value": "follow-up"},
                {"from": "gpt", "value": "recorded continuation"},
            ]}])
            policy["sessions"] = 1
            policy["dataset"]["normalization"] = {"plugin": "sharegpt", "settings": {
                "multi_turn": True, "tokenizer_path": str(tokenizer_path),
            }}
        with pytest.raises(PreparationFailed):
            await execute_config(settings, tmp_path)
    assert all("warmup" in r.body["messages"][0]["content"] for r in mock.requests)
    if failure != "http":
        assert not mock.requests and not mock.models_checks
    reader = SQLiteResultReader(tmp_path / "run.sqlite")
    run_id, = reader.run_ids()
    assert not list(reader.iter_turn_records(run_id))
    trial, = reader.trials(run_id)
    assert trial["metadata"]["preparation"]["cache_warmup"]["status"] == "failed"


async def test_cancelling_dataset_warmup_never_starts_formal_requests(
    tmp_path, private_sealing_root, tokenizer_path,
):
    arrived, release = asyncio.Event(), asyncio.Event()
    async def pause(_number):
        arrived.set()
        await release.wait()

    mock = StatefulCacheMock(before_response=pause)
    cancellation = CancellationToken()
    async with mock.listen() as (base_url, targets):
        settings = settings_for(tmp_path, tokenizer_path, base_url, targets)
        task = asyncio.create_task(execute_config(settings, tmp_path, cancellation=cancellation))
        try:
            await asyncio.wait_for(arrived.wait(), timeout=10)
            cancellation.cancel("mock cancellation")
            run = await asyncio.wait_for(task, timeout=10)
            assert run.status == "cancelled"
        finally:
            release.set()
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    assert 1 <= len(mock.requests) <= 2
    assert all("warmup" in r.body["messages"][0]["content"] for r in mock.requests)
    reader = SQLiteResultReader(tmp_path / "run.sqlite")
    assert not list(reader.iter_turn_records(run.id))
    trial, = reader.trials(run.id)
    assert trial["metadata"]["preparation"]["cache_warmup"]["status"] == "cancelled"


@pytest.mark.parametrize("concurrency", [1, 4])
async def test_shipped_yaml_expands_same_prefix_pool_before_formal_load(tmp_path, private_sealing_root, concurrency):
    path = Path(__file__).resolve().parents[2] / "examples/corpus/cache-warmup-dataset.yaml"
    settings = yaml.safe_load(path.read_text(encoding="utf-8"))
    settings["application"]["preparation"]["cache_warmup"]["concurrency"] = concurrency
    mock = StatefulCacheMock()
    async with mock.listen() as (base_url, _targets):
        executor = settings["pipeline"]["executor"]["settings"]
        executor.update(base_url=base_url, model="mock")
        settings["pipeline"]["saver"]["settings"]["path"] = str(tmp_path / "example.sqlite")
        run = await execute_config(settings, path.parent)
    assert run.status == "succeeded", run.error
    assert len(mock.requests) == 12 and not mock.render_requests
    assert [request.body["max_tokens"] for request in mock.requests] == [1] * 4 + [1024] * 8
    assert len({request.body["cache_salt"] for request in mock.requests}) == 1
    contents = [request.body["messages"][0]["content"] for request in mock.requests]
    assert sorted(contents[:4]) == ["shared alpha prefix"] * 2 + ["shared beta prefix"] * 2
    if concurrency == 1:
        assert contents[:4] == ["shared alpha prefix"] * 2 + ["shared beta prefix"] * 2
    assert all(text.startswith("shared alpha prefix ") or text.startswith("shared beta prefix ")
               for text in contents[4:])
    assert {request.destination for request in mock.requests} == {"shared_endpoint"}
    reader = SQLiteResultReader(tmp_path / "example.sqlite")
    assert len(list(reader.iter_turn_records(run.id))) == 8
    trial, = reader.trials(run.id)
    assert trial["metadata"]["preparation"]["cache_warmup"]["input_count"] == 2
    assert trial["metadata"]["preparation"]["cache_warmup"]["covered_inputs"] == 2
    points = reader.metric_points(run.id, scope="trial", scope_id=trial["trial_id"], window="overall")
    assert points["total_completion_tokens"]["statistics"]["value"] == 8192


async def test_already_expanded_dataset_preserves_adjacent_duplicate_rows(tmp_path, private_sealing_root, tokenizer_path):
    mock = StatefulCacheMock()
    async with mock.listen() as (base_url, targets):
        settings = settings_for(tmp_path, tokenizer_path, base_url, targets)
        policy = settings["application"]["preparation"]["cache_warmup"]
        policy.update(repeats=1, concurrency=1)
        write_rows(tmp_path / "prefix.jsonl", [
            {"id": str(i), "token_name": str(i), "created": 0,
             "messages": [{"role": "user", "content": content}]}
            for i, content in enumerate(("prefix A", "prefix A", "prefix B", "prefix B"))
        ])
        run = await execute_config(settings, tmp_path)
    assert run.status == "succeeded", run.error
    assert [row.body["messages"][0]["content"] for row in mock.requests[:4]] == [
        "prefix A", "prefix A", "prefix B", "prefix B",
    ]
    reader = SQLiteResultReader(tmp_path / "run.sqlite")
    trial, = reader.trials(run.id)
    fact = trial["metadata"]["preparation"]["cache_warmup"]
    assert fact["input_count"] == fact["covered_inputs"] == fact["succeeded_requests"] == 4
    assert len(list(reader.iter_turn_records(run.id))) == 2


async def test_cancellation_waits_for_dataset_worker_before_closing_payloads(tmp_path, tokenizer_path, monkeypatch):
    from perf_benchmark.app import cache_warmup_dataset
    from perf_benchmark.pipeline.preparation import streaming

    entered, released, finished = threading.Event(), threading.Event(), threading.Event()
    closed_early = []
    original_batch = streaming._prepare_normalized_batch
    original_close = cache_warmup_dataset.BlobStore.close
    def pause_batch(*args):
        entered.set()
        try:
            assert released.wait(10)
            return original_batch(*args)
        finally:
            finished.set()

    def close(store):
        closed_early.append(entered.is_set() and not finished.is_set())
        original_close(store)

    monkeypatch.setattr(streaming, "_prepare_normalized_batch", pause_batch)
    monkeypatch.setattr(cache_warmup_dataset.BlobStore, "close", close)
    settings = settings_for(tmp_path, tokenizer_path, "http://127.0.0.1:1", [])
    dataset = settings["application"]["preparation"]["cache_warmup"]["dataset"]
    task = asyncio.create_task(cache_warmup_dataset.prepare_dataset(dataset, tmp_path, CancellationToken(), 2402))
    try:
        assert await asyncio.to_thread(entered.wait, 10)
        task.cancel()
        await asyncio.sleep(0.05)
        assert not task.done()
    finally:
        released.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert finished.is_set() and closed_early == [False]
