"""MATRIX Formal: record a seven-tool remasure. Probe only.

The default path calls ``GET /v1/models``. It does not start the seven tools,
does not switch the host from SGLang to vLLM, and does not invent pass rates.
A reviewer capture can record new ``run-matrix-`` ids for the seven-tool
MATRIX on Windows Docker xuanyuan, SGLang then vLLM. ``formal_done`` stays
false. Soft-OK does not close this Formal card.

The 2026-10-28 seven-tool tables stay history. Reusing them, W4-1, Wave-3
Formal residuals, Wave-4, LR, or Codex #116 as this card's proof is refused.
Missing fields stay missing. Null is not zero and not a pass.
``no_host_requested`` is not host-unavailable and is not Formal Soft-OK.
"""

from __future__ import annotations

import argparse
import json
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping


TIP = "93f7ba3904b10c25f80b48e621b896dd6d2427a4"
TIP_SHORT = "93f7ba39"
PARENT_TIP = "539e12501305abcecd2ac2c7e6cd951412a90043"
PARENT_SHORT = "539e1250"
STAMP_BASE = "53bb46cfdba903f90ce08f6c6e0b45db323a9a93"
STAMP_SHORT = "53bb46cf"
CARD = "MATRIX Formal"
CLEAR = "matrix_seven_tools_formal_live"
CLEAR_MEANS = (
    "live Formal seven-tool MATRIX remasure with new run ids prefer "
    "run-matrix-… (host UP preferred); Soft-OK blocked_on_host is honesty "
    "only unless Eng accepts Formal Soft-OK after probed evidence"
)
CLEAR_DOES_NOT_MEAN = (
    "Soft-OK MATRIX alone; invent pass rates; rewrite 2026-10-28 tables; "
    "Soft-OK blocked_on_host / no_host_requested alone while Eng prefers live; "
    "redo W4-1 Formal as this card; dig unlock; homepage/weekly"
)
ACCEPTANCE = "not_yet_accepted"
BLOCKED = "blocked_on_host"
W41_CLEAR = "competitor_random_shared"
LIVE_BASE_URL = "http://100.113.93.11:30000"
SGLANG_IMAGE = "docker.xuanyuan.run/lmsysorg/sglang:latest"
VLLM_IMAGE = "docker.xuanyuan.run/vllm/vllm-openai:latest"
IMAGES = {"sglang": SGLANG_IMAGE, "vllm": VLLM_IMAGE}
ENGINE_ORDER = ("sglang", "vllm")
RUN_PREFIX = "run-matrix-"
PROBE_TIMEOUT_S = 5
HISTORY_HEADING = "## 原始七工具结果"
TOOLS = (
    "perf-benchmark",
    "vllm-bench",
    "sglang-bench",
    "evalscope",
    "aisbench",
    "guidellm",
    "aiperf",
)
INTEGRITY = frozenset(
    ("passed", "failed", "indeterminate", "tool_limit", "missing", "not_in_scope")
)
MEASURED = frozenset(("passed", "failed", "indeterminate", "tool_limit"))
METRIC_KEYS = frozenset(("ttft_ms", "e2e_s", "tpot_ms", "request_rate", "output_rate"))
PASS_RATE_KEYS = frozenset(("pass_rate", "success_rate", "canonical_rate"))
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
LOCK_PATH = "researchy/ac-lock-2026-11-04-matrix-seven-tools-formal-live.md"
LOCK_SHA256 = "d006208197d9368d4bf77573c0b799170dcea5e8e81e075967956d00378ce07c"
NOTION = "https://app.notion.com/p/40e91aaf20ca81098a88d57717c9667f"
REPO = Path(__file__).resolve().parents[1]
DEFAULT_COMPARISON = (
    REPO / "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
)
CITATIONS = {
    "tip": TIP,
    "tip_short": TIP_SHORT,
    "parent_tip": PARENT_TIP,
    "parent_short": PARENT_SHORT,
    "stamp_base": STAMP_BASE,
    "stamp_short": STAMP_SHORT,
    "lock": LOCK_PATH,
    "lock_sha256": LOCK_SHA256,
    "notion": NOTION,
    "comparison": (
        "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
    ),
    "history_heading": HISTORY_HEADING,
    "results": "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
    "sglang_matrix": "benchmarks/real_serving_validation_2026_10_28/sglang_seven_tool_results.md",
    "vllm_matrix": "benchmarks/real_serving_validation_2026_10_28/vllm_seven_tool_results.md",
    "harness": "benchmarks/matrix_seven_tools_formal.py",
    "narrative": "docs/research/matrix-seven-tools-formal-2026-11-04.md",
    "live_host": LIVE_BASE_URL,
    "images": [SGLANG_IMAGE, VLLM_IMAGE],
    "image_order": "sglang_then_vllm",
    "run_id_prefix": RUN_PREFIX,
    "tools": list(TOOLS),
    "adapters": {
        "perf-benchmark": "benchmarks/cross_tool_runners/ours.py",
        "vllm-bench": "benchmarks/cross_tool_runners/vllm.py",
        "sglang-bench": "benchmarks/real_serving_validation_2026_10_28/sglang_native.py",
        "evalscope": "benchmarks/cross_tool_runners/evalscope_aisbench.py",
        "aisbench": "benchmarks/cross_tool_runners/evalscope_aisbench.py",
        "guidellm": "benchmarks/cross_tool_runners/guidellm_aiperf.py",
        "aiperf": "benchmarks/cross_tool_runners/guidellm_aiperf.py",
        "orchestrator": "benchmarks/real_serving_validation_2026_10_28/compare.py",
    },
    "history_only": {
        "wave3_epic_out": "Wave-3 epic OUT「七工具 MATRIX 重跑需另盖章」",
        "w4_1_lock": "researchy/ac-lock-2026-11-01-w4-1-competitor-random-shared.md",
        "w4_1_harness": "benchmarks/competitor_random_shared.py",
        "w4_1_narrative": "docs/research/competitor-random-shared-2026-11-01.md",
        "w4_1_clear": W41_CLEAR,
        "w3_4_lock": "researchy/ac-lock-2026-11-03-w3-4-guidellm-15-16-timing-live.md",
        "w3_5_lock": "researchy/ac-lock-2026-11-03-w3-5-aisbench-stall-waitpoint-live.md",
        "w3_6_lock": "researchy/ac-lock-2026-11-03-w3-6-agentx-fullgraph-context-live.md",
        "w3_7_lock": "researchy/ac-lock-2026-11-03-w3-7-concurrency-steady-tail-live.md",
        "lr1_lock": "researchy/ac-lock-2026-10-30-lr1-ttft-causal.md",
        "lr2_lock": "researchy/ac-lock-2026-10-30-lr2-obs-overhead.md",
        "lr3_lock": "researchy/ac-lock-2026-10-31-lr3-fail-cancel-itl.md",
        "codex116_lock": "researchy/ac-lock-2026-11-04-codex116-obs-host-evidence-honest.md",
        "codex116_harness": "benchmarks/observation_host_evidence.py",
        "codex116_clear": "obs_host_evidence_honest",
        "joseph_formal_ac": (
            "researchy/formal-ac-2026-11-01-joseph-codex-no-host-requested.md"
        ),
        "soft_ok_124": "Soft-OK #124 local-only hygiene; not this Formal remasure",
    },
}
_PRIOR = {
    "matrix": "soft_ok_matrix_is_not_this_formal",
    "soft_ok_matrix": "soft_ok_matrix_is_not_this_formal",
    "seven_tool": "soft_ok_matrix_is_not_this_formal",
    "comparison_tables": "soft_ok_matrix_is_not_this_formal",
    "2026-10-28": "soft_ok_matrix_is_not_this_formal",
    "w4-1": "w4_1_is_not_this_card",
    "w4_1": "w4_1_is_not_this_card",
    "competitor_random_shared": "w4_1_is_not_this_card",
    "w3-4": "wave3_is_not_this_card",
    "w3_4": "wave3_is_not_this_card",
    "w3-5": "wave3_is_not_this_card",
    "w3-6": "wave3_is_not_this_card",
    "w3-7": "wave3_is_not_this_card",
    "wave-3": "wave3_is_not_this_card",
    "wave3": "wave3_is_not_this_card",
    "w4-2": "wave4_is_not_this_card",
    "w4-3": "wave4_is_not_this_card",
    "w4-4": "wave4_is_not_this_card",
    "wave-4": "wave4_is_not_this_card",
    "lr-1": "lr_is_not_this_card",
    "lr1": "lr_is_not_this_card",
    "lr-2": "lr_is_not_this_card",
    "lr2": "lr_is_not_this_card",
    "lr-3": "lr_is_not_this_card",
    "lr3": "lr_is_not_this_card",
    "#116": "codex116_is_not_this_card",
    "codex116": "codex116_is_not_this_card",
    "obs_host_evidence_honest": "codex116_is_not_this_card",
    "dig": "out_of_scope",
    "homepage": "out_of_scope",
    "weekly": "out_of_scope",
    "no_host_requested": "no_host_requested_is_not_formal_proof",
    "blocked_on_host": "blocked_on_host_alone_is_not_formal_proof",
}
_RUN_PREFIX_REFUSAL = (
    ("run-w4-", "w4_1_run_is_not_this_card"),
    ("run-w3-", "wave3_run_is_not_this_card"),
    ("run-cx116-", "codex116_run_is_not_this_card"),
)
_TOOL_ALIASES = {
    "perf-benchmark": "perf-benchmark",
    "ours": "perf-benchmark",
    "perf_benchmark": "perf-benchmark",
    "vllm-bench": "vllm-bench",
    "vllm bench": "vllm-bench",
    "vllm_bench": "vllm-bench",
    "sglang-bench": "sglang-bench",
    "sglang bench": "sglang-bench",
    "sglang_bench": "sglang-bench",
    "evalscope": "evalscope",
    "aisbench": "aisbench",
    "guidellm": "guidellm",
    "aiperf": "aiperf",
}
_ZERO_FLAGS = ("zero_claim", "null_as_zero", "null_as_pass", "matrix_closes_formal")
_ZERO_MARKERS = (
    "pass rate is zero",
    "success rate is zero",
    "null is zero",
    "null is pass",
    "missing is pass",
    "soft-ok matrix closes",
    "通过率已验证",
)
_TEXT_FIELDS = ("conclusion", "note", "verdict", "claim")
_PROBE_KEYS = ("probed_at", "target", "probe_result")


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _host(base_url: str) -> str:
    return base_url.strip().rstrip("/")


