"""Timestamped vLLM service-counter snapshots around one Trial.

Capture the baseline after any warmup and sample again during Metrics
finalization. The corpus counter helpers compute the delta. Report scrape
and counter failures through observation availability.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from math import fsum, inf, isfinite
from threading import Lock
from time import perf_counter_ns
import logging
import ssl
import urllib.error
import urllib.request

import aiohttp
from yarl import URL

from perf_benchmark.core.validation import positive_number
from perf_benchmark.corpus.prefix_cache import prefix_cache_counter_families, prefix_cache_counter_window

logger = logging.getLogger("perf_benchmark.prefix_cache")

SOURCE = "vllm_prometheus"
NOT_CONFIGURED = "prefix_cache_not_configured"
ENDPOINT_MISSING = "prefix_cache_endpoint_missing"
HTTP_FAILED = "prefix_cache_metrics_http_failed"
PARSE_FAILED = "prefix_cache_parse_failed"
OVERALL_ONLY = "prefix_cache_overall_window_only"
ZERO_QUERIES = "prefix_cache_zero_queries"
PARTIAL_COVERAGE = "prefix_cache_partial_target_coverage"
_MAX_BYTES = 8_000_000
_MAX_SCRAPE_WORKERS = 8
_MARKERS = (
    ("no prometheus sample before measured window start", "prefix_cache_baseline_missing"),
    ("no prometheus sample in the measured window", "prefix_cache_window_sample_missing"),
    ("count blocks, not tokens", "prefix_cache_legacy_block_counters"),
    ("different prefix-cache series", "prefix_cache_series_mismatch"),
    ("prefix-cache counter decreased", "prefix_cache_counter_reset"),
    ("hits increased without queries", "prefix_cache_hits_without_queries"),
    ("no vLLM prefix-cache counters", "prefix_cache_counters_missing"),
    ("invalid prometheus counter", PARSE_FAILED),
    ("prometheus snapshot must be text", PARSE_FAILED),
    ("duplicate prometheus sample", PARSE_FAILED),
    ("prometheus samples must be", PARSE_FAILED),
    ("prometheus sample must be", PARSE_FAILED),
)

_lock = Lock()
_watches: dict[str, PrefixCacheWatch | TargetWatch] = {}


@dataclass(frozen=True, slots=True)
class PrefixCacheObservation:
    """Library delta, or a stable reason and no invented zero."""

    reason: str | None
    query_tokens: float | None = None
    hit_tokens: float | None = None
    hit_rate: float | None = None
    diagnostics: dict | None = None


@dataclass(frozen=True, slots=True)
class PrefixCacheSettings:
    targets: tuple[tuple[str, URL], ...]
    timeout: float

    @classmethod
    def parse(cls, settings: object) -> PrefixCacheSettings:
        if not isinstance(settings, Mapping) or set(settings) - {"targets", "timeout_seconds"}:
            raise ValueError("application.prefix_cache accepts targets and timeout_seconds")
        targets = settings.get("targets")
        if not isinstance(targets, list) or not targets:
            raise ValueError("application.prefix_cache.targets must be a non-empty list")
        parsed = {}
        urls = set()
        for target in targets:
            if not isinstance(target, Mapping) or set(target) != {"name", "url"}:
                raise ValueError("application.prefix_cache targets require name and url")
            name, url = target["name"], target["url"]
            if not isinstance(name, str) or not name.strip() or not name.isprintable():
                raise ValueError("application.prefix_cache target name must be printable and non-empty")
            name = name.strip()
            if name in parsed:
                raise ValueError("application.prefix_cache target names must be unique")
            target_url = _target_url(url)
            identity = (target_url.scheme, target_url.raw_host, target_url.port, target_url.raw_path)
            if identity in urls:
                raise ValueError("application.prefix_cache target URLs must be unique")
            parsed[name] = target_url
            urls.add(identity)
        return cls(tuple(parsed.items()), positive_number(
            settings.get("timeout_seconds", 5), "application.prefix_cache.timeout_seconds",
        ))


def _target_url(url: object) -> URL:
    error = "application.prefix_cache target URL must be absolute HTTP(S) without credentials, query or fragment"
    if not isinstance(url, str) or not url or any(c.isspace() or not c.isprintable() for c in url):
        raise ValueError(error)
    try:
        target = URL(url)
    except ValueError:
        raise ValueError(error) from None
    if (target.scheme not in {"http", "https"} or not target.raw_host or target.raw_user is not None
            or target.raw_password is not None or "?" in url or "#" in url or target.port == 0):
        raise ValueError(error)
    return target


class PrefixCacheWatch:
    def __init__(self, url, headers, timeout, verify_ssl, reason=None):
        self.url = url
        self.headers = headers
        self.timeout = timeout
        self.verify_ssl = verify_ssl
        self.reason = reason
        self.samples: list[tuple[int, str]] = []

    def scrape(self) -> None:
        if self.reason is not None or not self.url:
            if self.reason is None:
                self.reason = ENDPOINT_MISSING
            return
        try:
            text = _get(self.url, self.headers, self.timeout, self.verify_ssl)
            self.samples.append((perf_counter_ns(), text))
        except LookupError:
            self.reason = ENDPOINT_MISSING
        except (urllib.error.URLError, TimeoutError, OSError):
            self.reason = HTTP_FAILED
        except UnicodeError:
            self.reason = PARSE_FAILED
        except Exception as exc:
            self.reason = reason_for(exc)


@dataclass(frozen=True, slots=True)
class TargetSample:
    reason: str | None = None
    timestamp_ns: int = 0
    text: str = ""


@dataclass(frozen=True, slots=True)
class TargetWatch:
    settings: PrefixCacheSettings
    baseline: tuple[TargetSample, ...]
    loop: asyncio.AbstractEventLoop

    def finish(self, measured_start) -> PrefixCacheObservation:
        if (isinstance(measured_start, (int, float)) and not isinstance(measured_start, bool)
                and isfinite(measured_start)):
            # Finalization runs on the Metrics writer. Use the Run's loop so a
            # timed-out DNS lookup does not block on a private loop's shutdown.
            after = asyncio.run_coroutine_threadsafe(_scrape_targets(self.settings), self.loop).result()
        else:
            after = (None,) * len(self.baseline)
        targets = [
            {"name": name, **_target_delta(before, end, measured_start)}
            for (name, _), before, end in zip(self.settings.targets, self.baseline, after, strict=True)
        ]
        expected = len(targets)
        coverage = {
            family: {"observed": sum(target[family]["reason"] is None for target in targets), "expected": expected}
            for family in ("local", "external")
        }
        diagnostics = {"source": SOURCE, "targets": targets, "coverage": coverage}
        observed = coverage["local"]["observed"]
        if observed != expected:
            reasons = {target["local"]["reason"] for target in targets}
            if observed:
                reason = PARTIAL_COVERAGE
            else:
                reason = reasons.pop() if len(reasons) == 1 else "prefix_cache_observation_failed"
            return PrefixCacheObservation(reason, diagnostics=diagnostics)
        series = [row for target in targets for row in target["local"]["series"]]
        try:
            queries = fsum(row["query_tokens"] for row in series)
            hits = fsum(row["hit_tokens"] for row in series)
        except OverflowError:
            return PrefixCacheObservation(PARSE_FAILED, diagnostics=diagnostics)
        return PrefixCacheObservation(None, queries, hits, hits / queries if queries else None, diagnostics)


async def _scrape_target(session: aiohttp.ClientSession, url: URL, limit: asyncio.Semaphore) -> TargetSample:
    try:
        async with limit, session.get(url, allow_redirects=False) as response:
            if response.status == 404:
                return TargetSample(ENDPOINT_MISSING)
            if response.status != 200:
                return TargetSample(HTTP_FAILED)
            payload = bytearray()
            async for chunk in response.content.iter_chunked(65_536):
                payload.extend(chunk)
                if len(payload) > _MAX_BYTES:
                    return TargetSample(PARSE_FAILED)
            received_ns = perf_counter_ns()
            return TargetSample(timestamp_ns=received_ns, text=payload.decode("utf-8"))
    except (aiohttp.ClientError, TimeoutError, OSError):
        return TargetSample(HTTP_FAILED)
    except UnicodeError:
        return TargetSample(PARSE_FAILED)


async def _scrape_targets(settings: PrefixCacheSettings) -> tuple[TargetSample, ...]:
    limit = asyncio.Semaphore(_MAX_SCRAPE_WORKERS)
    timeout = aiohttp.ClientTimeout(total=settings.timeout, ceil_threshold=inf)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            return tuple(await asyncio.gather(*(
                _scrape_target(session, url, limit) for _, url in settings.targets
            )))
    except Exception as exc:
        return (TargetSample(reason_for(exc)),) * len(settings.targets)


def _target_delta(before: TargetSample, after: TargetSample | None, measured_start):
    if after is None:
        reason = "measurement_window_unavailable"
    elif before.reason or after.reason:
        reason = before.reason or after.reason
    elif before.timestamp_ns >= measured_start:
        reason = "prefix_cache_baseline_missing"
    elif after.timestamp_ns < measured_start:
        reason = "prefix_cache_window_sample_missing"
    else:
        return prefix_cache_counter_families(before.text, after.text)
    return {family: {"reason": reason, "series": []} for family in ("local", "external")}


def reason_for(exc: BaseException) -> str:
    text = str(exc)
    for marker, reason in _MARKERS:
        if marker in text:
            return reason
    return "prefix_cache_observation_failed"


async def capture_baseline(trial_id, base_url, headers, timeout_seconds, verify_ssl) -> None:
    """Record the post-warmup scrape. Never raises into Trial preparation."""
    try:
        watch = _open(base_url, headers, timeout_seconds, verify_ssl)
        await asyncio.to_thread(watch.scrape)
    except Exception as exc:
        watch = PrefixCacheWatch(None, {}, 60.0, False, reason_for(exc))
    with _lock:
        _watches[trial_id] = watch


async def capture_target_baseline(trial_id: str, settings: PrefixCacheSettings) -> None:
    baseline = await _scrape_targets(settings)
    with _lock:
        _watches[trial_id] = TargetWatch(settings, baseline, asyncio.get_running_loop())


def finish_prefix_cache(trial_id: str, measured_start) -> PrefixCacheObservation:
    """Scrape the in-window sample and return the library delta or a reason."""
    try:
        with _lock:
            watch = _watches.pop(trial_id, None)
        if watch is None:
            return _unavailable(NOT_CONFIGURED)
        if isinstance(watch, TargetWatch):
            return watch.finish(measured_start)
        if watch.reason is None:
            watch.scrape()
        if watch.reason is not None:
            return _unavailable(watch.reason)
        if isinstance(measured_start, bool) or not isinstance(measured_start, (int, float)):
            return _unavailable("measurement_window_unavailable")
        return evaluate(tuple(watch.samples), measured_start)
    except Exception as exc:
        return _unavailable(reason_for(exc))


def discard_prefix_cache(trial_id: str) -> None:
    with _lock:
        _watches.pop(trial_id, None)


def evaluate(samples, measured_start) -> PrefixCacheObservation:
    try:
        delta = prefix_cache_counter_window(samples, measured_start)
    except Exception as exc:
        return _unavailable(reason_for(exc))
    return PrefixCacheObservation(
        None,
        query_tokens=delta["query_tokens"],
        hit_tokens=delta["hit_tokens"],
        hit_rate=delta["hit_rate"],
    )


def _unavailable(reason: str) -> PrefixCacheObservation:
    logger.info("prefix_cache unavailable reason=%s", reason)
    return PrefixCacheObservation(reason)


def _open(base_url, headers, timeout_seconds, verify_ssl) -> PrefixCacheWatch:
    url = None
    reason = None
    if isinstance(base_url, str) and base_url.strip():
        url = base_url.rstrip("/") + "/metrics"
    else:
        reason = ENDPOINT_MISSING
    timeout = 60.0
    if isinstance(timeout_seconds, (int, float)) and not isinstance(timeout_seconds, bool) and timeout_seconds > 0:
        timeout = float(timeout_seconds)
    return PrefixCacheWatch(url, _headers(headers), timeout, bool(verify_ssl), reason)


def _headers(headers) -> dict[str, str]:
    if not isinstance(headers, Mapping):
        return {}
    return {
        str(key): value
        for key, value in headers.items()
        if isinstance(key, str) and isinstance(value, str) and key.lower() != "content-type"
    }


def _get(url: str, headers: dict[str, str], timeout: float, verify_ssl: bool) -> str:
    request = urllib.request.Request(url, headers=headers, method="GET")
    context = None
    if url.startswith("https://"):
        context = ssl.create_default_context() if verify_ssl else ssl._create_unverified_context()
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
            payload = response.read(_MAX_BYTES + 1)
            code = getattr(response, "status", 200)
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        if code == 404:
            raise LookupError(ENDPOINT_MISSING) from exc
        raise
    if code == 404:
        raise LookupError(ENDPOINT_MISSING)
    if len(payload) > _MAX_BYTES:
        raise ValueError("prometheus snapshot must be text")
    return payload.decode("utf-8")
