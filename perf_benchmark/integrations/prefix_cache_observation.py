"""Timestamped vLLM ``/metrics`` samples around one Trial.

``capture_baseline`` runs after warmup and before formal traffic. Metric
finalization scrapes once more and calls
``prefix_cache_counter_window``. This module does not own the delta formula,
``token_cache_*``, or Run status. Observation failures stay on the returned
reason and are not raised.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from threading import Lock
from time import perf_counter_ns
import logging
import ssl
import urllib.error
import urllib.request

from perf_benchmark.corpus.prefix_cache import prefix_cache_counter_window

logger = logging.getLogger("perf_benchmark.prefix_cache")

SOURCE = "vllm_prometheus"
NOT_CONFIGURED = "prefix_cache_not_configured"
ENDPOINT_MISSING = "prefix_cache_endpoint_missing"
HTTP_FAILED = "prefix_cache_metrics_http_failed"
PARSE_FAILED = "prefix_cache_parse_failed"
OVERALL_ONLY = "prefix_cache_overall_window_only"
ZERO_QUERIES = "prefix_cache_zero_queries"
_MAX_BYTES = 8_000_000
_MAX_WATCHES = 8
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
_watches: dict[str, PrefixCacheWatch] = {}
_order: list[str] = []


@dataclass(frozen=True, slots=True)
class PrefixCacheObservation:
    """Library delta, or a stable reason and no invented zero."""

    reason: str | None
    query_tokens: float | None = None
    hit_tokens: float | None = None
    hit_rate: float | None = None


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


def reason_for(exc: BaseException) -> str:
    text = str(exc)
    for marker, reason in _MARKERS:
        if marker in text:
            return reason
    return "prefix_cache_observation_failed"


def capture_baseline(trial_id, base_url, headers, timeout_seconds, verify_ssl) -> None:
    """Record the post-warmup scrape. Never raises into Trial preparation."""
    try:
        watch = _open(trial_id, base_url, headers, timeout_seconds, verify_ssl)
        watch.scrape()
    except Exception as exc:
        _store(trial_id, PrefixCacheWatch(None, {}, 60.0, False, reason_for(exc)))


def finish_prefix_cache(trial_id: str, measured_start) -> PrefixCacheObservation:
    """Scrape the in-window sample and return the library delta or a reason."""
    watch = None
    try:
        with _lock:
            watch = _watches.pop(trial_id, None)
            if trial_id in _order:
                _order.remove(trial_id)
        if watch is None:
            return _unavailable(NOT_CONFIGURED)
        if watch.reason is None:
            watch.scrape()
        if watch.reason is not None:
            return _unavailable(watch.reason)
        if isinstance(measured_start, bool) or not isinstance(measured_start, (int, float)):
            return _unavailable("measurement_window_unavailable")
        return evaluate(tuple(watch.samples), measured_start)
    except Exception as exc:
        return _unavailable(reason_for(exc))
    finally:
        if watch is not None:
            watch.samples.clear()


def discard_prefix_cache(trial_id: str) -> None:
    with _lock:
        watch = _watches.pop(trial_id, None)
        if trial_id in _order:
            _order.remove(trial_id)
    if watch is not None:
        watch.samples.clear()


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


def _open(trial_id, base_url, headers, timeout_seconds, verify_ssl) -> PrefixCacheWatch:
    url = None
    reason = None
    if isinstance(base_url, str) and base_url.strip():
        url = base_url.rstrip("/") + "/metrics"
    else:
        reason = ENDPOINT_MISSING
    timeout = 60.0
    if isinstance(timeout_seconds, (int, float)) and not isinstance(timeout_seconds, bool) and timeout_seconds > 0:
        timeout = float(timeout_seconds)
    watch = PrefixCacheWatch(url, _headers(headers), timeout, bool(verify_ssl), reason)
    _store(trial_id, watch)
    return watch


def _headers(headers) -> dict[str, str]:
    if not isinstance(headers, Mapping):
        return {}
    return {
        str(key): value
        for key, value in headers.items()
        if isinstance(key, str) and isinstance(value, str) and key.lower() != "content-type"
    }


def _store(trial_id, watch: PrefixCacheWatch) -> None:
    with _lock:
        if trial_id not in _watches:
            _order.append(trial_id)
        _watches[trial_id] = watch
        while len(_order) > _MAX_WATCHES:
            stale = _order.pop(0)
            if stale != trial_id:
                _watches.pop(stale, None)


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
