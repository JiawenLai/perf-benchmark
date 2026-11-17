"""Select initial inputs for cache preparation without changing formal plans."""
import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, replace
from hashlib import sha256
import re

from yarl import URL

from perf_benchmark.core.models import Session, Trial, Turn
from perf_benchmark.core.validation import positive_int
from perf_benchmark.pipeline.contracts.executor import AttemptInput, ExecutorTrial
from perf_benchmark.pipeline.contracts.preparation import CacheWarmupFact, CacheWarmupDestinationFact
from perf_benchmark.pipeline.preparation.cache import in_worker
from perf_benchmark.pipeline.preparation.payloads import BlobStore


@dataclass(frozen=True, slots=True)
class CacheDestination:
    name: str
    base_url: str
    replica: str


@dataclass(frozen=True, slots=True)
class CacheWarmupSettings:
    source: str
    sessions: int | None = None
    tokens: int | None = None
    max_requests: int | None = None
    repeats: int = 1
    concurrency: int = 1
    request_limit: int = 10000
    destinations: tuple[CacheDestination, ...] = ()
    dataset: Mapping | None = None
    max_tokens: int | None = None

    @classmethod
    def parse(cls, value):
        if not isinstance(value, Mapping):
            raise ValueError("cache_warmup must be a mapping")
        source = value.get("source")
        required = ({"source", "sessions"} if source == "first_turns" else
                    {"source", "tokens", "max_requests"} if source == "token_prefix" else
                    {"source", "sessions", "dataset"} if source == "dataset" else None)
        optional = {"repeats", "concurrency", "request_limit", "destinations"}
        if source == "dataset":
            optional.add("max_tokens")
        if source == "token_prefix" and "sessions" in value:
            required.add("sessions")
        if required is None or not required <= set(value) or set(value) - required - optional:
            raise ValueError("cache_warmup requires first_turns/sessions, token_prefix/tokens/max_requests, or dataset/sessions/dataset")
        for name in required - {"source", "dataset"}:
            positive_int(value[name], f"cache_warmup.{name}")
        for name in optional - {"destinations", "max_tokens"}:
            positive_int(value.get(name, 10000 if name == "request_limit" else 1), f"cache_warmup.{name}")
        if "max_tokens" in value:
            positive_int(value["max_tokens"], "cache_warmup.max_tokens")
        dataset = None
        if source == "dataset":
            from perf_benchmark.app.cache_warmup_dataset import validate_dataset
            dataset = validate_dataset(value["dataset"])
        if value.get("concurrency", 1) > 32:
            raise ValueError("cache_warmup.concurrency must not exceed 32")
        destinations = []
        if "destinations" in value:
            raw = value["destinations"]
            if not isinstance(raw, list) or not 1 <= len(raw) <= 32:
                raise ValueError("cache_warmup.destinations requires 1 to 32 entries")
            for item in raw:
                if not isinstance(item, Mapping) or set(item) != {"name", "base_url", "replica"}:
                    raise ValueError("cache_warmup destinations require name, base_url and replica")
                for name in ("name", "replica"):
                    if not isinstance(item[name], str) or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", item[name]) is None:
                        raise ValueError("cache_warmup destination names and replicas must be safe identifiers")
                ExecutorTrial("validate", preparation_base_url=item["base_url"])
                destinations.append(CacheDestination(item["name"], str(URL(item["base_url"])).rstrip("/"),
                                                     item["replica"]))
            for name in ("name", "base_url", "replica"):
                if len({getattr(item, name) for item in destinations}) != len(destinations):
                    raise ValueError(f"cache_warmup destination {name} must be unique")
        return cls(**{key: item for key, item in value.items() if key not in {"destinations", "dataset"}},
                   destinations=tuple(destinations), dataset=dataset)

    def initial_fact(self, shared_base_url=None):
        targets = tuple(CacheWarmupDestinationFact(item.name, item.replica) for item in self.destinations)
        urls = [item.base_url for item in self.destinations] or ([shared_base_url] if shared_base_url else [])
        fingerprint = sha256("\0".join(str(URL(url)).rstrip("/") for url in urls).encode()).hexdigest() if urls else None
        return CacheWarmupFact("not_started", self.source, prefix_tokens=self.tokens,
            max_output_tokens=1 if self.source == "token_prefix" else self.max_tokens,
            output_policy="one_token" if self.source == "token_prefix" else
            "limited" if self.max_tokens is not None else "preserve",
            routing_mode="explicit_destinations" if targets else "shared_endpoint",
            routing_fingerprint=fingerprint,
            repeats=self.repeats, concurrency=self.concurrency, request_limit=self.request_limit,
            destinations=targets or (CacheWarmupDestinationFact("shared_endpoint"),))


@dataclass(slots=True)
class CacheWarmupPlan:
    sessions: list[Session]
    payloads: object
    fact: CacheWarmupFact
    owned_payloads: BlobStore | None = None

    def close(self):
        if self.owned_payloads is not None:
            self.owned_payloads.close()
            self.owned_payloads = None


