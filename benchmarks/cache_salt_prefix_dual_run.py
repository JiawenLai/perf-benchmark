"""Record a Wave-4 cache_salt + alternate-prefix dual-run. Probe only.

The default path calls ``GET /v1/models`` and ``GET /metrics``. It does not
start Observation, does not switch the host from SGLang to vLLM, and does not
invent run ids or cache hit rates. A reviewer capture can record new Wave-4
run ids for ``cache_salt`` and ``first_turn_prefix`` (or a documented other
scheme) on SGLang, then vLLM. ``formal_done`` stays false: Soft-OK does not
close Formal W4-4, and dual-green is outside this repository.

Missing cached tokens stay null. An explicit integer 0 is an observed miss,
not a license to claim a zero hit rate. This module does not rewrite the
2026-10-28 cache tables.
"""

from __future__ import annotations

import argparse
import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Mapping


TIP = "3912814131a924c42dda7c6b31564db170ee9b02"
FORMAL_STAMP_TIP = "0f3df1030814ebb73d1fb91023fa666712b03531"
TIP_MOVE = "after #118"
CARD = "W4-4"
WAVE = "W4-4"
CLEAR = "cache_salt_prefix_dual_run"
CLEAR_MEANS = (
    "Formal dual-run verifying cache_salt avoidance AND an alternate first_turn_prefix "
    "(or documented other) scheme on the live Formal host — SGLang then vLLM — "
    "with honest Soft-OK when host/contrast unavailable and formal_done false"
)
CLEAR_DOES_NOT_MEAN = (
    "Soft-OK blocked_on_host / no_host_requested alone closes Formal; "
    "inventing cache hit rates; treating Soft-OK as Formal Done"
)
ACCEPTANCE = "not_yet_accepted"
BLOCKED = "blocked_on_host"
LIVE_BASE_URL = "http://100.113.93.11:30000"
IMAGE_PREFIX = "f832b5c39559"
PRIOR_IMAGE_PREFIX = "06e4f2ed21af"
SGLANG_IMAGE_REPO = "docker.xuanyuan.run/lmsysorg/sglang:latest"
VLLM_IMAGE_REPO = "docker.xuanyuan.run/vllm/vllm-openai:latest"
VLLM_IMAGE_PREFIX = None
SGLANG_CONTAINER = "perf-validation-sglang"
EXPECTED_MODEL = "Qwen3.5-4B"
EXPECTED_OWNED_BY = "sglang"
PROBE_TIMEOUT_S = 5
RUN_PREFIX = "run-w4-"
SALT_SCHEME = "cache_salt"
PREFIX_SCHEME = "first_turn_prefix"
OTHER_SCHEME = "other"
ENGINE_ORDER = ("sglang", "vllm")
NOT_CLOSED_BY = ("W4-3", "LR-2", "#116", "RS-9")
HISTORY_MARK = "first_turn_prefix"
GAP = (
    "Wave-4 Formal dual-run of cache_salt avoidance and an alternate "
    "first_turn_prefix (or documented other) scheme on the live host, "
    "SGLang then vLLM. The 2026-10-28 cache tables are history."
)
REPO = Path(__file__).resolve().parents[1]
DEFAULT_SGLANG_HISTORY = (
    REPO / "benchmarks/real_serving_validation_2026_10_28/cache_sglang_results.md"
)
DEFAULT_VLLM_HISTORY = (
    REPO / "benchmarks/real_serving_validation_2026_10_28/cache_vllm_results.md"
)
# Published 2026-10-28 identities. Refusing them does not rewrite those tables.
PUBLISHED_RUN_IDS = frozenset(
    (
        "run-1228f4c07993",
        "run-1a96c3ac4dff",
        "run-e81c8ee56e82",
        "run-cbcfa2966e69",
        "run-2e1996874d04",
        "run-b1700d659e16",
        "run-e7d932462174",
        "run-cc979c52e069",
        "run-3203e2abd442",
        "run-6dc31ad6a23e",
        "run-4a012084018e",
        "run-f5b833ec0074",
        "run-2809493ebe78",
        "run-c640b25b6c5d",
    )
)
PUBLISHED_IMAGE_MARKERS = ("9c0bebd40abe", "b5416a515191", PRIOR_IMAGE_PREFIX)
CITATIONS = {
    "tip": TIP,
    "formal_stamp_tip": FORMAL_STAMP_TIP,
    "tip_move": TIP_MOVE,
    "formal_stamp": "Wave-4 OPEN",
    "lock": "researchy/ac-lock-2026-11-01-w4-4-cache-salt-prefix.md",
    "notion": "https://app.notion.com/p/40a91aaf20ca81ba9341d54fc60e3934",
    "map": "researchy/real-serving-open-issues-map-2026-10-28.md",
    "narrative": "docs/research/cache-salt-prefix-dual-run-2026-11-01.md",
    "sglang_history": (
        "benchmarks/real_serving_validation_2026_10_28/cache_sglang_results.md"
    ),
    "vllm_history": "benchmarks/real_serving_validation_2026_10_28/cache_vllm_results.md",
    "cache_validation": "benchmarks/real_serving_validation_2026_10_28/cache_validation.py",
    "cache_validation_note": "benchmarks/real_serving_validation_2026_10_28/cache_validation.md",
    "w4_3_lock": "researchy/ac-lock-2026-11-01-w4-3-obs-on-off-remeasure.md",
    "w4_3_harness": "benchmarks/observation_on_off_remeasure.py",
    "lr2_lock": "researchy/ac-lock-2026-10-30-lr2-obs-overhead.md",
    "rs9_lock": "researchy/ac-lock-2026-10-29-rs9-observation-dcp-overhead.md",
    "live_host": LIVE_BASE_URL,
    "models_path": "/v1/models",
    "metrics_path": "/metrics",
    "sglang_image_repo": SGLANG_IMAGE_REPO,
    "sglang_image_prefix": IMAGE_PREFIX,
    "vllm_image_repo": VLLM_IMAGE_REPO,
    "vllm_image_prefix": VLLM_IMAGE_PREFIX,
    "prior_image_prefix": PRIOR_IMAGE_PREFIX,
    "sglang_container": SGLANG_CONTAINER,
    "configured_model": EXPECTED_MODEL,
    "probe_owned_by": EXPECTED_OWNED_BY,
}
_REDO = {
    "published_cache": "published_cache_is_not_wave4",
    "cache_sglang_results": "published_cache_is_not_wave4",
    "cache_vllm_results": "published_cache_is_not_wave4",
    "2026-10-28": "published_cache_is_not_wave4",
    "w4-3": "observation_remeasure_is_not_cache_dual_run",
    "w4_3": "observation_remeasure_is_not_cache_dual_run",
    "obs_on_off_remeasure": "observation_remeasure_is_not_cache_dual_run",
    "observation": "observation_remeasure_is_not_cache_dual_run",
    "lr2": "codex_116_is_not_w4_4",
    "obs_on_off_overhead": "codex_116_is_not_w4_4",
    "#116": "codex_116_is_not_w4_4",
    "codex_116": "codex_116_is_not_w4_4",
    "rs9": "rs9_soft_ok_is_not_w4_4",
    "rs9_soft_ok": "rs9_soft_ok_is_not_w4_4",
    "estimate": "estimate_is_not_measured",
    "w4-1": "out_of_scope",
    "w4-2": "out_of_scope",
}
_HOST_BLOCK = frozenset(
    (
        "no_host_requested",
        "host_unavailable",
        "service_down",
        "metrics_off",
        "metrics_unreachable",
        "model_mismatch",
        "owned_by_mismatch",
    )
)
_HIT_RATE_KEYS = ("cache_hit_rate", "hit_rate", "prefix_cache_hit_rate")
_ZERO_FLAGS = ("zero_claim", "zero_overhead", "zero_cache_hit", "zero_hit_rate")
_ZERO_MARKERS = (
    "overhead is zero",
    "cache hit rate is zero",
    "hit rate is zero",
    "zero cache hit",
    "cache hit is zero",
)
_IMAGE_REPOS = {"sglang": SGLANG_IMAGE_REPO, "vllm": VLLM_IMAGE_REPO}


