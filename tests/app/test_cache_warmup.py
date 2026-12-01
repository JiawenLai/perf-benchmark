"""Preparation selection, isolation, and failure facts at the Executor boundary."""
import asyncio
from copy import deepcopy
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestServer
import orjson
import pytest

from perf_benchmark.app.preparation import ServicePreparation, PreparationFailed, PreparationCancelled
from perf_benchmark.core.models import Session, Turn
from perf_benchmark.pipeline.contracts.executor import AttemptResult, ExecutorTrial
from perf_benchmark.pipeline.preparation.payloads import BlobStore
from perf_benchmark.plugins.executor.openai_completions import OpenAICompletionsExecutor, validate
from perf_benchmark.runtime.cancellation import CancellationToken


def executor_config(base="http://127.0.0.1:1"):
    return {"plugin": "openai-completions", "settings": {
        "base_url": base, "model": "mock", "cache_isolation": "salt", "max_tokens": 9,
    }}


def effective(count=None, *, mode="turn-closed-loop", parameters=None, graph=None):
    parameters = parameters or {}
    return SimpleNamespace(id="trial", request_parameters=parameters,
        plan=SimpleNamespace(stop=SimpleNamespace(session_count=count), graph_replay=graph,
                             load_profile=SimpleNamespace(mode=mode)),
        executor_trial=lambda: ExecutorTrial("trial", parameters))


class Corpus:
    def __init__(self, store, prompts, turns=1):
        self.payloads = store
        self.sessions = []
        for i, prompt in enumerate(prompts):
            items = [Turn(store.append(orjson.dumps({"prompt": prompt})), id=f"source-{i}-{j}",
                          ordinal=j, input_kind="completion", requested_output_tokens=7)
                     for j in range(turns)]
            self.sessions.append(Session(items, id=f"source-{i}"))
        store.seal()
        self.session_count = len(self.sessions)
        self.turn_count = len(self.sessions) * turns

    def warmup_sessions(self, trial, count):
        remaining = count
        for session in deepcopy(self.sessions):
            if not remaining:
                break
            session.turns = session.turns[:remaining]
            session.metadata = {"warmup": True}
            session.link()
            remaining -= len(session.turns)
            yield session
        if remaining:
            raise ValueError("insufficient warmup input")

    def session_stream(self, trial, *, session_count, on_exhausted):
        assert on_exhausted == "error" and session_count <= self.session_count
        async def generate():
            for session in deepcopy(self.sessions[:session_count]):
                session.link()
                yield session
        return generate()


class RecordingRuntime:
    def __init__(self, *, fail_at=None, close_error=False, block_at=None):
        self.inputs = []
        self.closed = []
        self.fail_at = fail_at
        self.close_error = close_error
        self.block_at = block_at
        self.started = asyncio.Event()

    async def prepare(self): pass
    async def prepare_attempt(self, value): return value
    async def execute_attempt(self, value, signal):
        with value.payloads.view(value.turn.request_payload_ref) as body:
            self.inputs.append((value.cache_domain, orjson.loads(body), value.turn.requested_output_tokens,
                                value.is_final_turn, dict(value.live_history)))
        if len(self.inputs) == self.block_at:
            self.started.set()
            await asyncio.Event().wait()
        result = AttemptResult(value.turn.id, 1)
        if len(self.inputs) == self.fail_at:
            result.status = "failed"
            result.request.http_status = 503
        return result
    async def release(self, value): self.closed.append("release")
    async def close_session(self, identity): self.closed.append("session")
    async def close(self):
        self.closed.append("runtime")
        if self.close_error:
            raise RuntimeError("PRIVATE cleanup information")


class Executor(OpenAICompletionsExecutor):
    def __init__(self, settings, runtime):
        super().__init__(validate(settings))
        self.runtime = runtime
    async def create_runtime(self, trial, ctx): return self.runtime


@pytest.fixture
def corpus_factory():
    stores = []
    def create(prompts=None, turns=1):
        store = BlobStore()
        stores.append(store)
        return Corpus(store, prompts or [[10, 11, 12, 13, 14, 15], [20, 21, 22, 23, 24, 25]], turns)
    yield create
    for store in stores:
        store.close()