def _shell() -> dict[str, Any]:
    return {
        "card": CARD,
        "clear": CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "acceptance": ACCEPTANCE,
        "formal_done": False,
        "formal_soft_ok": False,
        "pass_rate": None,
        "pass_rate_null_is_zero": False,
        "pass_rate_null_is_pass": False,
        "null_metrics_as_zero": False,
        "null_metrics_as_pass": False,
        "matrix_reused_as_formal": False,
        "matrix_numbers_invented": False,
        "history_rewritten": False,
        "w4_1_redone": False,
        "wave3_redone": False,
        "wave4_redone": False,
        "lr_redone": False,
        "codex116_redone": False,
        "formula_changed": False,
        "soft_ok_closes_formal": False,
        "blocked_on_host_closes_formal": False,
        "eng_accepts_soft_ok_formal": False,
        "no_host_requested_is_host_unavailable": False,
        "no_host_requested_is_formal_soft_ok": False,
        "matrix_executed": False,
        "competitors_started": False,
        "image_verified": False,
        "new_run_ids": None,
        "tool_set": None,
        "w4_1_clear": W41_CLEAR,
    }


def _reject(result: dict[str, Any], reason: str) -> dict[str, Any]:
    result.update(
        verdict="rejected",
        reason=reason,
        formal_done=False,
        formal_soft_ok=False,
        pass_rate=None,
        null_metrics_as_zero=False,
        null_metrics_as_pass=False,
        matrix_reused_as_formal=False,
        matrix_numbers_invented=False,
        history_rewritten=False,
        matrix_executed=False,
        competitors_started=False,
        new_run_ids=None,
        tool_set=None,
    )
    return result