def observed_cached_token(value: Any) -> int | None:
    """Keep an explicit non-negative int. Missing and non-integers stay unobserved.

    Same rule as ``cache_validation.observed_cached_token``. A missing value is
    not stored as 0.
    """
    if type(value) is int and value >= 0:
        return value
    return None


def _shell() -> dict[str, Any]:
    return {
        "card": CARD,
        "clear": CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "acceptance": ACCEPTANCE,
        "formal_done": False,
        "cache_hit_rate": None,
        "overhead": None,
        "zero_claim": False,
        "null_metrics_as_zero": False,
        "measured_hit_rate": False,
        "hit_rate_invented": False,
        "w4_3_redone": False,
        "lr2_redone": False,
        "codex_116_redone": False,
        "rs9_soft_ok_redone": False,
        "formula_changed": False,
        "history_rewritten": False,
        "capture_recorded": False,
        "dual_run_executed": False,
        "observation_started": False,
        "image_verified": False,
        "soft_ok_closes_formal": False,
        "blocked_on_host_closes_formal": False,
        "not_closed_by": list(NOT_CLOSED_BY),
    }


def _reject(result: dict[str, Any], reason: str) -> dict[str, Any]:
    result.update(
        verdict="rejected",
        reason=reason,
        formal_done=False,
        cache_hit_rate=None,
        overhead=None,
        zero_claim=False,
        null_metrics_as_zero=False,
        measured_hit_rate=False,
        hit_rate_invented=False,
        capture_recorded=False,
        dual_run_executed=False,
        cached_tokens=None,
        run_ids=None,
    )
    return result