@pytest.mark.parametrize("cache", [
    {}, {"source": "first_turns", "sessions": True}, {"source": "first_turns", "sessions": 0},
    {"source": "first_turns", "sessions": 1, "tokens": 4},
    {"source": "token_prefix", "tokens": 4},
    {"source": "token_prefix", "tokens": 4, "max_requests": False},
    {"source": "token_prefix", "tokens": 4, "max_requests": 3, "sessions": 0},
])
def test_invalid_cache_policy_rejected(cache):
    with pytest.raises(ValueError):
        ServicePreparation({"adapter": "vllm", "exclusive": True, "cache_warmup": cache}, executor_config())


def test_chat_token_prefix_requires_an_explicit_multi_session_sample():
    executor = {**executor_config(), "plugin": "openai-chat"}
    cache = {"source": "token_prefix", "tokens": 4, "max_requests": 3}
    for sessions in (None, 1):
        if sessions is not None:
            cache["sessions"] = sessions
        with pytest.raises(ValueError, match="at least two sessions"):
            ServicePreparation({"adapter": "vllm", "exclusive": True, "cache_warmup": cache}, executor)
    cache["sessions"] = 3
    assert ServicePreparation(
        {"adapter": "vllm", "exclusive": True, "cache_warmup": cache}, executor,
    ).cache_settings.sessions == 3


@pytest.mark.parametrize("changes", [{"adapter": "sglang"}, {"isolation": "none"},
                                      {"isolation": "first_turn_prefix"}, {"plugin": "rerank"}])
def test_cache_policy_rejects_unsupported_protocol_or_isolation(changes):
    config = executor_config()
    config["settings"]["cache_isolation"] = changes.get("isolation", "salt")
    config["plugin"] = changes.get("plugin", config["plugin"])
    with pytest.raises(ValueError):
        ServicePreparation({"adapter": changes.get("adapter", "vllm"), "exclusive": True,
                            "cache_warmup": {"source": "first_turns", "sessions": 1}}, config)


async def run_prepare(corpus, policy, runtime, *, trial=None, cancellation=None):
    async def models(request): return web.json_response({"data": [{"id": "mock"}]})
    app = web.Application()
    app.router.add_get("/v1/models", models)
    async with TestServer(app) as server:
        config = executor_config(str(server.make_url("" )).rstrip("/"))
        prepare = ServicePreparation({"adapter": "vllm", "exclusive": True, "warmup_requests": 1,
                                      "cache_warmup": policy}, config, observe_prefix_cache=False)
        return await prepare.prepare(trial or effective(), cancellation or CancellationToken(), corpus,
                                     Executor(config["settings"], runtime))


async def test_first_turns_seeds_each_session_once_without_mutating_source(corpus_factory):
    corpus = corpus_factory(turns=3)
    runtime = RecordingRuntime()
    fact = await run_prepare(corpus, {"source": "first_turns", "sessions": 2}, runtime,
                             trial=effective(5))
    assert [row[0] for row in runtime.inputs] == ["service_warmup", "formal", "formal"]
    assert [row[1]["prompt"][0] for row in runtime.inputs] == [10, 10, 20]
    assert all(row[2] == 7 and row[3] for row in runtime.inputs)
    assert all(len(session.turns) == 3 and session.turns[0].status == "pending" for session in corpus.sessions)
    assert fact.cache_warmup.status == "completed"
    assert fact.cache_warmup.selected_sessions == fact.cache_warmup.succeeded_requests == 2
    assert fact.cache_warmup.target_scope == "initial_cycle_0"
    assert runtime.closed.count("release") == 5 and runtime.closed.count("runtime") == 1