async def build_plan(settings, trial, cancellation, corpus, executor, *, render_chat=None):
    """Bound one initial corpus traversal, doing payload work off the event loop."""
    if trial.plan.graph_replay is not None or trial.plan.load_profile.mode in {"agentx-replay", "trace-causal"}:
        raise ValueError("cache_warmup does not support causal or graph replay")
    count = corpus.session_count
    if settings.source != "dataset" and trial.plan.stop.session_count is not None:
        count = min(count, trial.plan.stop.session_count)
    if count == 0 or (settings.sessions is not None and settings.sessions > count):
        raise ValueError("cache_warmup exceeds the selected initial Session count")
    if render_chat is not None:
        count = settings.sessions
    store = BlobStore() if settings.source == "token_prefix" else None
    plan = CacheWarmupPlan([], store or corpus.payloads, settings.initial_fact(), store)
    # Digests and offsets only; prefix bodies live in a temporary disk-backed store.
    groups = {}
    stream = corpus.session_stream(Trial(id=trial.id), session_count=count, on_exhausted="error")
    batch = []
    position = 0

    def add_session(session, source):
        ordinal = len(plan.sessions)
        if (ordinal + 1) * settings.repeats * len(plan.fact.destinations) > settings.request_limit:
            raise ValueError("cache_warmup exceeds total request_limit")
        identity = f"{trial.id}:cache-warmup-{ordinal}"
        source.id = f"{identity}:turn-0"
        session.id = identity
        session.turns = [source]
        session.metadata = {**session.metadata, "warmup": True, "cycle": 0}
        session.link()
        plan.sessions.append(session)

    def prepare_batch(items):
        for index, session in items:
            if cancellation.is_cancelled():
                raise asyncio.CancelledError(cancellation.reason)
            if any(turn.causal is not None for turn in session.turns):
                raise ValueError("cache_warmup does not support causal input")
            if not session.turns or session.turns[0].input_kind not in {"chat", "completion", "responses"}:
                raise ValueError("cache_warmup requires generation input")
            if settings.source in {"first_turns", "dataset"} and index >= settings.sessions:
                continue
            source = session.turns[0]
            if settings.source == "dataset":
                if len(session.turns) != 1:
                    raise ValueError("dataset cache_warmup requires single-Turn Sessions")
                if settings.max_tokens is not None:
                    source.requested_output_tokens = settings.max_tokens
            if store is not None:
                if len(session.turns) != 1:
                    raise ValueError("token_prefix requires single-Turn Sessions")
                value = AttemptInput.capture(session, source, {}, attempt=1, payloads=corpus.payloads)
                body = executor.build_cache_prefix(value, trial.executor_trial(), settings.tokens)
                digest = sha256(body).digest()
                # SHA-256 is a lookup hint, never the equality oracle.
                if digest in groups:
                    existing = executor.build_cache_prefix(groups[digest], trial.executor_trial(), settings.tokens)
                    if existing == body:
                        continue
                    raise ValueError("cache_warmup prefix digest collision")
                if len(plan.sessions) >= settings.max_requests:
                    raise ValueError("cache_warmup exceeds max_requests")
                ref = store.append(body)
                groups[digest] = value
                source = Turn(ref, id="pending", input_kind="completion", requested_output_tokens=1,
                              estimated_input_tokens=settings.tokens)
            add_session(session, source)

    def add_shared_chat_prefixes(candidates):
        repeated = {}
        for digest, ref in candidates:
            if cancellation.is_cancelled():
                raise asyncio.CancelledError(cancellation.reason)
            first, occurrences = repeated.get(digest, (ref, 0))
            if occurrences:
                with store.view(first) as original, store.view(ref) as current:
                    if original != current:
                        raise ValueError("Chat prefix warmup: prefix digest collision")
            repeated[digest] = first, occurrences + 1
        for ref, occurrences in repeated.values():
            if occurrences < 2:
                continue
            if len(plan.sessions) >= settings.max_requests:
                raise ValueError("Chat prefix warmup: exceeds max_requests")
            add_session(Session([], id="pending"), Turn(ref, id="pending", input_kind="completion",
                        requested_output_tokens=1, estimated_input_tokens=settings.tokens))
        if not plan.sessions:
            raise ValueError("Chat prefix warmup: no shared prefix of the requested length")

    try:
        if render_chat is not None:
            candidates = []
            async for session in stream:
                if cancellation.is_cancelled():
                    raise asyncio.CancelledError(cancellation.reason)
                if not session.turns or session.turns[0].input_kind != "chat":
                    raise ValueError("Chat prefix warmup: requires normalized Chat input")
                if any(turn.causal is not None for turn in session.turns):
                    raise ValueError("cache_warmup does not support causal input")
                value = AttemptInput.capture(session, session.turns[0], {}, attempt=1, payloads=corpus.payloads)
                if (body := await render_chat(value)) is not None:
                    candidates.append((sha256(body).digest(), await in_worker(store.append, body)))
            await in_worker(store.seal)
            await in_worker(add_shared_chat_prefixes, candidates)
        else:
            async for session in stream:
                batch.append((position, session))
                position += 1
                if len(batch) == 32:
                    await in_worker(prepare_batch, batch)
                    batch = []
            if batch:
                await in_worker(prepare_batch, batch)
            if store is not None:
                await in_worker(store.seal)
        requests_per_destination = len(plan.sessions) * settings.repeats
        total = requests_per_destination * len(plan.fact.destinations)
        if total > settings.request_limit:
            raise ValueError("cache_warmup exceeds total request_limit")
        plan.fact = replace(plan.fact,
            selected_sessions=settings.sessions if settings.source in {"first_turns", "dataset"} else count,
            planned_requests=total, input_count=len(plan.sessions),
            destinations=tuple(replace(item, planned_requests=requests_per_destination)
                               for item in plan.fact.destinations),
            input_evidence="rendered_chat_token_prefix" if render_chat is not None else
            "dataset_requests_preserved" if settings.source == "dataset" else
            "full_request_preserved" if settings.source == "first_turns" else "raw_token_prefix_preserved")
        return plan
    except BaseException:
        plan.close()
        raise
    finally:
        groups.clear()
        await stream.aclose()