def required_host() -> dict[str, Any]:
    """Pointer at the Formal host. Recording it does not run the dual-run."""
    return {
        "role": "required_not_measured",
        "kind": "windows_docker_formal_sglang_then_vllm",
        "executed": False,
        "measured": False,
        "formal_done": False,
        "cache_hit_rate": None,
        "overhead": None,
        "base_url": LIVE_BASE_URL,
        "order": list(ENGINE_ORDER),
        "model": EXPECTED_MODEL,
        "sglang": {
            "image_repo": SGLANG_IMAGE_REPO,
            "image_prefix": IMAGE_PREFIX,
            "container": SGLANG_CONTAINER,
            "owned_by": "sglang",
        },
        "vllm": {
            "image_repo": VLLM_IMAGE_REPO,
            "image_prefix": VLLM_IMAGE_PREFIX,
            "owned_by": "vllm",
        },
        "what": (
            "SGLang first, then vLLM, on this host. Each engine supplies "
            "cache_salt and first_turn_prefix (or one documented other scheme) "
            "with new Wave-4 run ids. A models/metrics probe does not start "
            "that pair and does not invent a hit rate."
        ),
    }


def _host(url: str) -> str:
    return url.strip().rstrip("/")


def _zero_text(value: object) -> bool:
    if not isinstance(value, str):
        return False
    lowered = value.lower()
    return any(marker in lowered for marker in _ZERO_MARKERS)


def _wave4_run_id(side: Mapping[str, Any]) -> str | None:
    run_id = side.get("run_id")
    if not isinstance(run_id, str):
        return None
    text = run_id.strip()
    if not text.startswith(RUN_PREFIX) or text == RUN_PREFIX or text in PUBLISHED_RUN_IDS:
        return None
    return text


def _published_run_reason(side: Mapping[str, Any]) -> str:
    run_id = side.get("run_id")
    if isinstance(run_id, str) and run_id.strip() in PUBLISHED_RUN_IDS:
        return "published_run_is_not_live"
    return "wave4_run_id_required"