async def test_each_prefix_copies_are_adjacent_without_changing_formal_inputs(corpus_factory):
    corpus = corpus_factory([[10, 11, 12, 13, 50], [10, 11, 12, 13, 60],
                             [20, 21, 22, 23, 70]])
    runtime = RecordingRuntime()
    fact = await run_prepare(corpus, {"source": "token_prefix", "tokens": 4,
                             "max_requests": 2, "repeats": 2, "concurrency": 1}, runtime)
    assert [row[1]["prompt"] for row in runtime.inputs[1:]] == [
        [10, 11, 12, 13], [10, 11, 12, 13], [20, 21, 22, 23], [20, 21, 22, 23],
    ]
    assert [row[2] for row in runtime.inputs] == [7, 1, 1, 1, 1]
    assert fact.cache_warmup.planned_requests == fact.cache_warmup.succeeded_requests == 4
    assert fact.cache_warmup.covered_inputs == 2
    assert fact.cache_warmup.dispatch_order == "input_repeat"
    assert runtime.closed.count("runtime") == 1
    assert all(session.turns[0].requested_output_tokens == 7 for session in corpus.sessions)


def test_valid_backend_destination_is_rejected_before_preparation():
    with pytest.raises(ValueError, match="destinations"):
        ServicePreparation({"adapter": "vllm", "exclusive": True, "cache_warmup": {
            "source": "first_turns", "sessions": 1,
            "destinations": [{"name": "dp-0", "base_url": "http://backend:8000", "replica": "rank-0"}],
        }}, executor_config("http://inference-service:8000"))


async def test_costs_partial_usage_and_repeated_input_coverage(corpus_factory):
    class Runtime(RecordingRuntime):
        async def execute_attempt(self, value, signal):
            result = await super().execute_attempt(value, signal)
            await asyncio.sleep(.002)
            if len(self.inputs) % 2:
                result.usage = {"prompt_tokens": 6, "completion_tokens": 7}
            return result
    runtime = Runtime()
    fact = await run_prepare(corpus_factory(), {"source": "first_turns", "sessions": 2,
                             "repeats": 2, "concurrency": 1}, runtime)
    cache = fact.cache_warmup
    assert cache.planned_requests == cache.attempted_requests == cache.succeeded_requests == 4
    assert cache.input_count == cache.covered_inputs == 2
    assert cache.usage.input_tokens == 12 and cache.usage.output_tokens == 14
    assert cache.usage.input_observed_requests == cache.usage.output_observed_requests == 2
    assert fact.service_usage.input_tokens == 6 and fact.service_usage.output_tokens == 7
    assert fact.attempted_requests == 1 and fact.duration_ms >= cache.duration_ms >= 8
    assert fact.planning_duration_ms >= 0 and fact.service_duration_ms >= 2
    assert fact.cleanup_duration_ms >= 0 and cache.completed_ns > 0
    assert cache.formal_start_delay_ms is None
    assert cache.output_policy == "preserve"
    assert isinstance(cache.endpoint_fingerprint, str) and len(cache.endpoint_fingerprint) == 64
    assert cache.backend_verification == cache.actual_route_verification == "unverified"


@pytest.mark.parametrize("extra", [
    {"repeats": 0}, {"concurrency": 33}, {"concurrency": True}, {"request_limit": 0},
    {"destinations": []}, {"destinations": [{"name": "a", "base_url": "http://u:p@host", "replica": "0"}]},
    {"destinations": [{"name": "a", "base_url": "http://host", "replica": "0"},
                      {"name": "b", "base_url": "http://host/", "replica": "1"}]},
    {"destinations": [{"name": "a", "base_url": "http://one", "replica": "0"},
                      {"name": "b", "base_url": "http://two", "replica": "0"}]},
])
def test_invalid_dispatch_policy_rejected(extra):
    with pytest.raises(ValueError):
        ServicePreparation({"adapter": "vllm", "exclusive": True,
            "cache_warmup": {"source": "first_turns", "sessions": 1, **extra}}, executor_config())


async def test_total_dispatch_limit_rejects_before_http(corpus_factory):
    config, runtime = executor_config(), RecordingRuntime()
    preparation = ServicePreparation({"adapter": "vllm", "exclusive": True,
        "cache_warmup": {"source": "first_turns", "sessions": 2, "repeats": 2,
                         "request_limit": 3}}, config)
    with pytest.raises(PreparationFailed) as error:
        await preparation.prepare(effective(), CancellationToken(), corpus_factory(),
                                  Executor(config["settings"], runtime))
    assert error.value.fact.cache_state == "not_sent"
    assert runtime.inputs == runtime.closed == []


