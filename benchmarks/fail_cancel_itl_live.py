"""Record a live fail/cancel population and per-interval event ITL.

RS-12 Soft-OK stays as it is. The 2026-10-28 main comparison is all-success
and is not this measurement. An estimate is not a measured rate. Event-ITL
and token-ITL stay different denominators; that mismatch is not a product bug.

The default host is the configured live serving endpoint. This module probes
GET /v1/models and, when that host answers, sends one dedicated contrast.
When the host is unreachable, rates and ITL stay empty. Soft-OK
blocked_on_host does not close Formal LR-3.
"""

from __future__ import annotations

import argparse
import json
import re
import secrets
import time
import urllib.error
import urllib.request
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Mapping

from benchmarks.fail_cancel_itl import CLEAR as RS12_CLEAR
from benchmarks.fail_cancel_itl import EVENT_TOKEN_SENTENCE, KEPT_PHRASE, STILL_MISSING


TIP = "3e880173fd6b5fd6ed3ebafc3a288d85e5bfb068"
CARD = "LR-3"
WAVE = "W3-3"
CLEAR = "fail_cancel_itl_live"
CLEAR_MEANS = (
    "dedicated non-zero fail/cancel contrast evidence + per-interval ITL "
    "persistence/rebuild evidence a reviewer can run and inspect against the "
    "live host (new run id(s)), or an Eng-scoped Soft-OK path only when Eng "
    "explicitly allows"
)
CLEAR_DOES_NOT_MEAN = (
    "invent fail/cancel rates from all-success runs; invent ITL percentiles "
    "without persistence/rebuild; treat Event-ITL vs token-ITL mismatch as a "
    "product bug; redo of RS-12 Soft-OK; Soft-OK blocked_on_host alone closes "
    "Formal LR-3"
)
ACCEPTANCE = "not_yet_accepted"
BLOCKED = "blocked_on_host"
LIVE_BASE_URL = "http://100.113.93.11:30000"
EXPECTED_MODEL = "Qwen3.5-4B"
UNKNOWN_MODEL = "__lr3_dedicated_unknown_model__"
PROBE_TIMEOUT_S = 5
CHAT_TIMEOUT_S = 20
SUCCESS_REQUESTS = 2
CANCEL_REQUESTS = 2
NOT_CLOSED_BY = ("RS-12",)
OPEN_ROW = "真实失败/取消统计与 ITL 细分核验"
GAP = (
    "live non-zero fail/cancel population and per-interval ITL "
    "persistence/rebuild beyond RS-12 Soft-OK"
)
REPO = Path(__file__).resolve().parents[1]
DEFAULT_COMPARISON = (
    REPO / "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
)
CITATIONS = {
    "tip": TIP,
    "lock": "researchy/ac-lock-2026-10-31-lr3-fail-cancel-itl.md",
    "notion": "https://app.notion.com/p/40991aaf20ca81deb04ded8c493fcd10",
    "comparison": (
        "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
    ),
    "open_fail_cancel_itl_row": OPEN_ROW,
    "results": "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
    "map": "researchy/real-serving-open-issues-map-2026-10-28.md",
    "gather": (
        "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
        "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md",
        "benchmarks/real_serving_validation_2026_10_28/sglang_seven_tool_results.md",
        "benchmarks/real_serving_validation_2026_10_28/vllm_seven_tool_results.md",
        "benchmarks/real_serving_validation_2026_10_28/natural_eos_control_results.md",
        "benchmarks/real_serving_validation_2026_10_28/failed_facts_audit.md",
    ),
    "rs12_lock": "researchy/ac-lock-2026-10-29-rs12-fail-cancel-itl.md",
    "rs12_labeler": "benchmarks/fail_cancel_itl.py",
    "rs12_narrative": "docs/research/fail-cancel-itl-2026-10-29.md",
    "narrative": "docs/research/fail-cancel-itl-live-2026-10-31.md",
    "live_host": LIVE_BASE_URL,
    "models_path": "/v1/models",
    "configured_container": "perf-validation-sglang",
    "configured_model": EXPECTED_MODEL,
}
_NOT_LIVE = {
    "estimate": "estimate_is_not_measured",
    "published": "published_is_not_live",
    "published_mean": "published_is_not_live",
    "rs12": "rs12_soft_ok_is_not_live",
    "rs12_soft_ok": "rs12_soft_ok_is_not_live",
    "provenance": "rs12_soft_ok_is_not_live",
    "success_only": "rs12_soft_ok_is_not_live",
}
_TEXT_FIELDS = ("conclusion", "note", "verdict", "claim")
_RATE_KEYS = ("fail_rate", "cancel_rate", "failure_rate")
_ITL_KEYS = ("itl_p50", "itl_p99", "itl_stddev", "itl_p50_ms", "itl_p99_ms", "itl_std")
_HONEST = (EVENT_TOKEN_SENTENCE, KEPT_PHRASE, STILL_MISSING)
_BUG_WORDS = (
    "product bug",
    "产品 bug",
    "产品缺陷",
    "mismatch is a bug",
    "fix the itl",
    "fix event itl",
    "fix event-itl",
    "treat the mismatch as a bug",
    "事件 itl 是 bug",
    "应当修复",
)
_RATE_WORDS = (
    "fail rate is",
    "failure rate is",
    "cancel rate is",
    "失败率为",
    "取消率为",
    "失败率已验证",
    "取消率已验证",
    "verified fail rate",
    "verified cancel rate",
)
_ITL_WORDS = (
    "itl p50 is",
    "itl p99 is",
    "itl stddev is",
    "逐间隔 p50",
    "逐间隔 p99",
    "逐间隔标准差为",
    "分位已重建",
    "标准差已重建",
)
_DONE_WORDS = (
    "all-success verifies fail/cancel",
    "all-success is fail/cancel done",
    "全成功即失败取消已验收",
    "全成功已验收失败取消",
)
_CLOSE_WORDS = (
    "blocked_on_host closes",
    "soft-ok closes lr-3",
    "soft-ok closes formal",
    "rs-12 closes lr-3",
    "rs12 closes lr-3",
)
_RATE_NUMBER = re.compile(
    r"(?:fail(?:ure)?|cancel|失败|取消)\s*(?:rate|ratio|比率|率)"
    r"\s*(?:is\s*)?(?:=|:|为|是)?\s*\d",
)
_ITL_NUMBER = re.compile(
    r"(?:itl|inter[- ]token|逐间隔).{0,48}?(?:p50|p99|p90|stddev|std|标准差|分位)"
    r"\s*(?:is\s*)?(?:=|:|为|是)?\s*\d",
)
_TERMINAL = frozenset(("succeeded", "failed", "cancelled"))


