"""Stateful, loopback-only vLLM mock for cache warmup acceptance.

Run the multi-node scenarios from the repository root with
``uv run python -m benchmarks.cache_warmup_mock``.
"""

import asyncio
from collections import OrderedDict
from contextlib import AsyncExitStack, asynccontextmanager, redirect_stdout
from dataclasses import dataclass
from datetime import datetime, timezone
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from aiohttp import web
from aiohttp.test_utils import TestServer

from perf_benchmark.app.main import execute_config
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, archive
from perf_benchmark.plugins.saver.sqlite.parquet_reader import SummaryReader


BLOCK_SIZE = 4
RANKS = {"worker-a": ("0", "1"), "worker-b": ("0",)}
FIRST_RANK = ("worker-a", "0")
SECOND_RANK = ("worker-a", "1")
OTHER_NODE = ("worker-b", "0")
FAULT_REASONS = {
    "503": "prefix_cache_metrics_http_failed",
    "reset": "prefix_cache_counter_reset",
    "series": "prefix_cache_series_mismatch",
}


class PrefixBlocks:
    """Store complete chained prefix blocks in a capacity-limited LRU."""

    def __init__(self, capacity):
        self.capacity = capacity
        self.blocks = OrderedDict()

    def access(self, model, salt, tokens):
        prefixes = [
            (model, salt, tokens[:end])
            for end in range(BLOCK_SIZE, len(tokens) + 1, BLOCK_SIZE)
        ]
        hits = 0
        for prefix in prefixes:
            if prefix not in self.blocks:
                break
            hits += BLOCK_SIZE
        for prefix in prefixes:
            self.blocks[prefix] = None
            self.blocks.move_to_end(prefix)
            if len(self.blocks) > self.capacity:
                self.blocks.popitem(last=False)
        return hits


def _bytes(value):
    return tuple(byte + 256 for byte in value.encode("utf-8"))


def _template(body, field):
    # Each message has a role boundary and an end marker. System and tools are
    # included before messages so changes exercise the actual cached prefix.
    tokens = ()
    for marker, key in ((1, "instructions"), (2, "tools")):
        if key in body:
            tokens += (marker, *_bytes(json.dumps(body[key], sort_keys=True)), 3)
    messages = body[field]
    if isinstance(messages, str):
        messages = [{"role": "user", "content": messages}]
    for message in messages:
        tokens += (4, *_bytes(message["role"]), 5,
                   *_bytes(json.dumps(message["content"], sort_keys=True)), 6)
    return tokens


def _input_tokens(protocol, body):
    if protocol == "completions":
        prompt = body["prompt"]
        if not isinstance(prompt, list) or any(type(token) is not int for token in prompt):
            raise web.HTTPBadRequest(text="mock Completions requires raw integer IDs")
        return tuple(prompt)
    return _template(body, "input" if protocol == "responses" else "messages")


def _sse(protocol, answer, input_tokens, output_tokens):
    usage = {"prompt_tokens": input_tokens, "completion_tokens": output_tokens,
             "total_tokens": input_tokens + output_tokens}
    if protocol == "responses":
        events = [
            {"type": "response.output_text.delta", "delta": answer,
             "item_id": "item", "output_index": 0, "content_index": 0},
            {"type": "response.completed", "response": {
                "status": "completed", "output": [{"id": "item", "type": "message",
                    "role": "assistant", "content": [{"type": "output_text", "text": answer}]}],
                "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
            }},
        ]
    elif protocol == "chat":
        events = [
            {"choices": [{"index": 0, "delta": {"content": answer}}]},
            {"choices": [{"index": 0, "delta": {}, "finish_reason": "length"}], "usage": usage},
        ]
    else:
        events = [{"choices": [{"index": 0, "text": answer, "finish_reason": "length"}], "usage": usage}]
    return "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"


@dataclass(frozen=True)
class Request:
    protocol: str
    body: dict
    target: str
    rank: str
    input_tokens: int
    local_hits: int
    external_hits: int
    output: str
    received_at: datetime
    received_ns: int
    destination: str = "shared_endpoint"