async def test_cache_failure_stops_dispatch_before_slow_release_finishes(corpus_factory):
    class Runtime(RecordingRuntime):
        def __init__(self):
            super().__init__(fail_at=2)
            self.releasing = asyncio.Event()
            self.release_allowed = asyncio.Event()
        async def release(self, value):
            if value.cache_domain == "formal" and value.session.id.endswith("cache-warmup-0:0"):
                self.releasing.set()
                await self.release_allowed.wait()
            await super().release(value)
    runtime = Runtime()
    task = asyncio.create_task(run_prepare(corpus_factory(), {
        "source": "first_turns", "sessions": 2, "repeats": 10, "concurrency": 2}, runtime))
    await asyncio.wait_for(runtime.releasing.wait(), 2)
    for _ in range(200):
        await asyncio.sleep(0)
    dispatched_before_release = len(runtime.inputs) - 1
    runtime.release_allowed.set()
    with pytest.raises(PreparationFailed):
        await task
    assert dispatched_before_release <= 2


async def test_cancelled_target_baseline_includes_wait_in_total_cost(monkeypatch):
    from perf_benchmark.app.preparation import ApplicationPreparation
    from perf_benchmark.pipeline.contracts.preparation import PreparationFact
    now = 1_000_000_000
    monkeypatch.setattr("perf_benchmark.app.preparation.perf_counter_ns", lambda: now)
    entered = asyncio.Event()
    class Service:
        async def prepare(self, *args):
            return PreparationFact("vllm", 1, 1, "unknown", duration_ms=0)
    async def baseline(*args):
        nonlocal now
        now += 25_000_000
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            now += 5_000_000
    monkeypatch.setattr("perf_benchmark.app.preparation.capture_target_baseline", baseline)
    preparation = ApplicationPreparation(Service(), {"status": "unverified"}, object())
    token = CancellationToken()
    task = asyncio.create_task(preparation.prepare(effective(), token, None, None))
    await entered.wait()
    token.cancel("stop")
    with pytest.raises(PreparationCancelled) as error:
        await task
    assert error.value.fact.duration_ms == 30.0


async def test_native_cache_cancellation_cancels_inflight_sibling(corpus_factory):
    class Runtime(RecordingRuntime):
        async def execute_attempt(self, value, signal):
            result = await super().execute_attempt(value, signal)
            if value.cache_domain == "formal":
                if "cache-warmup-0:" in value.session.id:
                    await self.started.wait()
                    result.status = "cancelled"
                else:
                    self.started.set()
                    await asyncio.Event().wait()
            return result
    runtime = Runtime()
    task = asyncio.create_task(run_prepare(corpus_factory(), {
        "source": "first_turns", "sessions": 2, "concurrency": 2}, runtime))
    await runtime.started.wait()
    done, _ = await asyncio.wait((task,), timeout=.1)
    task.cancel()
    with pytest.raises(PreparationCancelled):
        await task
    assert task in done


def test_endpoint_identity_tracks_normalized_urls_without_persisting_them():
    from dataclasses import asdict
    from perf_benchmark.app.cache_warmup import CacheWarmupSettings
    shared = CacheWarmupSettings.parse({"source": "first_turns", "sessions": 1})
    one = shared.initial_fact("http://worker:80/")
    assert one.endpoint_fingerprint == shared.initial_fact("http://worker").endpoint_fingerprint
    assert one.endpoint_fingerprint != shared.initial_fact("http://different-worker").endpoint_fingerprint
    assert "http" not in repr(asdict(one)) and "worker" not in repr(asdict(one))


