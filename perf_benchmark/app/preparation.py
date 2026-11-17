"""Application-owned, result-free service preparation before each Trial."""
import asyncio
from copy import deepcopy
from dataclasses import dataclass, field, replace
from itertools import chain
from pathlib import Path
from time import perf_counter_ns

import aiohttp

from perf_benchmark.core.models import Trial, freeze_snapshot, thaw_snapshot
from perf_benchmark.core.profiles import Continuation, GENERATION_KEYS
from perf_benchmark.core.validation import positive_int, positive_number
from perf_benchmark.pipeline.context import ExecutorContext
from perf_benchmark.integrations.prefix_cache_observation import (
    PrefixCacheSettings,
    capture_baseline,
    capture_target_baseline,
    discard_prefix_cache,
)
from perf_benchmark.pipeline.contracts.executor import AttemptInput, AttemptPlan
from perf_benchmark.pipeline.contracts.preparation import CacheWarmupFact, PreparationFact, PreparationUsage
from perf_benchmark.pipeline.preparation.streaming import DatasetExhausted
from perf_benchmark.runtime.attempt import AttemptSignal
from perf_benchmark.pipeline.resources import finish_task
from perf_benchmark.app.cache_warmup import CacheWarmupSettings, build_plan


@dataclass
class _Progress:
    adapter: str
    mode: str
    count: int
    cache: CacheWarmupFact | None = None
    attempted: int = 0
    completed: int = 0
    phase: str = "planning"
    cleanup_errors: list[str] = field(default_factory=list)
    started_ns: int = field(default_factory=perf_counter_ns)
    planning_duration_ms: float | None = None
    service_duration_ms: float | None = None
    cleanup_duration_ms: float | None = None
    service_usage: PreparationUsage = field(default_factory=PreparationUsage)
    covered: dict[int, set[int]] = field(default_factory=dict)
    dispatch_error: BaseException | None = None
    dispatch_stopped: asyncio.Event = field(default_factory=asyncio.Event)

    def fact(self, reason=None):
        state = (f"{self.mode}_attempted_backend_unverified" if reason else
                 f"{self.mode}_sent_backend_unverified") if self.attempted else "not_sent"
        return PreparationFact(self.adapter, self.count, self.completed, state,
            failure_reason=reason, cache_warmup=self.cache,
            cleanup_failure_reason=",".join(self.cleanup_errors) or None,
            attempted_requests=self.attempted, duration_ms=(perf_counter_ns() - self.started_ns) / 1e6,
            planning_duration_ms=self.planning_duration_ms, service_duration_ms=self.service_duration_ms,
            cleanup_duration_ms=self.cleanup_duration_ms, service_usage=self.service_usage)

    def cache_request(self, destination, input_index, *, succeeded=False):
        targets = list(self.cache.destinations)
        target = targets[destination]
        if succeeded:
            covered = self.covered.setdefault(destination, set())
            covered.add(input_index)
            targets[destination] = replace(target, succeeded_requests=target.succeeded_requests + 1,
                covered_inputs=len(covered))
            self.cache = replace(self.cache, succeeded_requests=self.cache.succeeded_requests + 1,
                                 destinations=tuple(targets))
        else:
            targets[destination] = replace(target, attempted_requests=target.attempted_requests + 1)
            self.cache = replace(self.cache, attempted_requests=self.cache.attempted_requests + 1,
                                 destinations=tuple(targets))

    def stop_dispatch(self, error):
        self.dispatch_error = self.dispatch_error or error
        self.dispatch_stopped.set()

    def failure(self, cancelled, reason):
        if cancelled and reason is None:
            reason = "cancelled"
        if self.cache is not None and self.phase in {"planning", "cache"}:
            self.cache = replace(self.cache, status="cancelled" if cancelled else "failed",
                                 failure_reason=reason)
        return self.fact(reason)


def _usage(previous, usage):
    changes = {}
    for field_name, key in (("input", "prompt_tokens"), ("output", "completion_tokens")):
        value = usage.get(key)
        if type(value) is int and value >= 0:
            tokens, observed = field_name + "_tokens", field_name + "_observed_requests"
            changes[tokens] = (getattr(previous, tokens) or 0) + value
            changes[observed] = getattr(previous, observed) + 1
    return replace(previous, **changes)