def _shell() -> dict[str, Any]:
    return {
        "card": CARD,
        "clear": CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "acceptance": ACCEPTANCE,
        "formal_done": False,
        "soft_ok_closes_lr3": False,
        "blocked_on_host_closes_formal": False,
        "eng_allows_blocked_on_host_as_done": False,
        "rs12_soft_ok_redone": False,
        "formula_changed": False,
        "history_rewritten": False,
        "product_bug": False,
        "fix_applied": False,
        "dig_hold": True,
        "fail_rate": None,
        "cancel_rate": None,
        "itl_p50": None,
        "itl_p99": None,
        "itl_stddev": None,
        "new_run_id": None,
        "intervals_ms": None,
        "population_nonzero": False,
        "itl_rebuilt": False,
        "per_interval_persisted": False,
        "event_vs_token_itl_non_bug": True,
        "mismatch_label": "event_vs_token_itl_non_bug",
        "measured": False,
        "not_closed_by": list(NOT_CLOSED_BY),
    }


def _reject(result: dict[str, Any], reason: str) -> dict[str, Any]:
    result.update(
        verdict="rejected",
        reason=reason,
        measured=False,
        population_nonzero=False,
        itl_rebuilt=False,
        per_interval_persisted=False,
        fail_rate=None,
        cancel_rate=None,
        itl_p50=None,
        itl_p99=None,
        itl_stddev=None,
        new_run_id=None,
        intervals_ms=None,
        product_bug=False,
        fix_applied=False,
        formula_changed=False,
        formal_done=False,
        soft_ok_closes_lr3=False,
    )
    return result