def _counter_text(family, series):
    lines = []
    for index, role in enumerate(("queries", "hits")):
        metric = f"vllm:{family}_{role}"
        lines.append(f"# TYPE {metric} counter\n")
        for (model, rank), tokens in sorted(series.items()):
            lines.append(f'{metric}_total{{model_name="{model}",engine="{rank}"}} {tokens[index]}\n')
    return "".join(lines)


class StatefulCacheMock:
    def __init__(self, *, routes=(), capacity=64, fault=None, fail_requests=(), delay=0,
                 before_response=None, direct_routes=None, hidden_ranks=()):
        self.routes = tuple(routes)
        self.direct_routes = dict(direct_routes or {})
        self.hidden_ranks = frozenset(hidden_ranks)
        self.destinations = []
        self.active_requests = self.max_active_requests = 0
        self.fault = fault
        self.fail_requests = frozenset(fail_requests)
        self.delay = delay
        self.before_response = before_response
        self.models_checks = 0
        self.requests: list[Request] = []
        self.render_requests: list[dict] = []
        self.scrapes = {target: [] for target in RANKS}
        self.caches = {(target, rank): PrefixBlocks(capacity) for target, ranks in RANKS.items() for rank in ranks}
        self.connector = PrefixBlocks(capacity)
        self.local = {target: {("mock", rank): [0, 0] for rank in ranks} for target, ranks in RANKS.items()}
        self.external = {("mock", rank): [0, 0] for rank in RANKS["worker-a"]}

    async def models(self, _request):
        self.models_checks += 1
        return web.json_response({"data": [{"id": "mock"}]})

    async def render_chat(self, request):
        body = await request.json()
        self.render_requests.append(body)
        return web.json_response({
            "token_ids": list(_input_tokens("chat", body)),
            "features": None,
            "model": body["model"],
            "cache_salt": body.get("cache_salt"),
        })

    async def complete(self, request):
        protocol = request.match_info["protocol"]
        body = await request.json()
        tokens = _input_tokens(protocol, body)
        number = len(self.requests)
        declared = (request.match_info.get("target"), request.match_info.get("rank"))
        if declared[0] is None:
            target, rank = self.routes[number] if number < len(self.routes) else FIRST_RANK
            destination = "shared_endpoint"
        else:
            if declared not in self.caches:
                raise web.HTTPNotFound()
            target, rank = self.direct_routes.get(declared, declared)
            destination = "/".join(declared)
        model, salt = body["model"], body.get("cache_salt")
        failed = number in self.fail_requests
        local_hits = external_hits = 0
        if not failed:
            local_hits = self.caches[target, rank].access(model, salt, tokens)
            local = self.local[target].setdefault((model, rank), [0, 0])
            local[0] += len(tokens)
            local[1] += local_hits
            if target == "worker-a":
                external_hits = max(0, self.connector.access(model, salt, tokens) - local_hits)
                external = self.external.setdefault((model, rank), [0, 0])
                external[0] += len(tokens) - local_hits
                external[1] += external_hits
        answer = f"answer-{number}"
        self.requests.append(Request(protocol, body, target, rank, len(tokens), local_hits, external_hits,
                                     answer, datetime.now(timezone.utc), perf_counter_ns(), destination))
        self.active_requests += 1
        self.max_active_requests = max(self.max_active_requests, self.active_requests)
        try:
            if failed:
                return web.Response(status=503)
            if self.before_response is not None:
                await self.before_response(number)
            if self.delay:
                await asyncio.sleep(self.delay)
            output_tokens = body.get("max_tokens", body.get("max_completion_tokens", body.get("max_output_tokens", 1)))
            if protocol == "completions" and body.get("stream") is False:
                return web.json_response({
                    "choices": [{"index": 0, "text": answer, "finish_reason": "length"}],
                    "usage": {"prompt_tokens": len(tokens), "completion_tokens": output_tokens,
                              "total_tokens": len(tokens) + output_tokens},
                })
            return web.Response(text=_sse(protocol, answer, len(tokens), output_tokens), content_type="text/event-stream")
        finally:
            self.active_requests -= 1

    def exporter(self, target):
        async def metrics(_request):
            self.scrapes[target].append(len(self.requests))
            local = {key: value for key, value in self.local[target].items()
                     if (target, key[1]) not in self.hidden_ranks}
            if target == "worker-b" and len(self.scrapes[target]) == 2:
                if self.fault == "503":
                    return web.Response(status=503)
                if self.fault == "reset":
                    local = {key: (0, 0) for key in local}
                if self.fault == "series":
                    local = {**local, ("mock", "2"): (0, 0)}
            text = _counter_text("prefix_cache", local)
            if target == "worker-a":
                text += _counter_text("external_prefix_cache", {
                    key: value for key, value in self.external.items() if (target, key[1]) not in self.hidden_ranks
                })
            return web.Response(text=text)

        app = web.Application()
        app.router.add_get("/metrics", metrics)
        return TestServer(app)

    @asynccontextmanager
    async def listen(self):
        gateway = web.Application()
        gateway.router.add_get("/v1/models", self.models)
        gateway.router.add_get("/replicas/{target}/{rank}/v1/models", self.models)
        gateway.router.add_post("/v1/{protocol:completions|responses}", self.complete)
        gateway.router.add_post("/v1/{protocol:chat}/completions", self.complete)
        gateway.router.add_post("/v1/chat/completions/render", self.render_chat)
        gateway.router.add_post("/replicas/{target}/{rank}/v1/{protocol:completions|responses}", self.complete)
        gateway.router.add_post("/replicas/{target}/{rank}/v1/{protocol:chat}/completions", self.complete)
        async with AsyncExitStack() as servers:
            model = await servers.enter_async_context(TestServer(gateway))
            self.destinations = [
                {"name": f"{target}-{rank}", "replica": f"{target}-rank-{rank}",
                 "base_url": str(model.make_url(f"/replicas/{target}/{rank}"))}
                for target, ranks in RANKS.items() for rank in ranks
            ]
            targets = []
            for target in RANKS:
                exporter = await servers.enter_async_context(self.exporter(target))
                targets.append({"name": target, "url": str(exporter.make_url("/metrics"))})
            yield str(model.make_url("")).rstrip("/"), targets