async def test_token_prefix_deduplicates_actual_ids_and_preserves_formal_budget(corpus_factory):
    corpus = corpus_factory([[10, 11, 12, 13, 50], [10, 11, 12, 13, 60], [20, 21, 22, 23, 70]])
    runtime = RecordingRuntime()
    fact = await run_prepare(corpus, {"source": "token_prefix", "tokens": 4, "max_requests": 2}, runtime)
    assert [row[1]["prompt"] for row in runtime.inputs[1:]] == [[10, 11, 12, 13], [20, 21, 22, 23]]
    assert [row[2] for row in runtime.inputs] == [7, 1, 1]
    assert fact.cache_warmup.planned_requests == fact.cache_warmup.succeeded_requests == 2
    assert fact.cache_warmup.selected_sessions == 3
    assert all(session.turns[0].requested_output_tokens == 7 for session in corpus.sessions)


async def test_raw_prefix_sample_selects_only_initial_sessions_before_deduplication(corpus_factory):
    corpus = corpus_factory([[1, 2, 3], [1, 2, 4], [5, 6, 7]])
    runtime = RecordingRuntime()
    fact = await run_prepare(corpus, {"source": "token_prefix", "tokens": 2,
        "sessions": 2, "max_requests": 1, "repeats": 2, "request_limit": 2}, runtime)
    assert [row[1]["prompt"] for row in runtime.inputs[1:]] == [[1, 2], [1, 2]]
    assert fact.cache_warmup.selected_sessions == 2
    assert fact.cache_warmup.input_count == 1
    assert fact.cache_warmup.succeeded_requests == 2
    assert corpus.session_count == 3


@pytest.mark.parametrize("policy, trial, turns", [
    ({"source": "first_turns", "sessions": 3}, effective(), 1),
    ({"source": "first_turns", "sessions": 2}, effective(1), 1),
    ({"source": "first_turns", "sessions": 1}, effective(mode="agentx-replay"), 1),
    ({"source": "first_turns", "sessions": 1}, effective(mode="trace-causal"), 1),
    ({"source": "first_turns", "sessions": 1}, effective(graph=object()), 1),
    ({"source": "token_prefix", "tokens": 4, "max_requests": 1}, effective(), 1),
    ({"source": "token_prefix", "tokens": 6, "max_requests": 3}, effective(), 1),
    ({"source": "token_prefix", "tokens": 4, "max_requests": 3}, effective(), 2),
    ({"source": "token_prefix", "tokens": 4, "max_requests": 3}, effective(parameters={"min_tokens": 3}), 1),
])
async def test_preflight_failure_has_policy_and_no_service_contact(corpus_factory, policy, trial, turns):
    corpus = corpus_factory(turns=turns)
    config = executor_config()  # Any network access would fail with connection refused.
    runtime = RecordingRuntime()
    prepare = ServicePreparation({"adapter": "vllm", "exclusive": True, "cache_warmup": policy}, config)
    with pytest.raises(PreparationFailed) as error:
        await prepare.prepare(trial, CancellationToken(), corpus, Executor(config["settings"], runtime))
    assert error.value.fact.cache_warmup.status == "failed"
    assert error.value.fact.cache_warmup.attempted_requests == 0
    assert error.value.fact.cache_state == "not_sent"
    assert not runtime.inputs and not runtime.closed


@pytest.mark.parametrize("causal", [True, False])
async def test_non_generation_or_causal_input_rejected_before_network(corpus_factory, causal):
    corpus = corpus_factory(turns=2)
    if causal:
        corpus.sessions[0].turns[1].causal = object()
    else:
        corpus.sessions[0].turns[0].input_kind = "embedding"
    config, runtime = executor_config(), RecordingRuntime()
    preparation = ServicePreparation({"adapter": "vllm", "exclusive": True,
        "cache_warmup": {"source": "first_turns", "sessions": 1}}, config)
    with pytest.raises(PreparationFailed) as error:
        await preparation.prepare(effective(), CancellationToken(), corpus,
                                  Executor(config["settings"], runtime))
    assert error.value.fact.failure_reason == "cache_warmup_preflight_failed"
    assert error.value.fact.cache_warmup.attempted_requests == 0
    assert runtime.inputs == runtime.closed == []