def required_live_contrast() -> dict[str, Any]:
    """Pointer at the historical gap. Recording it does not run the contrast."""
    return {
        "role": "required_not_measured",
        "kind": "dedicated_nonzero_fail_cancel_and_per_interval_itl",
        "phrase": STILL_MISSING,
        "executed": False,
        "measured": False,
        "fail_rate": None,
        "cancel_rate": None,
        "itl_p50": None,
        "itl_p99": None,
        "itl_stddev": None,
        "new_run_id": None,
        "what": (
            "One dedicated live contrast with a non-zero fail/cancel population "
            "and persisted output-event intervals whose percentiles and stddev "
            "are rebuilt from that list. RS-12 Soft-OK labels are not this check. "
            "An all-success run is not this check."
        ),
    }


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value != ""
    if isinstance(value, list):
        return len(value) > 0
    if isinstance(value, dict):
        return len(value) > 0
    if isinstance(value, bool):
        return value
    return False


def is_output_event(delta: Any) -> bool:
    """Chat output-event mask from the published vLLM #62341 rule.

    Truthy content, reasoning, reasoning_content, tool_calls, function_call,
    or refusal counts. ``content: ""`` counts only when ``role`` is absent.
    """
    if not isinstance(delta, dict):
        return False
    content = delta.get("content", None)
    if _truthy(content) or (content == "" and "role" not in delta):
        return True
    if _truthy(delta.get("reasoning")) or _truthy(delta.get("reasoning_content")):
        return True
    if _truthy(delta.get("tool_calls")) or _truthy(delta.get("function_call")):
        return True
    return _truthy(delta.get("refusal"))


def _in_band_error(obj: Mapping[str, Any]) -> bool:
    if "error" in obj and obj.get("error") is not None:
        return True
    return obj.get("object") == "error"


def _exact(value: Any) -> Decimal | None:
    if isinstance(value, bool) or isinstance(value, float):
        return None
    if isinstance(value, int):
        parsed = Decimal(value)
    elif isinstance(value, str):
        try:
            parsed = Decimal(value)
        except InvalidOperation:
            return None
    else:
        return None
    if not parsed.is_finite():
        return None
    return parsed


def _public(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, float) and value != value:
        return None
    return format(Decimal(str(value)), "f")


def _counts(capture: Mapping[str, Any]) -> tuple[int, int, int, int] | None:
    values = []
    for key in ("admitted", "succeeded", "failed", "cancelled"):
        value = capture.get(key)
        if type(value) is not int or value < 0:
            return None
        values.append(value)
    admitted, succeeded, failed, cancelled = values
    if succeeded + failed + cancelled != admitted or admitted < 1:
        return None
    return admitted, succeeded, failed, cancelled


