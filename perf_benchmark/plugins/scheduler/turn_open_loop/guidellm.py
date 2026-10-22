"""Graph prefetch and GuideLLM-style trial selection over the shared load plan."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Mapping
from dataclasses import dataclass, replace
from itertools import chain
import math
from typing import Protocol, runtime_checkable

from perf_benchmark.core.validation import positive_int
from perf_benchmark.pipeline.contracts.facts import LoadProfile


@runtime_checkable
class InfiniteDataset(Protocol):
    """Iterable that can report whether iteration ends."""

    def is_infinite(self) -> bool:
        """Return True when iteration does not stop on its own."""


@dataclass(frozen=True, slots=True)
class RequestGraph:
    """One conversation graph. ``nodes`` are request nodes, not token counts."""

    nodes: tuple


class SyntheticRequestDataset:
    """Looping synthetic source. Infinite unless ``samples`` is positive.

    Matches the GuideLLM synthetic guard at ``a50aefb994``: ``prefetch=all`` must
    fail before any yield, and ``prefetch=start`` must not walk the iterator to
    the end.
    """

    def __init__(self, samples: int = 0, nodes_per_graph: int = 1) -> None:
        if isinstance(samples, bool) or not isinstance(samples, int) or samples < 0:
            raise ValueError("samples must be a non-negative integer")
        if isinstance(nodes_per_graph, bool) or not isinstance(nodes_per_graph, int) or nodes_per_graph < 1:
            raise ValueError("nodes_per_graph must be a positive integer")
        self.samples = samples
        self.nodes_per_graph = nodes_per_graph
        self.pulled = 0

    def is_infinite(self) -> bool:
        return self.samples <= 0

    def __iter__(self) -> Iterator[RequestGraph]:
        produced = 0
        while self.samples <= 0 or produced < self.samples:
            self.pulled += 1
            produced += 1
            yield RequestGraph(tuple(range(self.nodes_per_graph)))


def normalize_prefetch(value: object) -> int | str:
    """Return ``0``, a positive count, ``"all"``, or ``"start"``."""
    if value is None or value in {0, "0", "none"}:
        return 0
    if value in {"all", "start"}:
        return value
    if value in {-1, -1.0, "-1"}:
        return "all"
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("prefetch must be 0, a positive integer, all, -1, or start")
    return value


def prefetch_count(prefetch: object, *, startup_limit: int | None) -> int | str:
    """Resolve ``start`` to the strategy startup concurrency, or 0 when unknown."""
    if prefetch == "all":
        return "all"
    if prefetch == "start":
        return startup_limit or 0
    if prefetch is None:
        return 0
    if isinstance(prefetch, bool) or not isinstance(prefetch, int) or prefetch < 0:
        raise ValueError("prefetch count must be a non-negative integer or 'all'")
    return prefetch


def _infinite_prefetch_error() -> None:
    raise ValueError(
        "Cannot prefetch all requests from an infinite dataset. "
        "Set a positive sample cap or choose a finite dataset."
    )


def _reject_infinite(requests: object) -> None:
    if isinstance(requests, InfiniteDataset) and requests.is_infinite():
        _infinite_prefetch_error()


def prefetch_requests(requests, count: int | str):
    """Buffer request graphs until ``count`` request nodes are loaded.

    A graph that crosses ``count`` stays whole. ``0`` returns ``requests``
    unchanged. ``"all"`` and ``-1`` load every graph from a finite dataset.
    """
    if count in {"all", -1}:
        _reject_infinite(requests)
        return list(requests)
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise ValueError("prefetch count must be a non-negative integer or 'all'")
    if count == 0:
        return requests

    iterator = iter(requests)
    buffered = []
    fetched = 0
    while fetched < count:
        try:
            graph = next(iterator)
        except StopIteration:
            break
        buffered.append(graph)
        fetched += len(graph.nodes)
    return chain(buffered, iterator)


def _graph_id(session) -> str | None:
    if not session.turns or session.turns[0].causal is None:
        return None
    return session.turns[0].causal.graph_id


def _node_count(sessions) -> int:
    return sum(max(len(session.turns), 1) for session in sessions)


class _Lookahead:
    def __init__(self, iterator) -> None:
        self.iterator = iterator
        self.pending = None

    async def pull(self):
        if self.pending is not None:
            item, self.pending = self.pending, None
            return item
        try:
            return await anext(self.iterator)
        except StopAsyncIteration:
            return None


async def _read_graph(source: _Lookahead):
    first = await source.pull()
    if first is None:
        return None
    graph = [first]
    identity = _graph_id(first)
    if identity is None:
        return graph
    while True:
        nxt = await source.pull()
        if nxt is None or _graph_id(nxt) != identity:
            if nxt is not None:
                source.pending = nxt
            return graph
        graph.append(nxt)


async def _replay(sessions):
    for session in sessions:
        yield session


async def _continue(buffered, source: _Lookahead):
    for session in buffered:
        yield session
    if source.pending is not None:
        pending, source.pending = source.pending, None
        yield pending
    async for session in source.iterator:
        yield session


async def prefetch_sessions(sessions: AsyncIterator, count: int | str) -> AsyncIterator:
    """Async form of :func:`prefetch_requests` over Session graphs.

    Each Session is one graph; consecutive Sessions that share a causal
    ``graph_id`` stay in that graph. ``0`` returns ``sessions`` unchanged.
    """
    if count in {"all", -1}:
        _reject_infinite(sessions)
        return _replay([session async for session in sessions])
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise ValueError("prefetch count must be a non-negative integer or 'all'")
    if count == 0:
        return sessions

    source = _Lookahead(sessions.__aiter__())
    buffered = []
    fetched = 0
    while fetched < count:
        graph = await _read_graph(source)
        if graph is None:
            break
        buffered.extend(graph)
        fetched += _node_count(graph)
    return _continue(buffered, source)


@dataclass(frozen=True, slots=True)
class SweepStrategy:
    """One step; load timing belongs to the common Trial plan."""

    type_: str
    rate: float | None = None
    max_concurrency: int | None = None
    random_seed: int | None = None


class _Stat:
    def __init__(self, mean: float) -> None:
        self.mean = mean


class _Cohort:
    def __init__(self, mean: float) -> None:
        self.successful = _Stat(mean)
        self.total = _Stat(mean)


class SweepBenchmark:
    def __init__(self, throughput: float, concurrency: float | None = None, latency: float = 1.0) -> None:
        self.request_throughput = _Cohort(throughput)
        self.request_concurrency = _Cohort(throughput if concurrency is None else concurrency)
        self.request_latency = _Cohort(latency)


def _linspace(start: float, stop: float, count: int) -> list[float]:
    if count <= 1:
        return [float(stop)]
    span = float(stop) - float(start)
    return [float(start) + span * index / (count - 1) for index in range(count)]


class GuidellmSweepProfile:
    """Synchronous, throughput, then interpolated constant or Poisson steps."""

    def __init__(self, sweep_size: int, strategy_type: str,
                 max_concurrency: int | None, random_seed: int) -> None:
        self.sweep_size = sweep_size
        self.strategy_type = strategy_type
        self.max_concurrency = max_concurrency
        self.random_seed = random_seed
        self.synchronous_rate = -1.0
        self.throughput_rate = -1.0
        self.measured_rates: list[float] = []
        self.completed: list[SweepStrategy] = []

    def next_strategy(self, prev: SweepStrategy | None, prev_benchmark: SweepBenchmark | None) -> SweepStrategy | None:
        if prev is None:
            return SweepStrategy("synchronous")
        if prev.type_ == "synchronous":
            assert prev_benchmark is not None
            self.synchronous_rate = prev_benchmark.request_throughput.successful.mean
            return SweepStrategy(
                "throughput", max_concurrency=self.max_concurrency,
            )
        if prev.type_ == "throughput":
            assert prev_benchmark is not None
            self.throughput_rate = prev_benchmark.request_throughput.successful.mean
            if self.synchronous_rate <= 0 and self.throughput_rate <= 0:
                raise RuntimeError("Invalid rates in sweep; aborting. Were there any successful requests?")
            self.measured_rates = _linspace(
                self.synchronous_rate, self.throughput_rate, self.sweep_size - 1,
            )[1:]
        next_index = len(self.completed) - 2
        next_rate = self.measured_rates[next_index] if 0 <= next_index < len(self.measured_rates) else None
        if next_rate is None or next_rate <= 0:
            return None
        if self.strategy_type == "constant":
            return SweepStrategy(
                "constant", rate=next_rate, max_concurrency=self.max_concurrency,
            )
        if self.strategy_type == "poisson":
            return SweepStrategy(
                "poisson", rate=next_rate, max_concurrency=self.max_concurrency, random_seed=self.random_seed,
            )
        raise ValueError(f"Invalid strategy type: {self.strategy_type}")

    def strategies(self):
        prev: SweepStrategy | None = None
        benchmark: SweepBenchmark | None = None
        while (step := self.next_strategy(prev, benchmark)) is not None:
            benchmark = yield step
            prev = step
            self.completed.append(step)


def parse_guidellm_sweep(sweep: Mapping[str, object]) -> dict:
    allowed = {"kind", "sweep_size", "strategy_type", "max_concurrency"}
    if not isinstance(sweep, dict) or set(sweep) - allowed or {"sweep_size", "strategy_type"} - set(sweep):
        raise ValueError("guidellm sweep requires sweep_size and strategy_type")
    if sweep.get("kind") not in {None, "guidellm"}:
        raise ValueError("guidellm sweep kind must be guidellm")
    size = positive_int(sweep["sweep_size"], "sweep_size")
    if size < 2:
        raise ValueError("sweep_size must be at least 2")
    strategy = sweep["strategy_type"]
    if strategy not in {"constant", "poisson"}:
        raise ValueError("strategy_type must be constant or poisson")
    concurrency = sweep.get("max_concurrency")
    if concurrency is not None:
        concurrency = positive_int(concurrency, "max_concurrency")
    return {
        "kind": "guidellm",
        "sweep_size": size,
        "strategy_type": strategy,
        "max_concurrency": concurrency,
    }


def settings_for_step(base: Mapping[str, object], step: SweepStrategy) -> dict:
    settings = {key: value for key, value in dict(base).items() if key != "sweep"}
    if step.rate is not None:
        settings["request_rate"] = step.rate
        if "session_rate" in settings:
            settings["session_rate"] = step.rate
    settings["arrival_distribution"] = "poisson" if step.type_ == "poisson" else "constant"
    settings.pop("gamma_shape", None)
    if step.type_ == "synchronous":
        settings["max_concurrency"] = 1
    elif step.max_concurrency is not None:
        settings["max_concurrency"] = step.max_concurrency
    return settings


def plan_for_step(scheduler, step: SweepStrategy):
    plan = scheduler.trial_plan(settings_for_step(scheduler.settings, step))
    profile = plan.load_profile
    if step.type_ in {"synchronous", "throughput"}:
        profile = LoadProfile(
            "turn-closed-loop", target_concurrency=profile.max_concurrency,
            max_active_sessions=profile.max_concurrency, max_concurrency=profile.max_concurrency,
            load=profile.load,
        )
        if profile.max_concurrency is not None:
            plan = replace(plan, resources=replace(plan.resources, ready_capacity=profile.max_concurrency))
    label = step.rate if step.rate is not None else step.max_concurrency or 1
    return replace(plan, name=f"guidellm-{step.type_}-{label}", load_profile=profile,
                   metadata={**dict(plan.metadata), "guidellm_strategy": step.type_})


def benchmark_from_outcome(outcome, *, window="overall") -> SweepBenchmark:
    points = [point for point in outcome.points if (
        point.scope == "trial" and point.scope_id == outcome.trial_id and point.window == window
        and point.metric == "workload_rps" and point.statistic == "value"
    )]
    if len(points) != 1:
        raise ValueError(f"GuideLLM sweep requires one {window} workload_rps metric per Trial")
    point = points[0]
    rate = point.value
    if (point.availability != "available" or point.unit != "req/s" or isinstance(rate, bool)
            or not isinstance(rate, (int, float)) or not math.isfinite(rate) or rate < 0):
        raise ValueError(f"GuideLLM sweep requires available {window} workload_rps in req/s")
    return SweepBenchmark(float(rate))


def _run_is_infinite(settings: Mapping[str, object]) -> bool:
    stop = settings.get("stop")
    if "load" in settings:
        return settings.get("on_exhausted") == "cycle"
    if not isinstance(stop, Mapping):
        return False
    return settings.get("on_exhausted") == "cycle" and "session_count" not in stop


def parse_guidellm_settings(settings: Mapping[str, object], validate_base) -> dict:
    """Validate a turn open-loop config whose sweep kind is guidellm."""
    raw = dict(settings)
    sweep = raw.pop("sweep")
    if not isinstance(sweep, dict):
        raise ValueError("guidellm sweep requires sweep_size and strategy_type")
    parsed = validate_base(raw)
    parsed["sweep"] = parse_guidellm_sweep(sweep)
    if "load" in parsed and parsed.get("max_concurrency") is None and parsed["sweep"]["max_concurrency"] is None:
        raise ValueError("GuideLLM load requires a bounded max_concurrency")
    if parsed.get("prefetch") == "all" and _run_is_infinite(parsed):
        _infinite_prefetch_error()
    return parsed


def apply_prefetch(settings: dict) -> dict:
    if "prefetch" in settings:
        settings["prefetch"] = normalize_prefetch(settings["prefetch"])
        if settings["prefetch"] == "all" and _run_is_infinite(settings):
            _infinite_prefetch_error()
    return settings


async def open_sessions(sessions, settings: Mapping[str, object], plan):
    """Buffer request graphs before the measurement clock. ``0`` is identity."""
    prefetch = settings.get("prefetch", 0)
    if prefetch in (0, None):
        return sessions
    limit = plan.load_profile.max_concurrency or plan.load_profile.target_concurrency or 0
    count = prefetch_count(prefetch, startup_limit=limit)
    if count == 0:
        return sessions
    if count in {"all", -1} and (_run_is_infinite(settings) or (
        isinstance(sessions, InfiniteDataset) and sessions.is_infinite()
    )):
        _infinite_prefetch_error()
    return await prefetch_sessions(sessions, count)


async def run_guidellm_sweep(scheduler, trials, ctx) -> None:
    spec = scheduler.settings["sweep"]
    assert isinstance(spec, Mapping)
    profile = GuidellmSweepProfile(
        sweep_size=int(spec["sweep_size"]),
        strategy_type=str(spec["strategy_type"]),
        max_concurrency=spec.get("max_concurrency") or scheduler.settings.get("max_concurrency"),
        random_seed=ctx.seed,
    )
    generator = profile.strategies()
    step = next(generator)
    while step is not None:
        if ctx.cancellation.is_cancelled():
            return
        execution = await scheduler.execute_plan(plan_for_step(scheduler, step), trials, ctx)
        if ctx.cancellation.is_cancelled() or (execution.outcome.status == "cancelled" and not execution.outcome.scheduling.load_completed):
            return
        try:
            step = generator.send(benchmark_from_outcome(execution.outcome, window="hold" if "load" in scheduler.settings else "overall"))
        except StopIteration:
            return