def _tokens(side: Mapping[str, Any]) -> tuple[list[int | None] | None, str | None]:
    if "cached_tokens" not in side or side.get("cached_tokens") is None:
        return None, None
    raw = side.get("cached_tokens")
    if not isinstance(raw, list) or not raw:
        return None, "cached_tokens_not_a_list"
    parsed: list[int | None] = []
    for item in raw:
        if item is None or item == "?":
            parsed.append(None)
            continue
        observed = observed_cached_token(item)
        if observed is None:
            return None, "cached_token_not_integer"
        parsed.append(observed)
    return parsed, None


def _alternate(item: Mapping[str, Any]) -> tuple[tuple[str, str | None] | None, str | None]:
    name = item.get("scheme")
    if name == PREFIX_SCHEME:
        return (PREFIX_SCHEME, None), None
    if name != OTHER_SCHEME:
        return None, "scheme_not_in_contract"
    documented = item.get("documented_as")
    if not isinstance(documented, str) or not documented.strip():
        return None, "other_scheme_not_documented"
    if _zero_text(documented):
        return None, "zero_claim_refused"
    return (OTHER_SCHEME, documented.strip()), None


def _schemes(
    items: object,
) -> tuple[tuple[Mapping[str, Any], Mapping[str, Any]] | None, str | None]:
    if not isinstance(items, list):
        return None, "schemes_required"
    salt: Mapping[str, Any] | None = None
    alternate: Mapping[str, Any] | None = None
    for item in items:
        if not isinstance(item, Mapping):
            return None, "schemes_required"
        name = item.get("scheme")
        if name == "salt":
            name = SALT_SCHEME
        if name == SALT_SCHEME:
            if salt is not None:
                return None, "duplicate_scheme"
            salt = item
            continue
        if name == "none":
            return None, "baseline_is_not_the_dual_run"
        if name in (PREFIX_SCHEME, OTHER_SCHEME):
            if alternate is not None:
                return None, "alternate_scheme_ambiguous"
            alternate = item
            continue
        return None, "scheme_not_in_contract"
    if salt is None:
        return None, "cache_salt_required"
    if alternate is None:
        return None, "alternate_scheme_required"
    return (salt, alternate), None


def _check_image(engine: str, image_id: str) -> str | None:
    if PRIOR_IMAGE_PREFIX in image_id:
        return "prior_image_is_not_wave4"
    if any(marker in image_id for marker in PUBLISHED_IMAGE_MARKERS):
        return "published_image_is_not_wave4"
    if engine == "sglang":
        if IMAGE_PREFIX not in image_id:
            return "image_prefix_mismatch"
        return None
    if IMAGE_PREFIX in image_id:
        return "image_engine_mismatch"
    return None