def _run_id(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if len(text) < 8 or not text.startswith("run-"):
        return None
    if any(character.isspace() for character in text):
        return None
    return text


def _intervals(capture: Mapping[str, Any]) -> list[str] | None:
    raw = capture.get("intervals_ms")
    if raw is None:
        return []
    if not isinstance(raw, list):
        return None
    values = []
    for item in raw:
        parsed = _exact(item)
        if parsed is None or parsed < 0:
            return None
        values.append(format(parsed, "f"))
    return values


def intervals_ms_from_stamps(stamps: list[Any]) -> list[str] | None:
    """Exact millisecond gaps between integer nanosecond receive stamps."""
    if not isinstance(stamps, list):
        return None
    gaps = []
    for previous, current in zip(stamps, stamps[1:]):
        if type(previous) is not int or type(current) is not int or current < previous:
            return None
        gaps.append(format(Decimal(current - previous) / Decimal(1_000_000), "f"))
    return gaps


def rebuild_itl(intervals_ms: list[str]) -> dict[str, Any]:
    """Rebuild p50, p99, and sample stddev from persisted event intervals.

    Uses DuckDB ``quantile_disc`` and ``stddev_samp``, the same pair the
    metrics plugin uses for distribution rows. Fewer than two intervals do
    not produce percentiles or a stddev.
    """
    rebuilt = {
        "itl_p50": None,
        "itl_p99": None,
        "itl_stddev": None,
        "itl_n": len(intervals_ms),
        "itl_rebuilt": False,
        "statistic": "duckdb_quantile_disc_stddev_samp",
        "reason": None,
    }
    if len(intervals_ms) < 2:
        rebuilt["reason"] = "insufficient_samples" if intervals_ms else "itl_interval_not_persisted"
        return rebuilt
    import duckdb

    connection = duckdb.connect(database=":memory:")
    connection.execute("create table itl(value double)")
    connection.executemany(
        "insert into itl values (cast(? as double))", [(item,) for item in intervals_ms]
    )
    count, _mean, stddev, quantiles = connection.execute(
        "select count(*), avg(value), stddev_samp(value), quantile_disc(value, [0.50, 0.99]) from itl"
    ).fetchone()
    points = list(quantiles) if quantiles is not None else []
    p50 = _public(points[0]) if len(points) > 0 else None
    p99 = _public(points[1]) if len(points) > 1 else None
    std = _public(stddev)
    rebuilt.update(itl_n=int(count), itl_p50=p50, itl_p99=p99, itl_stddev=std)
    if p50 is None or p99 is None or std is None:
        rebuilt["reason"] = "insufficient_samples"
        return rebuilt
    rebuilt["itl_rebuilt"] = True
    return rebuilt


def _prose(capture: Mapping[str, Any]) -> str:
    text = " ".join(str(capture.get(key) or "") for key in _TEXT_FIELDS).casefold()
    for phrase in sorted(_HONEST, key=len, reverse=True):
        text = text.replace(phrase.casefold(), " ")
    return text


def _scope(capture: Mapping[str, Any]) -> str | None:
    if capture.get("formula_changed") is True or capture.get("change_formula") is True:
        return "formula_change_out"
    if capture.get("shrink_core") is True:
        return "soft_core_shrink_out"
    if capture.get("reopen_dig") is True or capture.get("dig") is True:
        return "dig_hold"
    if capture.get("rewrite_history") is True:
        return "history_rewrite_forbidden"
    if capture.get("redo_rs12") is True or capture.get("rs12_soft_ok_redone") is True:
        return "rs12_soft_ok_is_not_live"
    bug = (
        capture.get("product_bug") is True
        or capture.get("fix_mismatch") is True
        or capture.get("treat_mismatch_as_bug") is True
    )
    if bug:
        return "mismatch_is_not_a_product_bug"
    return None


def _has_rate_claim(capture: Mapping[str, Any], text: str) -> bool:
    if any(key in capture and capture.get(key) is not None for key in _RATE_KEYS):
        return True
    if any(marker in text for marker in _RATE_WORDS):
        return True
    return _RATE_NUMBER.search(text) is not None


def _has_itl_claim(capture: Mapping[str, Any], text: str) -> bool:
    if any(key in capture and capture.get(key) is not None for key in _ITL_KEYS):
        return True
    if any(marker in text for marker in _ITL_WORDS):
        return True
    return _ITL_NUMBER.search(text) is not None


def record_live_contrast(capture: Mapping[str, Any] | None) -> dict[str, Any]:
    """Expose one live contrast, or reject a non-live claim."""
    result = _shell()
    if not isinstance(capture, Mapping) or not capture:
        result.update(verdict="unobserved", reason="no_live_capture")
        return result
    source = capture.get("source")
    if source != "live":
        return _reject(result, _NOT_LIVE.get(source, "source_is_not_live"))
    if capture.get("estimated") is True:
        return _reject(result, "estimate_is_not_measured")
    scoped = _scope(capture)
    if scoped is not None:
        return _reject(result, scoped)
    text = _prose(capture)
    if any(marker in text for marker in _BUG_WORDS):
        return _reject(result, "mismatch_is_not_a_product_bug")
    if any(marker in text for marker in _CLOSE_WORDS):
        return _reject(result, "blocked_on_host_does_not_close")
    counts = _counts(capture)
    intervals = _intervals(capture)
    population = counts is not None and (counts[2] + counts[3]) >= 1
    if counts is None and _has_rate_claim(capture, text):
        return _reject(result, "invented_fail_cancel_rate")
    if intervals is None:
        return _reject(result, "itl_not_exact")
    if not population and _has_rate_claim(capture, text):
        return _reject(result, "invented_fail_cancel_rate")
    if not intervals and _has_itl_claim(capture, text):
        return _reject(result, "invented_itl")
    if any(marker in text for marker in _DONE_WORDS):
        return _reject(result, "success_only_is_not_fail_cancel_done")
    if capture.get("reproduced") is False or capture.get("contrast_reproduced") is False:
        result.update(verdict="not_reproduced", reason="dedicated_contrast_not_reproduced")
        return result
    if counts is None and not intervals:
        result.update(
            verdict="fail_cancel_contrast_pending",
            reason="fail_cancel_contrast_pending",
            population_label="fail_cancel_contrast_pending",
            itl_label="itl_interval_not_persisted",
        )
        return result
    run_id = _run_id(capture.get("run_id"))
    needs_id = population or len(intervals) >= 2
    if needs_id and run_id is None:
        return _reject(result, "new_run_id_required")
    rates = (None, None)
    if population and counts is not None:
        admitted, _succeeded, failed, cancelled = counts
        rates = (
            format(Decimal(failed) / Decimal(admitted), "f"),
            format(Decimal(cancelled) / Decimal(admitted), "f"),
        )
        for key, expected in (("fail_rate", rates[0]), ("cancel_rate", rates[1])):
            if key in capture and capture.get(key) is not None:
                declared = _exact(capture.get(key))
                if declared is None or format(declared, "f") != expected:
                    return _reject(result, "declared_rate_disagrees")
    rebuilt = rebuild_itl(intervals) if intervals else rebuild_itl([])
    if rebuilt["itl_rebuilt"]:
        for key in ("itl_p50", "itl_p99", "itl_stddev"):
            if key in capture and capture.get(key) is not None:
                declared = _exact(capture.get(key))
                if declared is None or format(declared, "f") != rebuilt[key]:
                    return _reject(result, "declared_itl_disagrees")
    elif _has_itl_claim(capture, text):
        return _reject(result, "invented_itl")
    full = population and rebuilt["itl_rebuilt"]
    if full:
        verdict = "live_contrast_recorded"
    elif population:
        verdict = "fail_cancel_recorded_itl_pending"
    elif rebuilt["itl_rebuilt"]:
        verdict = "itl_rebuilt_population_pending"
    else:
        verdict = "fail_cancel_contrast_pending"
    result.update(
        verdict=verdict,
        measured=full,
        population_nonzero=population,
        itl_rebuilt=rebuilt["itl_rebuilt"],
        per_interval_persisted=bool(intervals),
        fail_rate=rates[0],
        cancel_rate=rates[1],
        itl_p50=rebuilt["itl_p50"],
        itl_p99=rebuilt["itl_p99"],
        itl_stddev=rebuilt["itl_stddev"],
        itl_n=rebuilt["itl_n"],
        itl_statistic=rebuilt["statistic"],
        itl_reason=rebuilt["reason"],
        new_run_id=run_id if population or rebuilt["itl_rebuilt"] else None,
        intervals_ms=list(intervals) if intervals else None,
        interval_kind="event_itl",
        event_itl_denominator="N_events−1",
        token_itl_denominator="completion_tokens−1",
        population_denominator="succeeded+failed+cancelled",
        population_label=(
            "live_nonzero_fail_cancel" if population else "fail_cancel_contrast_pending"
        ),
        itl_label="itl_intervals_rebuilt"
        if rebuilt["itl_rebuilt"]
        else "itl_interval_not_persisted",
        model=capture.get("model") if isinstance(capture.get("model"), str) else None,
        cancel_kind=capture.get("cancel_kind")
        if isinstance(capture.get("cancel_kind"), str)
        else None,
        fail_kind=capture.get("fail_kind") if isinstance(capture.get("fail_kind"), str) else None,
        admitted=counts[0] if counts else None,
        succeeded=counts[1] if counts else None,
        failed=counts[2] if counts else None,
        cancelled=counts[3] if counts else None,
    )
    return result


def _chat_body(model: str) -> dict[str, Any]:
    return {
        "model": model,
        "messages": [{"role": "user", "content": "Count from 1 to 12, one number per line."}],
        "max_tokens": 32,
        "temperature": 0,
        "stream": True,
    }


def _delta(obj: Any) -> dict[str, Any] | None:
    if not isinstance(obj, dict):
        return None
    choices = obj.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return None
    delta = choices[0].get("delta")
    return delta if isinstance(delta, dict) else None


def _read_chat(response: Any, cancel_after_events: int | None) -> dict[str, Any]:
    status = getattr(response, "status", 200)
    if isinstance(status, int) and status >= 400:
        return {"outcome": "failed", "http_status": status, "events_ns": []}
    events: list[int] = []
    saw_done = False
    raw: list[bytes] = []
    while True:
        line = response.readline()
        received = time.monotonic_ns()
        if not line:
            break
        raw.append(line)
        text = line.decode("utf-8", "replace").strip()
        if not text.startswith("data:"):
            continue
        payload = text[5:].strip()
        if payload == "[DONE]":
            saw_done = True
            break
        try:
            obj = json.loads(payload)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and _in_band_error(obj):
            return {"outcome": "failed", "http_status": status, "events_ns": events}
        if is_output_event(_delta(obj)):
            events.append(received)
            if cancel_after_events is not None and len(events) >= cancel_after_events:
                return {"outcome": "cancelled", "http_status": status, "events_ns": events}
    if not events and not saw_done:
        blob = b"".join(raw).strip()
        if blob:
            try:
                obj = json.loads(blob.decode("utf-8"))
            except (UnicodeError, json.JSONDecodeError):
                obj = None
            if isinstance(obj, dict) and _in_band_error(obj):
                return {"outcome": "failed", "http_status": status, "events_ns": []}
        return {"outcome": "incomplete", "http_status": status, "events_ns": []}
    if events or saw_done:
        return {"outcome": "succeeded", "http_status": status, "events_ns": events}
    return {"outcome": "incomplete", "http_status": status, "events_ns": []}


class UrllibTransport:
    """Direct HTTP. No proxy, so a Tailscale address is not sent elsewhere."""

    def __init__(
        self, *, probe_timeout: float = PROBE_TIMEOUT_S, chat_timeout: float = CHAT_TIMEOUT_S
    ):
        self.probe_timeout = probe_timeout
        self.chat_timeout = chat_timeout
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def models(self, base_url: str) -> dict[str, Any]:
        request = urllib.request.Request(
            base_url.rstrip("/") + "/v1/models",
            headers={"Accept": "application/json"},
            method="GET",
        )
        with self._opener.open(request, timeout=self.probe_timeout) as response:
            status = getattr(response, "status", 200)
            raw = response.read()
        model_ids: list[str] = []
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            payload = None
        data = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]:
                    model_ids.append(item["id"])
        return {"status": status, "model_ids": model_ids}

    def chat(
        self, base_url: str, body: Mapping[str, Any], *, cancel_after_events: int | None
    ) -> dict[str, Any]:
        request = urllib.request.Request(
            base_url.rstrip("/") + "/v1/chat/completions",
            data=json.dumps(dict(body)).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "text/event-stream"},
            method="POST",
        )
        try:
            with self._opener.open(request, timeout=self.chat_timeout) as response:
                return _read_chat(response, cancel_after_events)
        except urllib.error.HTTPError as exc:
            return {"outcome": "failed", "http_status": exc.code, "events_ns": []}
        except (OSError, urllib.error.URLError, TimeoutError):
            return {"outcome": "unreachable", "http_status": None, "events_ns": []}