async def _settle(awaitable, progress, stage, error=None):
    """Join owned cleanup and preserve the first request error without leaking details."""
    try:
        await finish_task(asyncio.create_task(awaitable))
    except BaseException as exc:
        if not isinstance(exc, asyncio.CancelledError):
            progress.cleanup_errors.append(stage)
        return error or exc
    return error


class PreparationFailed(RuntimeError):
    def __init__(self, fact: PreparationFact):
        self.fact = fact
        super().__init__(fact.failure_reason)


class PreparationCancelled(asyncio.CancelledError):
    def __init__(self, fact: PreparationFact):
        self.fact = fact
        super().__init__(fact.failure_reason)


class ServicePreparation:
    def __init__(self, settings, executor, *, observe_prefix_cache=True, base_dir=None, seed=0):
        if set(settings) - {"adapter", "exclusive", "warmup_requests", "timeout_seconds", "cache_warmup"}:
            raise ValueError("unknown service preparation setting")
        if settings.get("adapter") not in {"vllm", "sglang"} or settings.get("exclusive") is not True:
            raise ValueError("service preparation requires adapter vllm/sglang and exclusive=true")
        count = settings.get("warmup_requests", 1)
        if not (type(count) is int and count == 0 and "cache_warmup" in settings):
            positive_int(count, "warmup_requests")
        positive_number(settings.get("timeout_seconds", 60), "preparation timeout_seconds")
        if executor["settings"].get("cache_isolation") not in {"salt", "first_turn_prefix"}:
            raise ValueError("service preparation requires executor.settings.cache_isolation=salt or first_turn_prefix")
        self.cache_settings = CacheWarmupSettings.parse(settings["cache_warmup"]) if "cache_warmup" in settings else None
        self.chat_prefix = False
        if self.cache_settings is not None:
            if settings["adapter"] != "vllm" or executor["settings"].get("cache_isolation") != "salt":
                raise ValueError("cache_warmup requires vllm, exclusive=true and cache_isolation=salt")
            if executor["plugin"] not in {"openai-chat", "openai-completions", "openai-responses"}:
                raise ValueError("cache_warmup requires a generation Executor")
            if self.cache_settings.source == "token_prefix":
                if executor["plugin"] not in {"openai-chat", "openai-completions"}:
                    raise ValueError("token_prefix requires openai-chat or openai-completions")
                self.chat_prefix = executor["plugin"] == "openai-chat"
                sessions = self.cache_settings.sessions
                if self.chat_prefix:
                    if sessions is None or sessions < 2:
                        raise ValueError("Chat token_prefix requires at least two sessions")
                    if len(executor["settings"].get("api_keys", ())) > 1:
                        raise ValueError("Chat token_prefix requires at most one configured API key")
                elif sessions is not None:
                    raise ValueError("token_prefix sessions is supported only for openai-chat")
        self.settings, self.executor = freeze_snapshot(settings), freeze_snapshot(executor)
        self.observe_prefix_cache = observe_prefix_cache
        self.base_dir, self.seed = Path(base_dir or ".").resolve(), seed

    async def prepare(self, trial, cancellation, corpus, executor):
        progress = _Progress(self.settings["adapter"], self.executor["settings"]["cache_isolation"],
                             self.settings.get("warmup_requests", 1),
                             self.cache_settings.initial_fact(self.executor["settings"]["base_url"])
                             if self.cache_settings else None)
        work = asyncio.create_task(self._prepare(trial, cancellation, corpus, executor, progress))
        stopped = asyncio.create_task(cancellation.wait())
        try:
            caller_cancelled = False
            try:
                await asyncio.wait((work, stopped), return_when=asyncio.FIRST_COMPLETED)
            except asyncio.CancelledError:
                caller_cancelled = True
            if caller_cancelled or cancellation.is_cancelled():
                work.cancel()
                try:
                    await finish_task(work)
                except PreparationCancelled:
                    raise
                except asyncio.CancelledError:
                    pass
                raise PreparationCancelled(progress.failure(True, cancellation.reason))
            return await work
        finally:
            work.cancel()
            stopped.cancel()
            await asyncio.gather(work, stopped, return_exceptions=True)

    async def _prepare(self, trial, cancellation, corpus, executor, progress):
        settings, target = thaw_snapshot(self.settings), thaw_snapshot(self.executor)["settings"]
        runtime = None
        runtimes = []
        cache_runtimes = []
        cache_plan = None
        cache_corpus = None
        base = headers = None
        error = None
        service_started = cache_started = None
        try:
            async with asyncio.timeout(settings.get("timeout_seconds", 60)):
                if self.cache_settings is not None:
                    if self.cache_settings.source == "dataset":
                        from perf_benchmark.app.cache_warmup_dataset import prepare_dataset
                        cache_corpus = await prepare_dataset(self.cache_settings.dataset, self.base_dir,
                                                             cancellation, self.seed)
                    if self.chat_prefix:
                        async with executor.cache_prefix_renderer(trial.executor_trial(),
                                                                  self.cache_settings.tokens) as render:
                            cache_plan = await build_plan(self.cache_settings, trial, cancellation, corpus,
                                                          executor, render_chat=render)
                    else:
                        cache_plan = await build_plan(self.cache_settings, trial, cancellation,
                                                      cache_corpus or corpus, executor)
                    progress.cache = replace(cache_plan.fact, routing_fingerprint=progress.cache.routing_fingerprint)
                    runtime = await executor.create_runtime(trial.executor_trial(), ExecutorContext(cancellation))
                    runtimes.append(runtime)
                    await runtime.prepare()
                    if self.chat_prefix or self.cache_settings.destinations:
                        create = executor.create_cache_prefix_runtime if self.chat_prefix else executor.create_runtime
                        for destination in self.cache_settings.destinations or (None,):
                            routed_trial = replace(trial.executor_trial(),
                                preparation_base_url=destination.base_url if destination else None)
                            routed = await create(routed_trial, ExecutorContext(cancellation))
                            runtimes.append(routed)
                            await routed.prepare()
                            cache_runtimes.append(routed)
                    else:
                        cache_runtimes.append(runtime)
                    for routed in cache_runtimes:
                        await self._run_sessions(routed, cache_plan.sessions, cache_plan.payloads,
                                                 cancellation, progress, "formal", execute=False)
                progress.planning_duration_ms = (perf_counter_ns() - progress.started_ns) / 1e6
                progress.phase = "service"
                service_started = perf_counter_ns()
                sessions = corpus.warmup_sessions(Trial(id=trial.id), progress.count) if progress.count else ()
                first = next(sessions) if progress.count else None  # Validate capacity before contacting the service.
                base = target["base_url"].rstrip("/")
                headers = executor.request_headers(target)
                timeout = aiohttp.ClientTimeout(total=settings.get("timeout_seconds", 60))
                async with aiohttp.ClientSession(headers=headers, timeout=timeout,
                    connector=aiohttp.TCPConnector(ssl=target.get("verify_ssl", False))) as client:
                    bases = [base] + ([item.base_url for item in self.cache_settings.destinations]
                                      if self.cache_settings else [])
                    for service_base in dict.fromkeys(bases):
                        async with client.get(service_base + "/v1/models", allow_redirects=False) as response:
                            if response.status != 200:
                                raise ValueError("model readiness failed")
                            models = await response.json()
                            if target["model"] not in {model.get("id") for model in models.get("data", [])}:
                                raise ValueError("configured model was not reported by service")
                if runtime is None:
                    runtime = await executor.create_runtime(trial.executor_trial(), ExecutorContext(cancellation))
                    runtimes.append(runtime)
                    await runtime.prepare()
                if progress.count:
                    await self._run_sessions(runtime, chain((first,), sessions), corpus.payloads,
                                             cancellation, progress, "service_warmup")
                progress.service_duration_ms = (perf_counter_ns() - service_started) / 1e6
                if cache_plan is not None:
                    progress.phase = "cache"
                    cache_started = perf_counter_ns()
                    await self._run_cache(cache_runtimes, cache_plan, cancellation, progress)
                    progress.cache = replace(progress.cache, status="completed")
        except BaseException as exc:
            error = exc
        finally:
            ended = perf_counter_ns()
            if cache_started is not None:
                progress.cache = replace(progress.cache, duration_ms=(ended - cache_started) / 1e6,
                                         completed_ns=ended)
            elif service_started is not None and progress.service_duration_ms is None:
                progress.service_duration_ms = (ended - service_started) / 1e6
            if progress.planning_duration_ms is None:
                progress.planning_duration_ms = (ended - progress.started_ns) / 1e6
            for owned_runtime in reversed(runtimes):
                error = await _settle(owned_runtime.close(), progress, "runtime_close_failed", error)
            if cache_plan is not None:
                try:
                    cache_plan.close()
                except BaseException as exc:
                    progress.cleanup_errors.append("cache_payload_close_failed")
                    error = error or exc
            if cache_corpus is not None:
                try:
                    cache_corpus.payloads.close()
                except BaseException as exc:
                    progress.cleanup_errors.append("cache_dataset_close_failed")
                    error = error or exc
            progress.cleanup_duration_ms = (perf_counter_ns() - ended) / 1e6
        if error is not None:
            if isinstance(error, asyncio.CancelledError):
                raise PreparationCancelled(progress.failure(True, cancellation.reason)) from None
            reason = str(error) if isinstance(error, DatasetExhausted) or (
                isinstance(error, ValueError) and str(error).startswith(
                    ("warmup request ", "cache warmup request ", "Chat prefix warmup: "))
            ) else ("cache_warmup_preflight_failed" if progress.phase == "planning" else
                    f"{type(error).__name__}: preparation failed after {progress.completed} requests")
            raise PreparationFailed(progress.failure(False, reason)) from None
        progress.phase = "baseline"
        # Without explicit targets, observe the exclusive vLLM service after warmup.
        if self.observe_prefix_cache and settings.get("adapter") == "vllm":
            try:
                await capture_baseline(
                    trial.id, base, headers,
                    settings.get("timeout_seconds", 60), bool(target.get("verify_ssl", False)),
                )
            except asyncio.CancelledError:
                raise PreparationCancelled(progress.failure(True, cancellation.reason)) from None
        return progress.fact()

    async def _run_cache(self, runtimes, plan, cancellation, progress):
        jobs = iter((repeat, index, destination) for repeat in range(self.cache_settings.repeats)
                    for index in range(len(plan.sessions)) for destination in range(len(runtimes)))
        async def worker():
            try:
                for repeat, index, destination in jobs:
                    if progress.dispatch_stopped.is_set():
                        return
                    session = deepcopy(plan.sessions[index])
                    session.id += f":{repeat}:{destination}"
                    session.turns[0].id = session.id + ":turn-0"
                    session.link()
                    await self._run_sessions(runtimes[destination], (session,), plan.payloads,
                        cancellation, progress, "formal", destination=destination, input_index=index)
            except BaseException as exc:
                progress.stop_dispatch(exc)
                raise

        workers = [asyncio.create_task(worker()) for _ in range(min(
            self.cache_settings.concurrency, progress.cache.planned_requests))]
        joined = asyncio.create_task(_join_workers(workers))
        stopped = asyncio.create_task(progress.dispatch_stopped.wait())
        try:
            await asyncio.wait((joined, stopped), return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in workers:
                if not task.done():
                    task.cancel()
            stopped.cancel()
            await finish_task(joined)
            await asyncio.gather(stopped, return_exceptions=True)
        if progress.dispatch_error is not None:
            raise progress.dispatch_error

    async def _run_sessions(self, runtime, sessions, payloads, cancellation, progress, domain, *, execute=True,
                            destination=0, input_index=0):
        for session in sessions:
            history, session_error = {}, None
            try:
                for turn in session.turns:
                    if cancellation.is_cancelled():
                        raise asyncio.CancelledError(cancellation.reason)
                    if execute:
                        turn.start()
                    prepared = await runtime.prepare_attempt(AttemptInput.capture(
                        session, turn, history, attempt=1, payloads=payloads, cache_domain=domain))
                    if not execute:
                        error = await _settle(self._release(runtime, prepared), progress, "release_failed")
                        if error is not None:
                            raise error
                        continue
                    error = None
                    try:
                        if domain == "formal":
                            progress.cache_request(destination, input_index)
                        else:
                            progress.attempted += 1
                        result = await runtime.execute_attempt(prepared, AttemptSignal(AttemptPlan()))
                        if domain == "formal":
                            progress.cache = replace(progress.cache, usage=_usage(progress.cache.usage, result.usage))
                        else:
                            progress.service_usage = _usage(progress.service_usage, result.usage)
                        if result.status == "cancelled":
                            raise asyncio.CancelledError(cancellation.reason)
                        if result.status != "succeeded" or not result.continuation_valid:
                            label = "cache warmup" if domain == "formal" else "warmup"
                            count = progress.cache.attempted_requests if domain == "formal" else progress.attempted
                            reason = f"HTTP {result.request.http_status}" if result.request.http_status is not None else result.status
                            raise ValueError(f"{label} request {count} failed: {reason}")
                        turn.succeed()
                        if domain == "formal":
                            progress.cache_request(destination, input_index, succeeded=True)
                        else:
                            progress.completed += 1
                            if result.continuation_payload is not None:
                                history[turn.id] = Continuation(result.continuation_payload, result.continuation_profile)
                    except BaseException as exc:
                        error = exc
                        if domain == "formal":
                            progress.stop_dispatch(exc)
                    finally:
                        error = await _settle(self._release(runtime, prepared), progress, "release_failed", error)
                    if error is not None:
                        raise error
            except BaseException as exc:
                session_error = exc
                if execute and domain == "formal":
                    progress.stop_dispatch(exc)
            finally:
                history.clear()
                session_error = await _settle(runtime.close_session(session.id), progress, "session_close_failed", session_error)
            if session_error is not None:
                raise session_error

    @staticmethod
    async def _release(runtime, prepared):
        settlement = await runtime.release(prepared)
        if settlement is not None:
            await settlement


async def _join_workers(workers):
    await asyncio.gather(*workers, return_exceptions=True)


class ApplicationPreparation:
    """Associate imported quality with effective generation settings, then prepare service."""
    def __init__(self, service, quality, prefix_cache: PrefixCacheSettings | None = None):
        self.service, self.quality = service, freeze_snapshot(quality)
        self.prefix_cache = prefix_cache
        self._observed_trial: str | None = None

    def close(self) -> None:
        if self._observed_trial is not None:
            discard_prefix_cache(self._observed_trial)
            self._observed_trial = None

    async def prepare(self, trial, cancellation, corpus, executor):
        self.close()
        started = perf_counter_ns()
        if self.service is not None or self.prefix_cache is not None:
            self._observed_trial = trial.id
        quality = thaw_snapshot(self.quality)
        assert isinstance(quality, dict)
        status = quality["status"]
        if status in {"pass", "fail"}:
            expected = quality.get("identity", {}).get("generation", {})
            if any(key not in GENERATION_KEYS or expected.get(key) != value for key, value in trial.request_parameters.items()):
                status = "unverified"
        try:
            fact = (await self.service.prepare(trial, cancellation, corpus, executor) if self.service is not None
                    else PreparationFact("none", 0, 0, "unknown"))
        except PreparationFailed as exc:
            exc.fact = replace(exc.fact, quality_status=status, duration_ms=(perf_counter_ns() - started) / 1e6)
            raise
        except PreparationCancelled as exc:
            exc.fact = replace(exc.fact, quality_status=status, duration_ms=(perf_counter_ns() - started) / 1e6)
            raise
        fact = replace(fact, quality_status=status)
        if self.prefix_cache is not None:
            try:
                await self._observe_prefix_cache(trial.id, cancellation, fact)
            except PreparationCancelled as exc:
                exc.fact = replace(exc.fact, duration_ms=(perf_counter_ns() - started) / 1e6)
                raise
        return replace(fact, duration_ms=(perf_counter_ns() - started) / 1e6)

    async def _observe_prefix_cache(self, trial_id, cancellation, fact):
        scrape = asyncio.create_task(capture_target_baseline(trial_id, self.prefix_cache))
        stopped = asyncio.create_task(cancellation.wait())
        try:
            await asyncio.wait((scrape, stopped), return_when=asyncio.FIRST_COMPLETED)
            if cancellation.is_cancelled():
                self.close()
                raise PreparationCancelled(replace(fact, failure_reason=cancellation.reason or "cancelled"))
            await scrape
        except asyncio.CancelledError:
            self.close()
            raise PreparationCancelled(replace(fact, failure_reason=cancellation.reason or "cancelled")) from None
        finally:
            scrape.cancel()
            stopped.cancel()
            await asyncio.gather(scrape, stopped, return_exceptions=True)