def required_host() -> dict[str, Any]:
    """Pointer at the xuanyuan Windows Docker host. Recording it does not probe."""
    return {
        "role": "required_not_measured",
        "kind": "windows_docker",
        "provider": "xuanyuan",
        "executed": False,
        "measured": False,
        "pass_rate": None,
        "formal_done": False,
        "base_url": LIVE_BASE_URL,
        "images": [SGLANG_IMAGE, VLLM_IMAGE],
        "image_order": "sglang_then_vllm",
        "run_id_prefix": RUN_PREFIX,
        "tools": list(TOOLS),
        "what": (
            "Seven-tool MATRIX remasure on Windows Docker xuanyuan, SGLang "
            "image then vLLM, with new run-matrix- ids. A probed miss records "
            "time, target URL, and probe result. no_host_requested is not that "
            "miss. A null pass rate is not zero and not a pass."
        ),
    }


def _claims_false_pass(capture: Mapping[str, Any]) -> bool:
    if any(capture.get(flag) is True for flag in _ZERO_FLAGS):
        return True
    blob = " ".join(str(capture.get(key) or "") for key in _TEXT_FIELDS).lower()
    return any(marker.lower() in blob for marker in _ZERO_MARKERS)


def _pass_rate_present(capture: Mapping[str, Any]) -> bool:
    return any(key in capture and capture.get(key) is not None for key in PASS_RATE_KEYS)