def _new_run_id() -> str:
    return "run-" + secrets.token_hex(6)


def _capture_from_outcomes(
    outcomes: list[Mapping[str, Any]],
    *,
    run_id: str,
    model: str,
) -> dict[str, Any]:
    succeeded = failed = cancelled = 0
    intervals: list[str] = []
    for item in outcomes:
        outcome = item.get("outcome")
        if outcome == "succeeded":
            succeeded += 1
            parsed = intervals_ms_from_stamps(list(item.get("events_ns") or []))
            if parsed:
                intervals.extend(parsed)
        elif outcome == "failed":
            failed += 1
        elif outcome == "cancelled":
            cancelled += 1
    return {
        "source": "live",
        "run_id": run_id,
        "model": model,
        "admitted": succeeded + failed + cancelled,
        "succeeded": succeeded,
        "failed": failed,
        "cancelled": cancelled,
        "intervals_ms": intervals,
        "cancel_kind": "client_abort_after_first_output_event",
        "fail_kind": "dedicated_unknown_model",
        "interval_kind": "event_itl",
        "persistence": "persisted_interval_list",
    }


def run_contrast(base_url: str, model_ids: list[str], transport: Any) -> dict[str, Any]:
    """Send the dedicated cohort. Returns a live record, possibly partial."""
    model = EXPECTED_MODEL if EXPECTED_MODEL in model_ids else model_ids[0]
    plan: list[tuple[dict[str, Any], int | None]] = []
    for _ in range(SUCCESS_REQUESTS):
        plan.append((_chat_body(model), None))
    for _ in range(CANCEL_REQUESTS):
        plan.append((_chat_body(model), 1))
    plan.append((_chat_body(UNKNOWN_MODEL), None))
    outcomes = []
    run_id = None
    for body, cancel_after in plan:
        item = transport.chat(base_url, body, cancel_after_events=cancel_after)
        if item.get("outcome") in _TERMINAL:
            if run_id is None:
                run_id = _new_run_id()
            outcomes.append(item)
    if run_id is None:
        result = _shell()
        result.update(verdict="unobserved", reason="no_terminal_outcome", model=model)
        return result
    capture = _capture_from_outcomes(outcomes, run_id=run_id, model=model)
    recorded = record_live_contrast(capture)
    recorded["model_expected_present"] = EXPECTED_MODEL in model_ids
    return recorded