@pytest.mark.parametrize("fail_at, status, successes", [(1, "not_started", 0), (3, "failed", 1)])
async def test_partial_failure_preserves_counts_even_when_runtime_close_fails(corpus_factory, fail_at, status, successes):
    runtime = RecordingRuntime(fail_at=fail_at, close_error=True)
    with pytest.raises(PreparationFailed) as error:
        await run_prepare(corpus_factory(), {"source": "first_turns", "sessions": 2}, runtime)
    assert error.value.fact.cache_warmup.status == status
    assert error.value.fact.cache_warmup.succeeded_requests == successes
    assert "503" in error.value.fact.failure_reason
    assert "PRIVATE" not in repr(error.value.fact)
    assert runtime.closed.count("runtime") == 1


async def test_first_turn_protocol_errors_are_checked_before_any_network(corpus_factory):
    corpus = corpus_factory()
    corpus.sessions[1].turns[0].requested_output_tokens = 0
    contacted = []
    async def models(request):
        contacted.append(request.path)
        return web.json_response({"data": [{"id": "mock"}]})
    app = web.Application()
    app.router.add_get("/v1/models", models)
    async with TestServer(app) as server:
        config = executor_config(str(server.make_url("")).rstrip("/"))
        preparation = ServicePreparation({"adapter": "vllm", "exclusive": True,
            "cache_warmup": {"source": "first_turns", "sessions": 2}}, config,
            observe_prefix_cache=False)
        with pytest.raises(PreparationFailed) as error:
            await preparation.prepare(effective(), CancellationToken(), corpus,
                                      OpenAICompletionsExecutor(validate(config["settings"])))
    assert contacted == []
    assert error.value.fact.failure_reason == "cache_warmup_preflight_failed"
    assert error.value.fact.cache_warmup.status == "failed"
    assert error.value.fact.cache_warmup.attempted_requests == 0


async def test_private_cleanup_error_is_not_in_logged_exception_chain(corpus_factory):
    import traceback
    with pytest.raises(PreparationFailed) as error:
        await run_prepare(corpus_factory(), {"source": "first_turns", "sessions": 1},
                          RecordingRuntime(close_error=True))
    assert "PRIVATE" not in "".join(traceback.format_exception(error.value))
    assert error.value.fact.cleanup_failure_reason == "runtime_close_failed"


@pytest.mark.parametrize("stage, fail_at", [("release", None), ("release", 3), ("session", None)])
async def test_cache_cleanup_failures_keep_primary_error_and_completed_counts(corpus_factory, stage, fail_at):
    class Runtime(RecordingRuntime):
        async def release(self, value):
            await super().release(value)
            if stage == "release" and len(self.inputs) == 3:
                async def settle():
                    await asyncio.sleep(0)
                    raise RuntimeError("PRIVATE settlement error")
                return settle()
        async def close_session(self, identity):
            await super().close_session(identity)
            if stage == "session" and len(self.inputs) == 3:
                raise RuntimeError("PRIVATE session error")
    runtime = Runtime(fail_at=fail_at)
    with pytest.raises(PreparationFailed) as error:
        await run_prepare(corpus_factory(), {"source": "first_turns", "sessions": 2}, runtime)
    fact = error.value.fact
    assert fact.cache_warmup.status == "failed"
    assert fact.cache_warmup.attempted_requests == 2
    assert fact.cache_warmup.succeeded_requests == (1 if fail_at else 2)
    assert fact.cleanup_failure_reason == ("release_failed" if stage == "release" else "session_close_failed")
    if fail_at:
        assert "503" in fact.failure_reason
    assert "PRIVATE" not in repr(fact)
    assert runtime.closed.count("release") == runtime.closed.count("session") == 5
    assert runtime.closed.count("runtime") == 1