def _parse_engine(engine: str, row: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    image_id = row.get("image_id")
    if not isinstance(image_id, str) or not image_id.strip():
        return None, "image_id_required"
    image_id = image_id.strip()
    image_reason = _check_image(engine, image_id)
    if image_reason:
        return None, image_reason
    repo = row.get("image_repo")
    if repo != _IMAGE_REPOS[engine]:
        return None, "image_repo_mismatch"
    if engine == "sglang":
        if row.get("container") != SGLANG_CONTAINER:
            if row.get("container") in (None, ""):
                return None, "container_required"
            return None, "container_mismatch"
    elif row.get("container") == SGLANG_CONTAINER:
        return None, "container_engine_mismatch"
    if row.get("owned_by") != engine:
        return None, "owned_by_mismatch"
    if row.get("metrics") != "on":
        return None, "metrics_off_is_not_dual_run"
    model = row.get("model")
    if model is not None and model != EXPECTED_MODEL:
        return None, "model_mismatch"
    parsed_schemes, scheme_reason = _schemes(row.get("schemes"))
    if scheme_reason or parsed_schemes is None:
        return None, scheme_reason or "schemes_required"
    salt, alternate = parsed_schemes
    identity, alt_reason = _alternate(alternate)
    if alt_reason or identity is None:
        return None, alt_reason or "alternate_scheme_required"
    sides: dict[str, Any] = {}
    for label, side in ((SALT_SCHEME, salt), (identity[0], alternate)):
        run_id = _wave4_run_id(side)
        if run_id is None:
            return None, _published_run_reason(side)
        tokens, token_reason = _tokens(side)
        if token_reason:
            return None, token_reason
        for key in _HIT_RATE_KEYS:
            if key in side and side.get(key) is not None:
                return None, "invented_cache_hit_rate"
        sides[label] = {"run_id": run_id, "cached_tokens": tokens}
    if identity[0] == OTHER_SCHEME:
        sides[OTHER_SCHEME]["documented_as"] = identity[1]
    return {
        "engine": engine,
        "image_id": image_id,
        "image_repo": repo,
        "alternate": identity,
        "sides": sides,
    }, None


def _parse_engines(capture: Mapping[str, Any]) -> tuple[list[dict[str, Any]] | None, str | None]:
    rows = capture.get("engines")
    if not isinstance(rows, list) or len(rows) != 2:
        return None, "sglang_then_vllm_required"
    parsed: list[dict[str, Any]] = []
    for expected, row in zip(ENGINE_ORDER, rows, strict=True):
        if not isinstance(row, Mapping) or row.get("engine") != expected:
            return None, "sglang_then_vllm_required"
        engine, reason = _parse_engine(expected, row)
        if reason or engine is None:
            return None, reason or "sglang_then_vllm_required"
        parsed.append(engine)
    if parsed[0]["alternate"] != parsed[1]["alternate"]:
        return None, "scheme_mismatch"
    run_ids = [
        side["run_id"]
        for engine in parsed
        for side in engine["sides"].values()
        if isinstance(side, dict) and "run_id" in side
    ]
    if len(run_ids) != 4 or len(set(run_ids)) != 4:
        return None, "distinct_run_ids_required"
    return parsed, None


def record_dual_run(capture: Mapping[str, Any] | None) -> dict[str, Any]:
    """Record one reviewer dual-run, or reject a claim that is not that pair."""
    result = _shell()
    if not isinstance(capture, Mapping) or not capture:
        result.update(verdict="unobserved", reason="no_live_capture")
        return result
    if capture.get("formal_done") is True or capture.get("formal_clear") is True:
        return _reject(result, "formal_done_refused")
    if capture.get("acceptance") == "accepted":
        return _reject(result, "formal_done_refused")
    if any(capture.get(flag) is True for flag in _ZERO_FLAGS):
        return _reject(result, "zero_claim_refused")
    if any(_zero_text(capture.get(key)) for key in ("conclusion", "note", "claim")):
        return _reject(result, "zero_claim_refused")
    source = capture.get("source")
    if source in _REDO:
        return _reject(result, _REDO[source])
    if source != "live":
        return _reject(result, "source_is_not_live")
    if "overhead" in capture and capture.get("overhead") is not None:
        if capture.get("overhead") in (0, "0", 0.0):
            return _reject(result, "null_overhead_is_not_zero")
        return _reject(result, "overhead_is_not_this_card")
    for key in _HIT_RATE_KEYS:
        if key in capture and capture.get(key) is not None:
            return _reject(result, "invented_cache_hit_rate")
    if capture.get("model") != EXPECTED_MODEL:
        return _reject(result, "model_mismatch")
    base_url = capture.get("base_url")
    if base_url is not None and (not isinstance(base_url, str) or _host(base_url) != LIVE_BASE_URL):
        return _reject(result, "host_mismatch")
    engines, reason = _parse_engines(capture)
    if reason or engines is None:
        return _reject(result, reason or "sglang_then_vllm_required")
    alternate_name, documented = engines[0]["alternate"]
    run_ids = {
        engine["engine"]: {
            scheme: side["run_id"]
            for scheme, side in engine["sides"].items()
            if scheme != "documented_as"
        }
        for engine in engines
    }
    cached: dict[str, dict[str, list[int | None] | None]] = {}
    explicit_zero = False
    unobserved = False
    for engine in engines:
        cached[engine["engine"]] = {}
        for scheme, side in engine["sides"].items():
            tokens = side.get("cached_tokens")
            cached[engine["engine"]][scheme] = tokens
            if tokens is None:
                unobserved = True
                continue
            if any(token is None for token in tokens):
                unobserved = True
            if any(token == 0 for token in tokens):
                explicit_zero = True
    result.update(
        verdict="live_remeasure_recorded",
        reason="live_capture",
        capture_recorded=True,
        measured_hit_rate=False,
        hit_rate_invented=False,
        cache_hit_rate=None,
        overhead=None,
        zero_claim=False,
        null_metrics_as_zero=False,
        formal_done=False,
        dual_run_executed=False,
        observation_started=False,
        image_verified=False,
        metrics_on=True,
        engines=list(ENGINE_ORDER),
        alternate_scheme=alternate_name,
        documented_as=documented,
        run_ids=run_ids,
        cached_tokens=cached,
        explicit_zero_observed=explicit_zero,
        unobserved_cached_token=unobserved,
        base_url=LIVE_BASE_URL,
        model=EXPECTED_MODEL,
        image_ids={engine["engine"]: engine["image_id"] for engine in engines},
    )
    return result


def _service(base_url: str | None) -> dict[str, Any]:
    return {
        "soft_ok": True,
        "soft_ok_closes_formal": False,
        "blocked_on_host_closes_formal": False,
        "clear": CLEAR,
        "acceptance": ACCEPTANCE,
        "formal_done": False,
        "label": BLOCKED,
        "cache_hit_rate": None,
        "overhead": None,
        "null_metrics_as_zero": False,
        "zero_claim": False,
        "run_ids": None,
        "dual_run_executed": False,
        "observation_started": False,
        "vllm_phase": "not_executed",
        "endpoint": base_url,
        "models_http_status": None,
        "metrics_http_status": None,
    }


class UrllibTransport:
    """Direct HTTP. No proxy, so a Tailscale address is not sent elsewhere."""

    def __init__(self, *, timeout: float = PROBE_TIMEOUT_S):
        self.timeout = timeout
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _open(self, url: str) -> dict[str, Any]:
        request = urllib.request.Request(url, headers={"Accept": "*/*"}, method="GET")
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                status = int(getattr(response, "status", 200))
                raw = response.read(65536)
                return {"status": status, "nbytes": len(raw), "raw": raw, "error": None}
        except urllib.error.HTTPError as exc:
            return {"status": exc.code, "nbytes": 0, "raw": b"", "error": None}
        except (OSError, urllib.error.URLError, TimeoutError) as exc:
            return {"status": None, "nbytes": 0, "raw": b"", "error": type(exc).__name__}

    def models(self, base_url: str) -> dict[str, Any]:
        opened = self._open(_host(base_url) + "/v1/models")
        raw = opened.pop("raw", b"")
        model_ids: list[str] = []
        owned_by: dict[str, str] = {}
        if opened.get("status") == 200 and raw:
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (UnicodeError, json.JSONDecodeError):
                payload = None
            data = payload.get("data") if isinstance(payload, dict) else None
            if isinstance(data, list):
                for item in data:
                    if not isinstance(item, dict):
                        continue
                    model_id = item.get("id")
                    if not isinstance(model_id, str) or not model_id:
                        continue
                    model_ids.append(model_id)
                    owner = item.get("owned_by")
                    if isinstance(owner, str) and owner:
                        owned_by[model_id] = owner
        opened["model_ids"] = model_ids
        opened["owned_by"] = owned_by
        return opened

    def metrics(self, base_url: str) -> dict[str, Any]:
        opened = self._open(_host(base_url) + "/metrics")
        opened.pop("raw", None)
        return opened


def _call(method: Any, base_url: str) -> dict[str, Any]:
    try:
        result = method(base_url)
    except (OSError, urllib.error.URLError, TimeoutError) as exc:
        return {"status": None, "error": type(exc).__name__, "nbytes": 0}
    if not isinstance(result, Mapping):
        return {"status": None, "error": "probe_failed", "nbytes": 0}
    return dict(result)


def attempt_probe(base_url: str | None = None, *, transport: Any = None) -> dict[str, Any]:
    """Probe models and metrics. Never starts a dual-run or Observation."""
    service = _service(base_url)
    if not base_url:
        service.update(mode=BLOCKED, reason="no_host_requested")
        return {"service": service, "live": None}
    client = transport if transport is not None else UrllibTransport()
    models = _call(client.models, base_url)
    service["models_http_status"] = models.get("status")
    if models.get("error") or models.get("status") is None:
        service.update(mode=BLOCKED, reason="host_unavailable", error=models.get("error"))
        return {"service": service, "live": None}
    if models.get("status") != 200:
        service.update(mode=BLOCKED, reason="service_down")
        return {"service": service, "live": None}
    model_ids = models.get("model_ids")
    if not isinstance(model_ids, list) or EXPECTED_MODEL not in model_ids:
        service.update(mode=BLOCKED, reason="model_mismatch", model_ids=model_ids or [])
        return {"service": service, "live": None}
    owners = models.get("owned_by") if isinstance(models.get("owned_by"), Mapping) else {}
    owner = owners.get(EXPECTED_MODEL)
    service["owned_by"] = owner
    if owner != EXPECTED_OWNED_BY:
        service.update(mode=BLOCKED, reason="owned_by_mismatch")
        return {"service": service, "live": None}
    metrics = _call(client.metrics, base_url)
    service["metrics_http_status"] = metrics.get("status")
    if metrics.get("error") or metrics.get("status") is None:
        service.update(mode=BLOCKED, reason="metrics_unreachable", error=metrics.get("error"))
        return {"service": service, "live": None}
    nbytes = metrics.get("nbytes")
    if metrics.get("status") != 200 or not isinstance(nbytes, int) or nbytes <= 0:
        service.update(mode=BLOCKED, reason="metrics_off")
        return {"service": service, "live": None}
    service.update(
        mode="metrics_on",
        reason="live_contrast_not_executed",
        label="live_contrast_not_executed",
        metrics_on=True,
        metrics_nbytes=nbytes,
        model=EXPECTED_MODEL,
        probed_engine="sglang",
    )
    return {"service": service, "live": None}


def _outcome(service: Mapping[str, Any], live: Mapping[str, Any] | None) -> str:
    verdict = live.get("verdict") if live else None
    if verdict == "live_remeasure_recorded":
        return "live_remeasure_recorded"
    if verdict == "rejected":
        return "rejected"
    if service.get("reason") == "live_contrast_not_executed":
        return "live_contrast_not_executed"
    if service.get("reason") in _HOST_BLOCK or verdict in {None, "unobserved"}:
        return BLOCKED
    return BLOCKED


def _history_present(sglang_text: str, vllm_text: str) -> bool:
    return (
        HISTORY_MARK in sglang_text
        and HISTORY_MARK in vllm_text
        and "salt" in sglang_text
        and "salt" in vllm_text
    )


def build_report(
    sglang_text: str,
    vllm_text: str,
    *,
    base_url: str | None = None,
    transport: Any = None,
    capture: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Cite the published cache history. A capture does not close Formal W4-4."""
    probe = attempt_probe(base_url, transport=transport)
    live = record_dual_run(capture) if capture else None
    service = probe["service"]
    outcome = _outcome(service, live)
    recorded = outcome == "live_remeasure_recorded"
    soft = outcome in {BLOCKED, "live_contrast_not_executed"}
    reason = service.get("reason") if soft else (live.get("reason") if live else service.get("reason"))
    return {
        "card": CARD,
        "wave": WAVE,
        "tip": TIP,
        "formal_stamp_tip": FORMAL_STAMP_TIP,
        "tip_move": TIP_MOVE,
        "formal_stamp": "Wave-4 OPEN",
        "clear": CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "outcome": outcome,
        "reason": reason,
        "acceptance": ACCEPTANCE,
        "formal_done": False,
        "soft_ok": soft,
        "soft_ok_label": reason if soft else None,
        "soft_ok_closes_formal": False,
        "blocked_on_host_closes_formal": False,
        "no_host_requested_closes_formal": False,
        "eng_allows_blocked_on_host_as_done": False,
        "cache_hit_rate": None,
        "overhead": None,
        "zero_claim": False,
        "null_metrics_as_zero": False,
        "hit_rate_invented": False,
        "measured_hit_rate": False,
        "metrics_on": bool(service.get("metrics_on") or (live and live.get("metrics_on"))),
        "w4_3_redone": False,
        "lr2_redone": False,
        "codex_116_redone": False,
        "rs9_soft_ok_redone": False,
        "history_rewritten": False,
        "formula_changed": False,
        "observation_started": False,
        "dual_run_executed": False,
        "image_verified": False,
        "dig_hold": True,
        "scope": "W4-4",
        "excluded": [
            "W4-1",
            "W4-2",
            "W4-3 redo",
            "dig",
            "homepage",
            "#116",
            "observation remasure",
            "LR-2",
            "RS-9",
        ],
        "gap": GAP,
        "history_present": _history_present(sglang_text, vllm_text),
        "not_closed_by": list(NOT_CLOSED_BY),
        "live_base_url": LIVE_BASE_URL,
        "base_url": base_url,
        "configured_sglang_image_prefix": IMAGE_PREFIX,
        "configured_vllm_image_prefix": VLLM_IMAGE_PREFIX,
        "configured_sglang_image_repo": SGLANG_IMAGE_REPO,
        "configured_vllm_image_repo": VLLM_IMAGE_REPO,
        "prior_image_prefix": PRIOR_IMAGE_PREFIX,
        "engine_order": list(ENGINE_ORDER),
        "required_host": required_host(),
        "service": service,
        "live": live,
        "run_ids": live.get("run_ids") if recorded else None,
        "cached_tokens": live.get("cached_tokens") if recorded else None,
        "citations": CITATIONS,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="W4-4 cache_salt and alternate-prefix dual-run")
    parser.add_argument("--sglang-history", type=Path, default=DEFAULT_SGLANG_HISTORY)
    parser.add_argument("--vllm-history", type=Path, default=DEFAULT_VLLM_HISTORY)
    parser.add_argument("--base-url", default=LIVE_BASE_URL)
    parser.add_argument("--capture", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument(
        "--no-probe",
        action="store_true",
        help="Skip the host probe. Do not start a dual-run either way.",
    )
    args = parser.parse_args(argv)
    capture = None
    if args.capture is not None:
        capture = json.loads(args.capture.read_text(encoding="utf-8"))
        if not isinstance(capture, dict):
            raise SystemExit("capture JSON must be an object")
    report = build_report(
        args.sglang_history.read_text(encoding="utf-8"),
        args.vllm_history.read_text(encoding="utf-8"),
        base_url=None if args.no_probe else args.base_url,
        capture=capture,
    )
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    summary = {
        "clear": report["clear"],
        "outcome": report["outcome"],
        "reason": report["reason"],
        "acceptance": report["acceptance"],
        "formal_done": report["formal_done"],
        "soft_ok": report["soft_ok"],
        "soft_ok_closes_formal": report["soft_ok_closes_formal"],
        "cache_hit_rate": report["cache_hit_rate"],
        "overhead": report["overhead"],
        "zero_claim": report["zero_claim"],
        "null_metrics_as_zero": report["null_metrics_as_zero"],
        "dual_run_executed": report["dual_run_executed"],
        "observation_started": report["observation_started"],
        "base_url": report["base_url"],
        "dig_hold": report["dig_hold"],
    }
    if args.output is None:
        print(payload, end="")
    else:
        args.output.write_text(payload, encoding="utf-8")
        print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