def _service(base_url: str | None) -> dict[str, Any]:
    return {
        "soft_ok": True,
        "soft_ok_closes_lr3": False,
        "blocked_on_host_closes_formal": False,
        "clear": CLEAR,
        "acceptance": ACCEPTANCE,
        "formal_done": False,
        "fail_rate": None,
        "cancel_rate": None,
        "itl_p50": None,
        "itl_p99": None,
        "itl_stddev": None,
        "new_run_id": None,
        "live_fail_cancel_run": False,
        "endpoint": base_url,
        "product_bug": False,
    }


def attempt_live(
    base_url: str | None = None,
    *,
    transport: Any = None,
    execute: bool = True,
) -> dict[str, Any]:
    """Probe the host and optionally run the dedicated contrast."""
    service = _service(base_url)
    if not base_url:
        service.update(mode=BLOCKED, label=BLOCKED, reason="no_host_requested")
        return {"service": service, "live": None}
    client = transport if transport is not None else UrllibTransport()
    try:
        found = client.models(base_url)
    except (OSError, urllib.error.URLError, TimeoutError):
        service.update(mode=BLOCKED, label=BLOCKED, reason="host_unavailable")
        return {"service": service, "live": None}
    status = found.get("status") if isinstance(found, Mapping) else None
    model_ids = list(found.get("model_ids") or []) if isinstance(found, Mapping) else []
    if status != 200:
        service.update(mode=BLOCKED, label=BLOCKED, reason="service_down", http_status=status)
        return {"service": service, "live": None}
    if not execute:
        service.update(
            mode="service_up",
            label="live_contrast_not_executed",
            reason="live_contrast_not_executed",
        )
        return {"service": service, "live": None}
    if not model_ids:
        service.update(
            mode="service_up", label="live_contrast_not_executed", reason="model_id_unavailable"
        )
        return {"service": service, "live": None}
    live = run_contrast(base_url, model_ids, client)
    service.update(
        mode="service_up",
        label=live.get("verdict"),
        reason=live.get("reason") or live.get("verdict"),
        executed=True,
        new_run_id=live.get("new_run_id"),
        live_fail_cancel_run=live.get("verdict") == "live_contrast_recorded",
    )
    return {"service": service, "live": live}