def write_rows(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def token_rows(prompts):
    return [
        {"id": f"prompt-{index}", "prompt": prompt, "requested_output_tokens": 3}
        for index, prompt in enumerate(prompts)
    ]


def config(source, database, base_url, targets, *, cache_warmup=None, sessions=1, service_requests=1):
    preparation = {"adapter": "vllm", "exclusive": True, "warmup_requests": service_requests}
    if cache_warmup is not None:
        preparation["cache_warmup"] = cache_warmup
    return {
        "name": "stateful-cache-warmup",
        "logging": {"level": "WARNING", "stream": "stderr"},
        "application": {"preparation": preparation, "prefix_cache": {"targets": targets}},
        "pipeline": {
            "loader": {"plugin": "hf-datasets", "settings": {
                "dataset": "json", "data_files": [str(source)], "split": "train", "batch_rows": 2,
            }},
            "normalization": {"plugin": "tokenize-prompt"},
            "selector": {"plugin": "all"},
            "executor": {"plugin": "openai-completions", "settings": {
                "base_url": base_url, "model": "mock", "cache_isolation": "salt",
            }},
            "scheduler": {"plugin": "turn-closed-loop", "settings": {
                "max_concurrency": 1, "stop": {"session_count": sessions}, "on_exhausted": "error",
            }},
            "metrics": {"plugin": "standard"},
            "saver": {"plugin": "sqlite", "settings": {"path": str(database)}},
            "exporter": {},
        },
    }


async def check_multinode(directory, *, warm, fault=None, open_loop=False):
    """Compare state-derived cache and counters with formal SQLite/Parquet results."""
    directory.mkdir(exist_ok=True)
    source, database = (directory / filename for filename in ("input.jsonl", "run.sqlite"))
    first = list(range(12))
    second = list(range(100, 112))
    prompts = [first, second, first[:8] + list(range(12, 16)), second[:8] + list(range(112, 116))]
    write_rows(source, token_rows(prompts))
    original = source.read_bytes()
    preparation_routes = (FIRST_RANK, OTHER_NODE) * (2 if warm else 1)
    formal_routes = (FIRST_RANK, OTHER_NODE, SECOND_RANK, OTHER_NODE)
    mock = StatefulCacheMock(routes=preparation_routes + formal_routes, fault=fault, delay=0.01)
    policy = {"source": "token_prefix", "tokens": 8, "max_requests": 2} if warm else None
    async with mock.listen() as (base_url, targets):
        settings = config(source, database, base_url, targets, cache_warmup=policy,
                          sessions=len(prompts), service_requests=2)
        if open_loop:
            scheduler = settings["pipeline"]["scheduler"]
            scheduler["plugin"] = "turn-open-loop"
            scheduler["settings"].update(request_rate=50, max_pending_requests=8)
        run = await execute_config(settings, directory)

    assert run.status == "succeeded", run.error
    assert source.read_bytes() == original
    assert mock.models_checks == 1
    preparation_count = len(preparation_routes)
    assert len(mock.requests) == preparation_count + 4
    assert mock.scrapes == {target: [preparation_count, preparation_count + 4] for target in RANKS}
    service, formal = mock.requests[:2], mock.requests[preparation_count:]
    assert [item.body["prompt"] for item in service] == prompts[:2]
    assert [(item.body["prompt"], item.body["max_tokens"]) for item in formal] == [
        (prompt, 3) for prompt in prompts
    ]
    formal_salt = formal[0].body["cache_salt"]
    assert all(item.body["cache_salt"] == formal_salt for item in formal)
    assert all(item.body["cache_salt"] != formal_salt for item in service)
    if warm:
        fills = mock.requests[2:preparation_count]
        assert [(item.body["prompt"], item.body["max_tokens"]) for item in fills] == [
            (first[:8], 1), (second[:8], 1),
        ]
        assert all(item.body["cache_salt"] == formal_salt for item in fills)
        assert [item.local_hits for item in fills] == [0, 0]
    formal_hits = [item.local_hits for item in formal]
    assert formal_hits == ([8, 8, 0, 8] if warm else [0, 0, 0, 8])
    assert [item.external_hits for item in formal] == [0, 0, 8, 0]

    sqlite = SQLiteResultReader(database)
    parquet = SummaryReader(archive.archive_path(database))
    turns = tuple(sqlite.iter_turn_records(run.id))
    assert len(turns) == 4 and len(tuple(sqlite.iter_attempt_records(run.id))) == 4
    assert [turn["usage"]["prompt_tokens"] for turn in turns] == [12] * 4
    assert [turn["usage"]["completion_tokens"] for turn in turns] == [3] * 4

    trial = sqlite.trials(run.id, include_diagnostics=True)[0]
    assert datetime.fromisoformat(run.started_at) <= service[0].received_at
    assert mock.requests[preparation_count - 1].received_at < datetime.fromisoformat(trial["started_at"])
    assert datetime.fromisoformat(trial["started_at"]) <= formal[0].received_at
    assert formal[-1].received_at <= datetime.fromisoformat(run.finished_at)
    scheduling = trial["scheduling"]
    assert mock.requests[preparation_count - 1].received_ns < scheduling["offering_started_ns"]
    assert scheduling["offering_started_ns"] <= formal[0].received_ns
    assert [scheduling[f"{phase}_attempts"] for phase in ("offered", "admitted", "completed")] == [4] * 3
    preparation = trial["metadata"]["preparation"]
    assert preparation["planned_requests"] == preparation["succeeded_requests"] == 2
    fact = preparation.get("cache_warmup")
    retained = {
        "status": "completed", "source": "token_prefix", "selected_sessions": 4,
        "planned_requests": 2, "attempted_requests": 2, "succeeded_requests": 2, "prefix_tokens": 8,
        "target_scope": "initial_cycle_0", "input_evidence": "raw_token_prefix_preserved",
        "backend_verification": "unverified", "failure_reason": None,
    }
    if warm:
        assert {key: fact[key] for key in retained} == retained
        assert fact["routing_mode"] == "shared_endpoint"
        assert fact["actual_route_verification"] == "unverified"
        assert fact["input_count"] == 2
        assert fact["usage"] == {"input_tokens": 16, "output_tokens": 2,
                                 "input_observed_requests": 2, "output_observed_requests": 2}
        assert fact["destinations"][0]["covered_inputs"] == 2
    else:
        assert fact is None
    diagnostics = trial["diagnostics"]["prefix_cache"]
    archived_trial = parquet.trials(run.id, include_diagnostics=True)[0]
    assert archived_trial["metadata"]["preparation"] == preparation
    assert archived_trial["diagnostics"]["prefix_cache"] == diagnostics
    assert diagnostics["coverage"] == {
        "local": {"observed": 1 if fault else 2, "expected": 2},
        "external": {"observed": 1, "expected": 2},
    }
    worker_a, worker_b = diagnostics["targets"]
    assert [row["hit_tokens"] for row in worker_a["local"]["series"]] == [8 if warm else 0, 0]
    assert [row["hit_tokens"] for row in worker_a["external"]["series"]] == [0, 8]
    assert worker_b["external"]["reason"] == (
        "prefix_cache_metrics_http_failed" if fault == "503" else "prefix_cache_counters_missing"
    )
    assert worker_b["local"]["reason"] == FAULT_REASONS.get(fault)
    if not fault:
        assert [row["hit_tokens"] for row in worker_b["local"]["series"]] == [16 if warm else 8]

    for reader in (sqlite, parquet):
        points = reader.metric_points(run.id, scope="trial", scope_id=trial["trial_id"], window="overall")
        assert points["total_prompt_tokens"]["statistics"]["value"] == 48
        assert points["total_completion_tokens"]["statistics"]["value"] == 12
        for name, expected in {
            "query_tokens": 48, "hit_tokens": sum(formal_hits), "hit_rate": sum(formal_hits) / 48,
        }.items():
            point = points[f"prefix_cache_{name}"]
            if fault:
                assert point["availability"] == "unavailable"
                assert point["unavailable_reason"] == "prefix_cache_partial_target_coverage"
                assert point["statistics"]["value"] is None
            else:
                assert point["availability"] == "available"
                assert point["statistics"]["value"] == expected
    return {
        "warmup": warm, "fault": fault, "status": run.status, "formal_turns": len(turns),
        "formal_local_hits": formal_hits, "scrapes_after_requests": mock.scrapes,
        "coverage": diagnostics["coverage"], "cache_warmup": fact,
        "formal_query_tokens": None if fault else 48,
        "formal_hit_tokens": None if fault else sum(formal_hits),
    }


async def check_routed_multinode(directory, *, mode):
    """Distinguish delivery, actual mocked rank coverage, and cache residency."""
    directory.mkdir(exist_ok=True)
    source, database = directory / "input.jsonl", directory / "run.sqlite"
    prompts = [list(range(12)), list(range(100, 112))] * 3
    write_rows(source, token_rows(prompts))
    formal_routes = (FIRST_RANK, FIRST_RANK, SECOND_RANK, SECOND_RANK, OTHER_NODE, OTHER_NODE)
    forwarding = ({rank: FIRST_RANK for rank in (FIRST_RANK, SECOND_RANK, OTHER_NODE)}
                  if mode == "forwarded" else None)
    mock = StatefulCacheMock(routes=(FIRST_RANK,) * 7 + formal_routes,
        capacity=3 if mode == "evicted" else 64, direct_routes=forwarding,
        hidden_ranks=(SECOND_RANK,) if mode == "missing-rank" else (), delay=0.005)
    policy = ({"source": "first_turns", "sessions": 2} if mode == "evicted" else
              {"source": "token_prefix", "tokens": 8, "max_requests": 2})
    if mode == "shared-skew":
        policy["repeats"] = 3
    policy["concurrency"] = 1 if mode == "evicted" else 2
    async with mock.listen() as (base_url, targets):
        if mode != "shared-skew":
            policy["destinations"] = mock.destinations
        settings = config(source, database, base_url, targets, cache_warmup=policy, sessions=6)
        run = await execute_config(settings, directory)
    assert run.status == "succeeded", run.error
    fills, formal = mock.requests[1:7], mock.requests[7:]
    expected_hits = ([8, 8, 0, 0, 0, 0] if mode in {"shared-skew", "forwarded"} else
                     [0] * 6 if mode == "evicted" else [8] * 6)
    assert [row.local_hits for row in formal] == expected_hits
    assert len({row.body["cache_salt"] for row in fills + formal}) == 1
    assert mock.requests[0].body["cache_salt"] != formal[0].body["cache_salt"]
    assert mock.scrapes == {target: [7, 13] for target in RANKS}
    reader = SQLiteResultReader(database)
    trial = reader.trials(run.id, include_diagnostics=True)[0]
    fact = trial["metadata"]["preparation"]["cache_warmup"]
    assert fact["succeeded_requests"] == 6
    assert fact["actual_route_verification"] == fact["backend_verification"] == "unverified"
    assert all(target["covered_inputs"] == 2 for target in fact["destinations"])
    assert fact["formal_start_delay_ms"] > 0
    assert len(tuple(reader.iter_turn_records(run.id))) == 6
    points = reader.metric_points(run.id, scope="trial", scope_id=trial["trial_id"], window="overall")
    assert points["total_prompt_tokens"]["statistics"]["value"] == 72
    assert points["total_completion_tokens"]["statistics"]["value"] == 18
    observed_queries = 48 if mode == "missing-rank" else 72
    observed_hits = 32 if mode == "missing-rank" else sum(expected_hits)
    assert points["prefix_cache_query_tokens"]["statistics"]["value"] == observed_queries
    assert points["prefix_cache_hit_tokens"]["statistics"]["value"] == observed_hits
    actual_pairs = {(row.target, row.rank, tuple(row.body["prompt"])) for row in fills}
    return {"mode": mode, "status": run.status, "formal_local_hits": expected_hits,
            "mock_actual_input_rank_pairs": len(actual_pairs), "configured_inputs": fact["input_count"],
            "successful_destination_input_pairs": sum(row["covered_inputs"] for row in fact["destinations"]),
            "actual_route_verification": fact["actual_route_verification"],
            "backend_verification": fact["backend_verification"], "cache_usage": fact["usage"],
            "cache_duration_ms": fact["duration_ms"], "formal_start_delay_ms": fact["formal_start_delay_ms"],
            "max_simultaneous_requests": mock.max_active_requests,
            "metrics_target_coverage": trial["diagnostics"]["prefix_cache"]["coverage"]["local"],
            "formal_metric_query_tokens": observed_queries, "formal_metric_hit_tokens": observed_hits}


async def main():
    with TemporaryDirectory(prefix="cache-warmup-mock-") as temporary:
        directory = Path(temporary)
        for name, warm, fault in (
            ("cold", False, None), ("warm", True, None),
            ("warm-503", True, "503"), ("warm-reset", True, "reset"), ("warm-series", True, "series"),
        ):
            with redirect_stdout(StringIO()):
                result = await check_multinode(directory / name, warm=warm, fault=fault)
            print(json.dumps({"case": name, **result}), flush=True)
        for mode in ("direct", "shared-skew", "forwarded", "evicted", "missing-rank"):
            with redirect_stdout(StringIO()):
                result = await check_routed_multinode(directory / mode, mode=mode)
            print(json.dumps({"case": mode, **result}), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