def _windows_docker(capture: Mapping[str, Any]) -> bool:
    host = capture.get("host")
    if host == "windows_docker":
        return True
    return isinstance(host, dict) and host.get("kind") == "windows_docker"


def _tool_name(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    return _TOOL_ALIASES.get(value.strip().casefold())


def _run_problem(run_id: Any, eng_named: bool) -> str | None:
    if not isinstance(run_id, str) or not run_id.strip():
        return "matrix_run_id_required"
    text = run_id.strip()
    if text in PUBLISHED_RUN_IDS:
        return "published_run_is_not_this_formal"
    for prefix, reason in _RUN_PREFIX_REFUSAL:
        if text.startswith(prefix):
            return reason
    if text.startswith(RUN_PREFIX) and len(text) > len(RUN_PREFIX):
        return None
    if eng_named and text.startswith("run-") and len(text) > len("run-"):
        return None
    return "matrix_run_id_required"


def _count(cell: Mapping[str, Any], name: str) -> tuple[int | None, str | None]:
    if name not in cell or cell.get(name) is None:
        return None, None
    value = cell.get(name)
    if type(value) is int and value >= 0:
        return value, None
    return None, "count_not_integer"


def _metric_values(
    cell: Mapping[str, Any],
    integrity: str,
) -> tuple[dict[str, Any] | None, str | None]:
    missing = cell.get("missing")
    if missing is None:
        missing_names: list[str] = []
    elif not isinstance(missing, list):
        return None, "missing_not_a_list"
    else:
        missing_names = []
        for item in missing:
            if not isinstance(item, str) or not item.strip():
                return None, "missing_field_blank"
            missing_names.append(item.strip())
    raw = cell.get("metrics")
    if raw is None:
        if integrity == "passed":
            return None, "unlabeled_metrics"
        return {"missing": missing_names, "values": None}, None
    if not isinstance(raw, Mapping):
        return None, "metrics_not_an_object"
    values: dict[str, int | float | None] = {}
    missing_set = set(missing_names)
    for key, value in raw.items():
        if key in PASS_RATE_KEYS:
            if value is not None:
                return None, "invented_pass_rate"
            continue
        if key not in METRIC_KEYS:
            return None, "metric_not_in_contract"
        if value is None:
            if key not in missing_set:
                return None, "metric_unlabeled_null"
            values[key] = None
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None, "metric_not_number"
        if key in missing_set:
            if value == 0:
                return None, "null_metric_is_not_zero"
            return None, "missing_field_has_value"
        if integrity in {"missing", "not_in_scope"}:
            if value == 0:
                return None, "null_metric_is_not_zero"
            return None, "missing_is_not_measured"
        values[key] = value
    if integrity == "passed":
        unlabeled = [key for key in METRIC_KEYS if key not in values and key not in missing_set]
        if unlabeled or any(values.get(key) is None for key in values):
            return None, "missing_is_not_pass" if any(
                values.get(key) is None for key in values
            ) else "unlabeled_metrics"
    return {"missing": missing_names, "values": values}, None


def _parse_cell(
    cell: Mapping[str, Any],
    *,
    eng_named: bool,
    scoped_by_eng: bool,
) -> tuple[dict[str, Any] | None, str | None]:
    tool = _tool_name(cell.get("tool"))
    if tool is None:
        return None, "tool_not_in_contract"
    integrity = cell.get("integrity")
    if integrity not in INTEGRITY:
        return None, "integrity_not_in_contract"
    for key in PASS_RATE_KEYS:
        if key in cell and cell.get(key) is not None:
            return None, "invented_pass_rate"
    parsed, metric_reason = _metric_values(cell, integrity)
    if metric_reason or parsed is None:
        return None, metric_reason or "metrics_not_an_object"
    succeeded, succeeded_reason = _count(cell, "succeeded")
    if succeeded_reason:
        return None, succeeded_reason
    failed, failed_reason = _count(cell, "failed")
    if failed_reason:
        return None, failed_reason
    if integrity == "not_in_scope":
        documented = cell.get("documented_as")
        if not scoped_by_eng:
            return None, "eng_scope_required"
        if not isinstance(documented, str) or not documented.strip():
            return None, "gap_not_documented"
        if cell.get("run_id") not in (None, "") or succeeded is not None or failed is not None:
            return None, "not_in_scope_is_not_measured"
        if parsed["values"]:
            return None, "not_in_scope_is_not_measured"
        return {
            "tool": tool,
            "integrity": integrity,
            "run_id": None,
            "succeeded": None,
            "failed": None,
            "missing": parsed["missing"],
            "metrics": None,
            "documented_as": documented.strip(),
        }, None
    if integrity == "missing":
        if cell.get("run_id") not in (None, "") or succeeded is not None or failed is not None:
            if succeeded == 0 or failed == 0:
                return None, "null_metric_is_not_zero"
            return None, "missing_is_not_measured"
        return {
            "tool": tool,
            "integrity": integrity,
            "run_id": None,
            "succeeded": None,
            "failed": None,
            "missing": parsed["missing"],
            "metrics": None,
            "documented_as": None,
        }, None
    if integrity == "passed" and (succeeded is None or failed is None or parsed["missing"]):
        return None, "passed_requires_counts" if succeeded is None or failed is None else (
            "missing_is_not_pass"
        )
    problem = _run_problem(cell.get("run_id"), eng_named)
    if problem is not None:
        return None, problem
    return {
        "tool": tool,
        "integrity": integrity,
        "run_id": str(cell.get("run_id")).strip(),
        "succeeded": succeeded,
        "failed": failed,
        "missing": parsed["missing"],
        "metrics": parsed["values"],
        "documented_as": None,
    }, None


def _conditions(capture: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    model = capture.get("model")
    if not isinstance(model, str) or not model.strip():
        return None, "model_required"
    concurrency = capture.get("concurrency")
    if type(concurrency) is not int or concurrency <= 0:
        return None, "concurrency_required"
    eos = capture.get("eos")
    if not isinstance(eos, str) or not eos.strip():
        return None, "eos_unlabeled"
    output_cap = capture.get("output_cap")
    if type(output_cap) is not int or output_cap <= 0:
        return None, "output_cap_unlabeled"
    window = capture.get("metric_window")
    if not isinstance(window, str) or not window.strip():
        return None, "metric_window_unlabeled"
    return {
        "model": model.strip(),
        "concurrency": concurrency,
        "eos": eos.strip(),
        "output_cap": output_cap,
        "metric_window": window.strip(),
    }, None


def _expected_engines(capture: Mapping[str, Any]) -> tuple[tuple[str, ...], str | None]:
    scope = capture.get("engine_scope")
    if scope in (None, ""):
        return ENGINE_ORDER, None
    if scope not in ENGINE_ORDER:
        return (), "engine_scope_mismatch"
    if capture.get("scoped_by") != "eng":
        return (), "eng_scope_required"
    return (scope,), None


def _parse_engines(
    capture: Mapping[str, Any],
) -> tuple[list[dict[str, Any]] | None, str | None]:
    expected, scope_reason = _expected_engines(capture)
    if scope_reason:
        return None, scope_reason
    rows = capture.get("engines")
    if not isinstance(rows, list) or len(rows) != len(expected):
        return None, "sglang_then_vllm_required" if len(expected) == 2 else "engine_scope_mismatch"
    eng_named = capture.get("eng_named") is True
    scoped_by_eng = capture.get("scoped_by") == "eng"
    parsed: list[dict[str, Any]] = []
    for engine_name, row in zip(expected, rows, strict=True):
        if not isinstance(row, Mapping) or row.get("engine") != engine_name:
            return None, "sglang_then_vllm_required" if len(expected) == 2 else (
                "engine_scope_mismatch"
            )
        if row.get("image") != IMAGES[engine_name]:
            return None, "image_not_xuanyuan"
        tools = row.get("tools")
        if not isinstance(tools, list):
            return None, "tools_required"
        cells: list[dict[str, Any]] = []
        seen: set[str] = set()
        for cell in tools:
            if not isinstance(cell, Mapping):
                return None, "tools_required"
            item, reason = _parse_cell(cell, eng_named=eng_named, scoped_by_eng=scoped_by_eng)
            if reason or item is None:
                return None, reason or "tools_required"
            if item["tool"] in seen:
                return None, "duplicate_tool"
            seen.add(item["tool"])
            cells.append(item)
        if seen != set(TOOLS):
            return None, "tool_omitted"
        measured = [item["tool"] for item in cells if item["integrity"] in MEASURED]
        if not measured:
            return None, "empty_matrix"
        parsed.append({
            "engine": engine_name,
            "image": IMAGES[engine_name],
            "tools": cells,
        })
    gap_sets = {
        tuple(sorted(
            item["tool"] for item in engine["tools"] if item["integrity"] == "not_in_scope"
        ))
        for engine in parsed
    }
    if len(gap_sets) != 1:
        return None, "tool_set_mismatch"
    run_ids = [
        item["run_id"]
        for engine in parsed
        for item in engine["tools"]
        if item["run_id"]
    ]
    if len(run_ids) != len(set(run_ids)):
        return None, "distinct_run_ids_required"
    return parsed, None


def _probe_triple(record: Mapping[str, Any]) -> dict[str, str] | None:
    values = [record.get(key) for key in _PROBE_KEYS]
    if not all(isinstance(value, str) and value.strip() for value in values):
        return None
    probed_at, target, probe_result = (str(value).strip() for value in values)
    if not (target.startswith("http://") or target.startswith("https://")):
        return None
    return {"probed_at": probed_at, "target": target, "probe_result": probe_result}


def _has_matrix(capture: Mapping[str, Any]) -> bool:
    return isinstance(capture.get("engines"), list)


class UrllibTransport:
    """Direct HTTP. No proxy, so a Tailscale address is not sent elsewhere."""

    def __init__(self, *, timeout: float = PROBE_TIMEOUT_S):
        self.timeout = timeout
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def open(self, url: str) -> dict[str, Any]:
        request = urllib.request.Request(
            url, headers={"Accept": "application/json"}, method="GET"
        )
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                status = int(getattr(response, "status", 200))
                response.read(256)
                return {"status": status, "error": None}
        except urllib.error.HTTPError as exc:
            return {"status": int(exc.code), "error": None}
        except (OSError, urllib.error.URLError, TimeoutError) as exc:
            reason = getattr(exc, "reason", None)
            if reason is None or isinstance(reason, str):
                detail = str(reason if reason is not None else exc)
            else:
                detail = type(reason).__name__ if not str(reason) else str(reason)
            return {"status": None, "error": f"{type(exc).__name__}: {detail}"[:200]}


def probe_host(
    base_url: str | None = None,
    *,
    transport: Any = None,
    clock: Callable[[], str] | None = None,
) -> dict[str, Any]:
    """Probe one models URL. Never starts the seven-tool MATRIX."""
    service: dict[str, Any] = {
        "mode": "unconfigured",
        "reason": "no_host_requested",
        "probed": False,
        "probed_at": None,
        "target": None,
        "probe_result": None,
        "label": BLOCKED,
        "formal_done": False,
        "formal_soft_ok": False,
        "pass_rate": None,
        "new_run_ids": None,
        "matrix_executed": False,
        "competitors_started": False,
        "endpoint": None,
        "host_unavailable": False,
    }
    if base_url is None or not str(base_url).strip():
        return service
    target = _host(str(base_url)) + "/v1/models"
    probed_at = (clock or _now)()
    client = transport if transport is not None else UrllibTransport()
    try:
        opened = client.open(target)
    except urllib.error.HTTPError as exc:
        opened = {"status": int(exc.code), "error": None}
    except (OSError, urllib.error.URLError, TimeoutError) as exc:
        opened = {"status": None, "error": f"{type(exc).__name__}: {exc}"[:200]}
    if not isinstance(opened, Mapping):
        opened = {"status": None, "error": "probe_failed"}
    status = opened.get("status")
    error = opened.get("error")
    if error or status is None:
        probe_result = error if isinstance(error, str) and error.strip() else "probe_failed"
        reason = "host_unavailable"
        mode = BLOCKED
    elif status != 200:
        probe_result = f"http_{status}"
        reason = "service_down"
        mode = BLOCKED
    else:
        probe_result = "http_200"
        reason = "live_contrast_not_executed"
        mode = "service_up"
    service.update(
        mode=mode,
        reason=reason,
        probed=True,
        probed_at=probed_at,
        target=target,
        probe_result=probe_result,
        label=BLOCKED if reason != "live_contrast_not_executed" else reason,
        endpoint=_host(str(base_url)),
        host_unavailable=reason == "host_unavailable",
    )
    return service


def assess_capture(capture: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Accept one live MATRIX record or an honest residual. Refuse reused history."""
    if capture is None:
        return None
    result = _shell()
    if not isinstance(capture, Mapping):
        return _reject(result, "capture_not_object")
    if (
        capture.get("formal_done") is True
        or capture.get("formal_soft_ok") is True
        or capture.get("acceptance") == "accepted"
    ):
        return _reject(result, "formal_done_refused")
    if capture.get("history_rewritten") is True or capture.get("rewrite_tables") is True:
        return _reject(result, "history_rewrite_refused")
    reason = capture.get("reason")
    marks_unavailable = capture.get("host_unavailable") is True or reason == "host_unavailable"
    if reason == "no_host_requested" and marks_unavailable:
        return _reject(result, "no_host_requested_is_not_host_unavailable")
    source = capture.get("source")
    if source in _PRIOR or capture.get("reused_matrix") is True:
        return _reject(result, _PRIOR.get(source, "soft_ok_matrix_is_not_this_formal"))
    if _pass_rate_present(capture):
        return _reject(result, "invented_pass_rate")
    if _claims_false_pass(capture):
        return _reject(result, "null_is_not_pass")
    if source == "no_host_requested" or (
        reason == "no_host_requested" and not _has_matrix(capture)
    ):
        return _reject(result, "no_host_requested_is_not_formal_proof")
    if capture.get("eng_accepts_soft_ok_formal") is True and not _has_matrix(capture):
        return _reject(result, "eng_accept_does_not_close_formal")
    if (source == "host_unavailable" or reason == "host_unavailable") and not _has_matrix(capture):
        triple = _probe_triple(capture)
        if triple is None:
            return _reject(result, "host_unavailable_requires_probe")
        result.update(
            verdict="probed_blocked",
            reason="host_unavailable",
            host_unavailable=triple,
        )
        return result
    if capture.get("not_reproduced") is True:
        if source != "live":
            return _reject(result, "not_reproduced_requires_live_provenance")
        if _has_matrix(capture) or _pass_rate_present(capture):
            return _reject(result, "not_reproduced_has_no_matrix")
        problem = _run_problem(capture.get("run_id"), capture.get("eng_named") is True)
        if problem is not None:
            return _reject(result, problem)
        if not _windows_docker(capture):
            return _reject(result, "host_not_windows_docker")
        image = capture.get("image")
        if image not in IMAGES.values():
            return _reject(result, "image_not_xuanyuan")
        result.update(
            verdict="not_reproduced",
            reason="not_reproduced",
            new_run_id=str(capture.get("run_id")).strip(),
        )
        return result
    if source != "live":
        return _reject(result, "source_is_not_live")
    if not _windows_docker(capture):
        return _reject(result, "host_not_windows_docker")
    conditions, condition_reason = _conditions(capture)
    if condition_reason or conditions is None:
        return _reject(result, condition_reason or "model_required")
    engines, engine_reason = _parse_engines(capture)
    if engine_reason or engines is None:
        return _reject(result, engine_reason or "sglang_then_vllm_required")
    run_ids = [
        item["run_id"]
        for engine in engines
        for item in engine["tools"]
        if item["run_id"]
    ]
    skipped = {
        item["tool"]
        for engine in engines
        for item in engine["tools"]
        if item["integrity"] == "not_in_scope"
    }
    measured = [tool for tool in TOOLS if tool not in skipped]
    gaps = [
        {
            "engine": engine["engine"],
            "tool": item["tool"],
            "integrity": item["integrity"],
            "documented_as": item["documented_as"],
        }
        for engine in engines
        for item in engine["tools"]
        if item["integrity"] != "passed"
    ]
    result.update(
        verdict="live_remeasure_recorded",
        reason="live_matrix_recorded",
        measured=True,
        formal_done=False,
        formal_soft_ok=False,
        pass_rate=None,
        conditions=conditions,
        engines=[engine["engine"] for engine in engines],
        images={engine["engine"]: engine["image"] for engine in engines},
        tool_set=measured,
        gaps=gaps,
        new_run_ids=run_ids,
        cells=[
            {
                "engine": engine["engine"],
                "tool": item["tool"],
                "integrity": item["integrity"],
                "run_id": item["run_id"],
                "succeeded": item["succeeded"],
                "failed": item["failed"],
                "missing": item["missing"],
                "metrics": item["metrics"],
            }
            for engine in engines
            for item in engine["tools"]
        ],
        matrix_executed=False,
        competitors_started=False,
        history_rewritten=False,
    )
    return result


def _host_unavailable_block(
    service: Mapping[str, Any],
    live: Mapping[str, Any] | None,
) -> dict[str, str] | None:
    if service.get("reason") == "host_unavailable":
        return _probe_triple(service)
    if live and live.get("verdict") == "probed_blocked":
        triple = live.get("host_unavailable")
        if isinstance(triple, Mapping):
            return _probe_triple(triple)
    return None


def _outcome(service: Mapping[str, Any], live: Mapping[str, Any] | None) -> tuple[str, str]:
    if live is None:
        reason = str(service.get("reason"))
        if reason == "live_contrast_not_executed":
            return reason, reason
        return BLOCKED, reason
    verdict = live.get("verdict")
    if verdict == "rejected":
        return "rejected", str(live.get("reason"))
    if verdict == "live_remeasure_recorded":
        return "live_remeasure_recorded", "live_matrix_recorded"
    if verdict == "not_reproduced":
        return "not_reproduced", "not_reproduced"
    if verdict == "probed_blocked":
        return BLOCKED, "host_unavailable"
    reason = str(service.get("reason"))
    if reason == "live_contrast_not_executed":
        return reason, reason
    return BLOCKED, reason


def build_report(
    text: str,
    *,
    base_url: str | None = None,
    transport: Any = None,
    clock: Callable[[], str] | None = None,
    capture: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Cite the historical seven-tool heading. A capture does not rewrite it."""
    present = HISTORY_HEADING in text
    service = probe_host(base_url, transport=transport, clock=clock)
    live = assess_capture(capture)
    outcome, reason = _outcome(service, live)
    recorded = outcome == "live_remeasure_recorded"
    unavailable = None if recorded else _host_unavailable_block(service, live)
    return {
        **_shell(),
        "outcome": outcome,
        "reason": reason,
        "soft_ok": outcome not in {"live_remeasure_recorded", "rejected"},
        "soft_ok_label": BLOCKED if outcome == BLOCKED else None,
        "pass_rate": None,
        "measured": recorded,
        "host_evidence": "measured_matrix" if recorded else (
            "probed_host_unavailable" if unavailable else "unconfigured"
            if reason == "no_host_requested" else reason
        ),
        "history_present": present,
        "history_rewritten": False,
        "dig_hold": True,
        "squash_hold": True,
        "scope": CARD,
        "excluded": [
            "dig",
            "homepage",
            "weekly",
            "W4-1 Formal redo",
            "Wave-3 Formal reopen",
            "Wave-4 Formal reopen",
            "LR reopen",
            "Codex #116 reopen",
        ],
        "local_only": {
            "agentx_harness": "third_party/agentx-harness/",
            "qa_packs": "/qa/",
            "researchy_notes": "researchy/",
            "pushed": False,
        },
        "live_base_url": LIVE_BASE_URL,
        "base_url": None if not (base_url and str(base_url).strip()) else _host(str(base_url)),
        "required_host": required_host(),
        "service": service,
        "host_unavailable": unavailable,
        "live": live,
        "new_run_ids": live.get("new_run_ids") if recorded and live else None,
        "new_run_id": live.get("new_run_id") if live and outcome == "not_reproduced" else None,
        "tool_set": live.get("tool_set") if recorded and live else None,
        "gaps": live.get("gaps") if recorded and live else None,
        "conditions": live.get("conditions") if recorded and live else None,
        "citations": CITATIONS,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="MATRIX Formal seven-tool remasure record")
    parser.add_argument("--comparison", type=Path, default=DEFAULT_COMPARISON)
    parser.add_argument("--base-url", default=LIVE_BASE_URL)
    parser.add_argument("--capture", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument(
        "--no-probe",
        action="store_true",
        help="Leave the host unconfigured. Do not start the seven tools either way.",
    )
    args = parser.parse_args(argv)
    capture = None
    if args.capture is not None:
        capture = json.loads(args.capture.read_text(encoding="utf-8"))
        if not isinstance(capture, dict):
            raise SystemExit("capture JSON must be an object")
    report = build_report(
        args.comparison.read_text(encoding="utf-8"),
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
        "formal_soft_ok": report["formal_soft_ok"],
        "pass_rate": report["pass_rate"],
        "pass_rate_null_is_zero": report["pass_rate_null_is_zero"],
        "pass_rate_null_is_pass": report["pass_rate_null_is_pass"],
        "host_unavailable": report["host_unavailable"],
        "service_reason": report["service"].get("reason"),
        "new_run_ids": report["new_run_ids"],
        "squash_hold": report["squash_hold"],
    }
    if args.output is None:
        print(payload, end="")
    else:
        args.output.write_text(payload, encoding="utf-8")
        print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