async def test_cancel_waits_for_cache_release_settlement_before_runtime_close(corpus_factory):
    settling, allow_release = asyncio.Event(), asyncio.Event()
    class Runtime(RecordingRuntime):
        async def release(self, value):
            await super().release(value)
            if len(self.inputs) == 2:
                async def settle():
                    settling.set()
                    await allow_release.wait()
                    self.closed.append("settled")
                return settle()
    runtime, token = Runtime(), CancellationToken()
    task = asyncio.create_task(run_prepare(corpus_factory(), {"source": "first_turns", "sessions": 1},
                                           runtime, cancellation=token))
    try:
        await asyncio.wait_for(settling.wait(), 2)
        token.cancel("user_cancelled")
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert not task.done() and "runtime" not in runtime.closed
        allow_release.set()
        with pytest.raises(PreparationCancelled) as error:
            await asyncio.wait_for(task, 2)
        assert error.value.fact.cache_warmup.status == "cancelled"
        assert error.value.fact.cache_warmup.succeeded_requests == 1
        assert runtime.closed.index("settled") < runtime.closed.index("runtime")
        assert runtime.closed.count("release") == 3
        assert runtime.closed.count("runtime") == 1
    finally:
        allow_release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_cache_cancellation_releases_resources_and_preserves_partial_counts(corpus_factory):
    runtime = RecordingRuntime(block_at=3)
    token = CancellationToken()
    task = asyncio.create_task(run_prepare(corpus_factory(), {"source": "first_turns", "sessions": 2},
                                           runtime, cancellation=token))
    try:
        await asyncio.wait_for(runtime.started.wait(), 5)
        token.cancel("user_cancelled")
        with pytest.raises(PreparationCancelled) as error:
            await asyncio.wait_for(task, 5)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert error.value.fact.cache_warmup.status == "cancelled"
    assert error.value.fact.cache_warmup.succeeded_requests == 1
    assert error.value.fact.cache_warmup.attempted_requests == 2
    assert runtime.closed.count("release") == 5
    assert runtime.closed.count("runtime") == 1


async def test_direct_cancel_during_baseline_keeps_completed_cache_fact(monkeypatch):
    import perf_benchmark.app.preparation as module
    from perf_benchmark.pipeline.contracts.preparation import PreparationFact, CacheWarmupFact
    from perf_benchmark.integrations.prefix_cache_observation import PrefixCacheSettings
    ready = asyncio.Event()
    async def scrape(*_args):
        ready.set()
        await asyncio.Event().wait()
    monkeypatch.setattr(module, "capture_target_baseline", scrape)
    class Service:
        async def prepare(self, *_args):
            return PreparationFact("vllm", 1, 1, "salt_sent_backend_unverified",
                cache_warmup=CacheWarmupFact("completed", "first_turns", 2, 2, 2, 2))
    preparation = module.ApplicationPreparation(Service(), {"status": "unverified"},
        PrefixCacheSettings.parse({"targets": [{"name": "a", "url": "http://localhost/metrics"}]}))
    task = asyncio.create_task(preparation.prepare(effective(), CancellationToken(), None, None))
    try:
        await asyncio.wait_for(ready.wait(), 2)
        task.cancel()
        with pytest.raises(PreparationCancelled) as error:
            await task
        assert error.value.fact.cache_warmup.succeeded_requests == 2
        assert error.value.fact.cache_warmup.status == "completed"
        assert preparation._observed_trial is None
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        preparation.close()


async def test_prefix_planning_keeps_loop_responsive_and_joins_worker_on_cancel(corpus_factory):
    from threading import Event
    from perf_benchmark.app.cache_warmup import CacheWarmupSettings, build_plan
    entered, release, finished = Event(), Event(), Event()
    corpus = corpus_factory([[10, 11, 12, 13, 14]])
    executor = Executor(executor_config()["settings"], RecordingRuntime())
    original = executor.build_cache_prefix
    def blocking_prefix(*args):
        entered.set()
        try:
            release.wait(2)
            return original(*args)
        finally:
            finished.set()
    executor.build_cache_prefix = blocking_prefix
    task = asyncio.create_task(build_plan(CacheWarmupSettings.parse(
        {"source": "token_prefix", "tokens": 4, "max_requests": 1}), effective(),
        CancellationToken(), corpus, executor))
    try:
        assert await asyncio.wait_for(asyncio.to_thread(entered.wait, 1), 1.5)
        assert not task.done() and not finished.is_set()
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()  # Cancellation must not close storage owned by the running worker.
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert finished.is_set()
    finally:
        release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