def _top_level(live: Mapping[str, Any] | None) -> dict[str, Any]:
    if not live:
        return {}
    return {
        "fail_rate": live.get("fail_rate"),
        "cancel_rate": live.get("cancel_rate"),
        "itl_p50": live.get("itl_p50"),
        "itl_p99": live.get("itl_p99"),
        "itl_stddev": live.get("itl_stddev"),
        "new_run_id": live.get("new_run_id"),
        "intervals_ms": live.get("intervals_ms"),
        "population_nonzero": live.get("population_nonzero", False),
        "itl_rebuilt": live.get("itl_rebuilt", False),
        "evidence_recorded": live.get("verdict") == "live_contrast_recorded",
    }


def _outcome(service: Mapping[str, Any], live: Mapping[str, Any] | None) -> str:
    verdict = live.get("verdict") if live else None
    if verdict in {
        "live_contrast_recorded",
        "fail_cancel_recorded_itl_pending",
        "itl_rebuilt_population_pending",
        "rejected",
        "not_reproduced",
    }:
        return str(verdict)
    reason = service.get("reason")
    if reason == "live_contrast_not_executed":
        return "live_contrast_not_executed"
    if reason in {"no_host_requested", "host_unavailable", "service_down"}:
        return BLOCKED
    if verdict:
        return str(verdict)
    return "fail_cancel_contrast_pending"


def build_report(
    text: str,
    *,
    base_url: str | None = None,
    transport: Any = None,
    capture: Mapping[str, Any] | None = None,
    execute: bool = False,
) -> dict[str, Any]:
    """Cite the open fail/cancel row. A capture or live attempt does not rewrite it."""
    present = OPEN_ROW in text and KEPT_PHRASE in text and STILL_MISSING in text
    if capture is not None:
        attempt = attempt_live(base_url, transport=transport, execute=False)
        live = record_live_contrast(capture)
    else:
        attempt = attempt_live(base_url, transport=transport, execute=execute)
        live = attempt["live"]
    service = attempt["service"]
    copied = _top_level(live)
    return {
        "card": CARD,
        "wave": WAVE,
        "tip": TIP,
        "clear": CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "outcome": _outcome(service, live),
        "acceptance": ACCEPTANCE,
        "formal_done": False,
        "soft_ok": not (copied.get("population_nonzero") or copied.get("itl_rebuilt")),
        "soft_ok_label": service.get("label"),
        "soft_ok_closes_lr3": False,
        "blocked_on_host_closes_formal": False,
        "eng_allows_blocked_on_host_as_done": False,
        "rs12_soft_ok_redone": False,
        "rs12_clear": RS12_CLEAR,
        "history_rewritten": False,
        "formula_changed": False,
        "product_bug": False,
        "fix_applied": False,
        "dig_hold": True,
        "wave2_reopened": False,
        "published_all_success_is_this_contrast": False,
        "event_vs_token_itl_non_bug": True,
        "mismatch_label": "event_vs_token_itl_non_bug",
        "scope": "LR-3/W3-3",
        "excluded": [
            "W3-4",
            "W3-5",
            "W3-6",
            "W3-7",
            "dig",
            "homepage",
            "#91",
            "wave-2 reopen",
            "cobalt",
            "obs re-measure",
            "RS-12 redo",
            "LR-1",
            "LR-2",
        ],
        "gap": GAP,
        "gap_row_present": present,
        "kept_published_summary": KEPT_PHRASE,
        "still_missing": STILL_MISSING,
        "not_closed_by": list(NOT_CLOSED_BY),
        "live_base_url": LIVE_BASE_URL,
        "base_url": base_url,
        "required_live_contrast": required_live_contrast(),
        "service": service,
        "live": live,
        "fail_rate": copied.get("fail_rate"),
        "cancel_rate": copied.get("cancel_rate"),
        "itl_p50": copied.get("itl_p50"),
        "itl_p99": copied.get("itl_p99"),
        "itl_stddev": copied.get("itl_stddev"),
        "new_run_id": copied.get("new_run_id"),
        "intervals_ms": copied.get("intervals_ms"),
        "population_nonzero": copied.get("population_nonzero", False),
        "itl_rebuilt": copied.get("itl_rebuilt", False),
        "evidence_recorded": copied.get("evidence_recorded", False),
        "citations": CITATIONS,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="LR-3 live fail/cancel and per-interval ITL report"
    )
    parser.add_argument("--comparison", type=Path, default=DEFAULT_COMPARISON)
    parser.add_argument("--base-url", default=LIVE_BASE_URL)
    parser.add_argument("--capture", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument(
        "--no-execute",
        action="store_true",
        help="Probe only. Do not send the dedicated contrast.",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    capture = None
    if args.capture is not None:
        capture = json.loads(args.capture.read_text(encoding="utf-8"))
        if not isinstance(capture, dict):
            raise SystemExit("capture JSON must be an object")
    report = build_report(
        args.comparison.read_text(encoding="utf-8"),
        base_url=args.base_url,
        capture=capture,
        execute=not args.no_execute and capture is None,
    )
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    summary = {
        "clear": report["clear"],
        "outcome": report["outcome"],
        "acceptance": report["acceptance"],
        "formal_done": report["formal_done"],
        "soft_ok_closes_lr3": report["soft_ok_closes_lr3"],
        "dig_hold": report["dig_hold"],
        "rs12_soft_ok_redone": report["rs12_soft_ok_redone"],
        "base_url": report["base_url"],
        "fail_rate": report["fail_rate"],
        "cancel_rate": report["cancel_rate"],
        "itl_p50": report["itl_p50"],
        "itl_p99": report["itl_p99"],
        "itl_stddev": report["itl_stddev"],
        "new_run_id": report["new_run_id"],
        "service": report["service"].get("reason"),
    }
    if args.output is None:
        print(payload, end="")
    else:
        args.output.write_text(payload, encoding="utf-8")
        print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
