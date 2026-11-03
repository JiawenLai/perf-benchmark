"""Label one AISBench stall, and record a W3-5 Formal remasure claim.

The RS-3 path does not run a benchmark or rank engines. The 2026-10-28
SGLang random C1 R1 case stopped without a final report. Published facts
stay as recorded. A wait site that was not captured stays unlocalized.
One case is not a fleet incompatibility finding. Historical tables are
read, not rewritten.

``--formal`` does not start Windows Docker and does not reuse the RS-3
Soft-OK label as Formal proof. With no capture the outcome is
``live_contrast_not_executed``. ``formal_done`` stays false.
"""

from __future__ import annotations

import argparse
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.error import URLError
from urllib.request import urlopen


TIP = "da0e3f72b77d1f03179a37a02fe354baee0aa446"
CARD = "RS-3"
WAVE = "Wave-2 Eng order 2nd"
NOT_CLOSED_BY = ("RS-1", "RS-2", "#97")
REPO = Path(__file__).resolve().parents[1]
VALIDATION = REPO / "benchmarks/real_serving_validation_2026_10_28"
ADAPTER_TIMEOUT_DEFAULT_S = 240
MATRIX_TIMEOUT_DEFAULT_S = 1800
MATRIX_WAIT_EXTRA_S = 60
MATRIX_WAIT_DEFAULT_S = MATRIX_TIMEOUT_DEFAULT_S + MATRIX_WAIT_EXTRA_S
PUBLISHED_ELAPSED_S = "659.75"
HISTORICAL_CASE_ID = "r01-random-c1-aisbench"
LATER_CASE_IDS = (
    "r02-random-c1-aisbench",
    "r01-random-c4-aisbench",
    "r02-random-c4-aisbench",
    "r01-gsm8k-c1-aisbench",
    "r02-gsm8k-c1-aisbench",
    "r01-gsm8k-c4-aisbench",
    "r02-gsm8k-c4-aisbench",
)
PUBLISHED_CASE_IDS = frozenset((HISTORICAL_CASE_ID, *LATER_CASE_IDS))
OUT_OF_SCOPE = (
    "homepage", "dig", "#91", "RS-6", "RS-2", "embedding/rerank",
    "#104", "#97", "#99", "#100", "#101", "#102", "#103",
    "RS-9", "RS-10", "RS-11", "RS-12",
    "soft-core shrink", "formula change", "43/43",
)
CITATIONS = {
    "tip": TIP,
    "wave": WAVE,
    "lock": "researchy/ac-lock-2026-10-29-rs3-aisbench-stall.md",
    "notion": "https://app.notion.com/p/40891aaf20ca810db042d8de489cd02e",
    "comparison": (
        "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
    ),
    "results": "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
    "map": "researchy/real-serving-open-issues-map-2026-10-28.md",
    "gather": (
        "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
        "benchmarks/real_serving_validation_2026_10_28/sglang_seven_tool_results.md",
        "benchmarks/real_serving_validation_2026_10_28/vllm_seven_tool_results.md",
    ),
    "plan": "benchmarks/real_serving_validation_2026_10_28/PLAN.md",
    "harness": "benchmarks/cross_tool_runners/evalscope-aisbench.md",
    "labeler": "benchmarks/aisbench_stall_wait_point.py",
    "narrative": "docs/research/aisbench-stall-wait-point-2026-10-29.md",
}
_SOURCES = {
    "comparison": VALIDATION / "comparison_tables_and_open_issues.md",
    "results": VALIDATION / "RESULTS.md",
    "sglang": VALIDATION / "sglang_seven_tool_results.md",
    "vllm": VALIDATION / "vllm_seven_tool_results.md",
    "plan": VALIDATION / "PLAN.md",
}
_ANCHORS = {
    "comparison": (
        "原生已有 11 条成功，服务侧记录 POST 12、RECV 11，约 660 秒后取消，没有正式终报",
        "不能据一次案例判定普遍不兼容",
        "R1 取消、无终报",
    ),
    "results": (
        "11 个原生成功结果后长期无进度",
        "不补成 16 条，也不填零",
        "不能据此归因为整个平台不可用",
    ),
    "sglang": (
        "11条成功 partial detail",
        "POST12/RECV11",
        "659.75秒",
        "没有原生最终报告",
        "不能当作该停滞的根因",
    ),
    "vllm": ("没有复现SGLang首组的停滞",),
    "plan": ("无请求级 timeout",),
}
_FLEET_MARKERS = ("普遍不兼容", "generally incompatible", "general incompatibility")
_FLEET_FIELDS = ("verdict", "cause", "conclusion", "note")
FORMAL_CARD = "W3-5"
FORMAL_CLEAR = "aisbench_stall_waitpoint_live"
FORMAL_TIP = "699f8660"
FORMAL_TIP_SHA = "699f8660275dd8fdfc13a34783c8a557cbc69262"
FORMAL_LOCK = "researchy/ac-lock-2026-11-03-w3-5-aisbench-stall-waitpoint-live.md"
FORMAL_LOCK_SHA256 = "4a353a6f34726f381164246937d78a0e6cdbd45d35d0284ae2c439d651aebf1d"
FORMAL_NOTION = "https://app.notion.com/p/40991aaf20ca81c38982e13409062d94"
FORMAL_NARRATIVE = "docs/research/aisbench-stall-waitpoint-live-2026-11-03.md"
FORMAL_ENV_ARM = "PERF_BENCHMARK_AISBENCH_FORMAL"
FORMAL_ENV_CARD = "PERF_BENCHMARK_AISBENCH_FORMAL_CARD"
FORMAL_ENV_CLEAR = "PERF_BENCHMARK_AISBENCH_CLEAR"
CLEAR_MEANS = (
    "measured wait-point / root-cause honesty (or honest not_reproduced) "
    "with live evidence + new run ids (host UP preferred; SGLang preferred); "
    "Soft-OK blocked_on_host is honesty only unless Eng accepts Formal Soft-OK"
)
CLEAR_DOES_NOT_MEAN = (
    "RS-3 Soft-OK / #105 observe-only reuse alone; claim 普遍不兼容; "
    "invent root-cause; rewrite POST12/RECV11/~660s/无终报; "
    "Soft-OK blocked_on_host / no_host_requested alone while Eng prefers live; "
    "W3-6/7; dig unlock"
)
FORMAL_INEQUALITIES = (
    "CLEAR≠RS-3 Soft-OK reuse",
    "CLEAR≠普遍不兼容",
    "CLEAR≠invent-root-cause",
    "CLEAR≠rewrite-history",
)
SOT_IMAGES = (
    "docker.xuanyuan.run/lmsysorg/sglang:latest",
    "docker.xuanyuan.run/vllm/vllm-openai:latest",
)
PREFERRED_IMAGE = SOT_IMAGES[0]
RUN_PREFIX = "run-w3-"
OBSERVATION_SITES = frozenset({
    "client_wait",
    "adapter_timeout",
    "harness_hang",
    "server_recv_gap",
    "operator_cancel_boundary",
    "unlocalized",
})
_RS3_LABELS = frozenset({
    "rs3", "rs-3", "rs3_soft_ok", "pr105", "#105", "105",
    "observe_only", "offline_soft_ok", "wait_point",
})
_OUT_OF_SCOPE = frozenset({
    "w3-4", "w3-6", "w3-7", "w3_4", "w3_6", "w3_7",
    "dig", "homepage", "guidellm", "fleet_ranking", "rs-2", "rs2", "#97", "#116",
})
_ENV_SOFT = frozenset({
    "service_down", "host_unavailable", "blocked_on_host", "live_contrast_not_executed",
})
_SOFT_ORDER = (
    "host_unavailable", "service_down", "blocked_on_host", "live_contrast_not_executed",
)
_DENY_RUN = frozenset({
    "", "rs3", "rs-3", "#105", "105", "pr105", "wait_point", *PUBLISHED_CASE_IDS,
})
_LABEL_KEYS = ("source", "claim_basis", "outcome", "soft_ok")
_COUNT_KEYS = ("native_success_partial", "post", "recv")
FORMAL_CITATIONS = {
    "tip": FORMAL_TIP,
    "tip_sha": FORMAL_TIP_SHA,
    "lock": FORMAL_LOCK,
    "lock_sha256": FORMAL_LOCK_SHA256,
    "notion": FORMAL_NOTION,
    "clear": FORMAL_CLEAR,
    "comparison": CITATIONS["comparison"],
    "open_row": "AISBench 一次停滞",
    "matrix_cell": "— / 16",
    "matrix_note": "R1 取消、无终报；R2 通过",
    "results": CITATIONS["results"],
    "results_note": "不能据此归因为整个平台不可用",
    "sglang_results": "benchmarks/real_serving_validation_2026_10_28/sglang_seven_tool_results.md",
    "narrative": FORMAL_NARRATIVE,
    "harness": CITATIONS["labeler"],
    "runner": CITATIONS["harness"],
    "rs3_lock": CITATIONS["lock"],
    "rs3_clear": "researchy/clear-2026-10-29-pr105-rs3-aisbench-stall.md",
    "rs3_narrative": CITATIONS["narrative"],
    "rs3_role": "prior_soft_ok_history_only",
    "images": list(SOT_IMAGES),
    "preferred_image": PREFERRED_IMAGE,
    "preferred_family": "sglang",
}


def _published_case() -> dict[str, Any]:
    return {
        "case_id": HISTORICAL_CASE_ID,
        "engine": "SGLang",
        "workload": "random",
        "concurrency": "C1",
        "repetition": "R1",
        "tool": "AISBench",
        "native_success_partial": 11,
        "post": 12,
        "recv": 11,
        "cancel_elapsed_s": PUBLISHED_ELAPSED_S,
        "cancel_elapsed_phrase": "约 660 秒",
        "final_report": False,
        "filled_to_16": False,
        "failure_count_filled": False,
        "latency_filled": False,
        "stop": "authorized_process_group_cancel",
        "request_level_timeout": False,
        "debug_monitor_exit_is_cause": False,
        "symptom": "client_still_waiting_tcp_after_decode",
        "symptom_call_site": "unobserved",
        "cause": "unproven",
        "wait_point": "unlocalized",
        "verdict": "documented_single_case",
        "clear": "wait_point",
        "general_incompatibility": False,
        "fleet_ranking": False,
    }


def wait_points() -> dict[str, dict[str, Any]]:
    """Name the harness bounds and the recorded symptom. None of them is a proven cause."""
    elapsed = Decimal(PUBLISHED_ELAPSED_S)
    return {
        "adapter_subprocess_timeout": {
            "site": "benchmarks/cross_tool_runners/evalscope_aisbench.py subprocess.run timeout",
            "kind": "harness_bound",
            "default_seconds": ADAPTER_TIMEOUT_DEFAULT_S,
            "published_case": "not_recorded_as_fired",
            "default_timer_fired": False,
            "proves_cause": False,
            "note": (
                "The adapter default is 240s. The matrix passes compare.py --timeout "
                "through. PLAN records no request-level timeout. 659.75s is not that default."
            ),
        },
        "matrix_process_group_wait": {
            "site": "benchmarks/real_serving_validation_2026_10_28/compare.py process group wait",
            "kind": "harness_bound",
            "default_wait_seconds": MATRIX_WAIT_DEFAULT_S,
            "published_case": "process_group_cancel_recorded_timer_unobserved",
            "default_timer_fired": elapsed >= Decimal(MATRIX_WAIT_DEFAULT_S),
            "proves_cause": False,
            "note": (
                "compare.py starts a new session and waits timeout+60s, default 1860s, "
                "then cancels the process group. 659.75s is below that default, so the "
                "default timer is not the recorded stop. A shorter --timeout is not in "
                "this repository. The gather records an authorized process-group cancel."
            ),
        },
        "native_tcp_after_decode": {
            "site": "unobserved",
            "kind": "recorded_symptom",
            "published_observation": "客户端在服务 decode 完成后仍等待TCP",
            "call_site": "unobserved",
            "proves_cause": False,
            "note": "No thread or socket dump is in this repository. The wait stays unlocalized.",
        },
        "final_summary_absent": {
            "site": "extract_aisbench expects one fixed-prompt.json",
            "kind": "missing_artifact",
            "proves_cause": False,
            "note": (
                "The missing final report is the outcome. "
                "Partial 11/POST12/RECV11 are not rewritten into 16."
            ),
        },
        "debug_monitor_exit": {
            "site": "AISBench --debug monitor",
            "kind": "ruled_out",
            "proves_cause": False,
            "note": "--debug monitor exit is expected and is not this stall's cause.",
        },
        "request_level_timeout": {
            "site": "none recorded",
            "kind": "absent",
            "present": False,
            "proves_cause": False,
            "note": "PLAN: 无请求级 timeout.",
        },
    }


def _later_groups() -> dict[str, Any]:
    return {
        "role": "contrast_only",
        "count": len(LATER_CASE_IDS),
        "case_ids": list(LATER_CASE_IDS),
        "completed_in_published_matrix": True,
        "closes_card": False,
        "proves_general_compatibility": False,
        "proves_general_incompatibility": False,
    }


def _load(texts: Mapping[str, str] | None) -> dict[str, str]:
    if texts is None:
        return {name: path.read_text(encoding="utf-8") for name, path in _SOURCES.items()}
    missing = [name for name in _SOURCES if name not in texts]
    if missing:
        raise ValueError("missing source text: " + ", ".join(missing))
    return dict(texts)


def _history(texts: Mapping[str, str]) -> dict[str, Any]:
    missing = [
        f"{name}:{anchor}"
        for name, anchors in _ANCHORS.items()
        for anchor in anchors
        if anchor not in texts[name]
    ]
    return {"sources_match_published_case": not missing, "missing_anchors": missing}


def _fleet_refusal(record: Mapping[str, Any]) -> str | None:
    if record.get("general_incompatibility") is True:
        return "fleet_claim_refused"
    blob = " ".join(str(record.get(key) or "") for key in _FLEET_FIELDS)
    if any(marker in blob for marker in _FLEET_MARKERS):
        return "fleet_claim_refused"
    return None


def _base(record: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "card": CARD,
        "clear": "wait_point",
        "general_incompatibility": False,
        "fleet_ranking": False,
        "formula_changed": False,
        "history_rewritten": False,
        "cause": "unproven",
        "card_failed": False,
        "soft_ok": True,
        "not_closed_by": list(NOT_CLOSED_BY),
        "closed_cards_ignored": list(record.get("closed_cards") or ()),
    }


def _exact_elapsed(value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    try:
        parsed = Decimal(value if isinstance(value, str) else str(value))
    except InvalidOperation:
        return None
    if not parsed.is_finite() or parsed <= 0:
        return None
    return format(parsed, "f")


def classify_reverify(record: Mapping[str, Any]) -> dict[str, Any]:
    """Label a new run. A finished report is not-reproduced. A missing stall is not a failure."""
    result = _base(record)
    refusal = _fleet_refusal(record)
    if refusal:
        result.update(verdict="rejected", reason=refusal, soft_ok=False)
        return result
    if record.get("cause") not in (None, "unproven"):
        result.update(verdict="rejected", reason="cause_not_established", soft_ok=False)
        return result
    run_id = record.get("run_id")
    if not isinstance(run_id, str) or run_id.strip() in PUBLISHED_CASE_IDS or not run_id.strip():
        result.update(verdict="rejected", reason="new_run_id_required", soft_ok=False)
        return result
    if "elapsed_s" in record and record.get("elapsed_s") is not None:
        if record.get("elapsed_measured") is not True:
            result.update(verdict="rejected", reason="elapsed_not_measured", soft_ok=False)
            return result
        elapsed = _exact_elapsed(record.get("elapsed_s"))
        if elapsed is None:
            result.update(verdict="rejected", reason="elapsed_not_exact", soft_ok=False)
            return result
        result["elapsed_s"] = elapsed
    else:
        result["elapsed_s"] = None
    result["run_id"] = run_id
    final_report = record.get("final_report")
    result["final_report"] = final_report
    if final_report is True:
        result.update(
            verdict="not_reproduced",
            stall_reproduced=False,
            reason="new_run_completed_with_final_report",
            later_groups="contrast_only",
        )
        return result
    if final_report is not False:
        result.update(
            verdict="not_attempted",
            stall_reproduced=None,
            reason="final_report_unspecified",
        )
        return result
    counts = {
        "native_success_partial": record.get("native_success_partial"),
        "post": record.get("post"),
        "recv": record.get("recv"),
    }
    if any(value is None for value in counts.values()):
        result.update(
            verdict="observation_incomplete",
            stall_reproduced=None,
            reason="incomplete_observation_not_a_failure",
            counts_filled=False,
        )
        return result
    same = counts == {"native_success_partial": 11, "post": 12, "recv": 11}
    result.update(
        verdict="same_pattern_new_run" if same else "different_incomplete_case",
        stall_reproduced=True if same else None,
        reason="single_case_pattern" if same else "counts_differ_from_published_case",
        counts=counts,
        counts_filled=False,
        wait_point=record.get("wait_point") or "unlocalized",
        cause="unproven",
    )
    return result


def service_probe(
    base_url: str | None = None, *, opener: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """Offline Soft-OK when the service is down. A live port does not launch AISBench."""
    idle = {
        "soft_ok": True,
        "clear": "wait_point",
        "new_run_id": None,
        "stall_reproduced": None,
        "elapsed_s": None,
        "card_failed": False,
        "general_incompatibility": False,
        "live_result": False,
    }
    if not base_url:
        return {"mode": "offline", "reason": "no_service_requested", **idle}
    try:
        if opener is None:
            with urlopen(base_url, timeout=2) as response:
                response.read(1)
        else:
            opener(base_url)
    except (OSError, URLError, TimeoutError):
        return {"mode": "offline", "reason": "service_down", "endpoint": base_url, **idle}
    return {
        "mode": "service_up",
        "reason": "live_reverify_not_executed",
        "endpoint": base_url,
        **idle,
    }


def build_report(
    texts: Mapping[str, str] | None = None,
    *,
    base_url: str | None = None,
    opener: Callable[[str], Any] | None = None,
    reverify: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    loaded = _load(texts)
    history = _history(loaded)
    checked = classify_reverify(reverify) if reverify is not None else None
    return {
        "card": CARD,
        "tip": TIP,
        "wave": WAVE,
        "clear": "wait_point",
        "general_incompatibility": False,
        "fleet_ranking": False,
        "formula_changed": False,
        "history_rewritten": False,
        "card_failed": False,
        "cause": "unproven",
        "prohibition": "不能据一次案例判定普遍不兼容",
        "gap": (
            "SGLang random C1 R1 AISBench: 11 native successes, POST 12, RECV 11, "
            "cancel at 659.75s, no final report"
        ),
        "not_closed_by": list(NOT_CLOSED_BY),
        "out_of_scope": list(OUT_OF_SCOPE),
        "citations": CITATIONS,
        "history": history,
        "published_case": _published_case(),
        "wait_points": wait_points(),
        "later_groups": _later_groups(),
        "vllm_aisbench_contrast": {
            "role": "contrast_only",
            "closes_card": False,
            "proves_general_compatibility": False,
            "proves_general_incompatibility": False,
            "note": "The vLLM gather says its eight AISBench groups were not this stall.",
        },
        "service": service_probe(base_url, opener=opener),
        "reverify": checked,
        "reverify_accepted": checked is None or checked["verdict"] != "rejected",
    }


def _formal_shell() -> dict[str, Any]:
    """Honesty flags for one W3-5 claim. ``formal_done`` stays false."""
    return {
        "card": FORMAL_CARD,
        "clear": FORMAL_CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "inequalities": list(FORMAL_INEQUALITIES),
        "tip": FORMAL_TIP,
        "tip_sha": FORMAL_TIP_SHA,
        "lock": FORMAL_LOCK,
        "lock_sha256": FORMAL_LOCK_SHA256,
        "notion": FORMAL_NOTION,
        "acceptance": "not_yet_accepted",
        "formal_done": False,
        "live_remeasure_recorded": False,
        "outcome": None,
        "reason": None,
        "reasons": [],
        "run_id": None,
        "cause": "unproven",
        "wait_point": "unlocalized",
        "stall_site": None,
        "proves_cause": False,
        "general_incompatibility": False,
        "fleet_ranking": False,
        "history_rewritten": False,
        "filled_to_16": False,
        "counts_filled": False,
        "counts": None,
        "native_success_partial": None,
        "post": None,
        "recv": None,
        "final_report": None,
        "elapsed_s": None,
        "stall_reproduced": None,
        "rs3_soft_ok_is_formal": False,
        "rs3_soft_ok_redone": False,
        "pr105_redone": False,
        "invented_root_cause": False,
        "soft_ok_closes_formal": False,
        "no_host_requested_is_formal": False,
        "no_host_requested_is_host_unavailable": False,
        "blocked_on_host_closes_formal": False,
        "eng_accepts_soft_ok_formal": False,
        "image": None,
        "host": None,
        "engine": None,
        "dig_hold": True,
        "w3_4_reopened": False,
        "w3_6_locked": False,
        "w3_7_locked": False,
        "scope": FORMAL_CARD,
        "preferred_family": "sglang",
        "recipe": {
            "engine_preference": "sglang",
            "workload": "random",
            "concurrency": "C1",
            "repetition": "R1",
            "tool": "AISBench",
            "historical_case_id": HISTORICAL_CASE_ID,
            "launches": False,
        },
    }


def _reject_formal(result: dict[str, Any], reason: str) -> dict[str, Any]:
    result.update(
        outcome="rejected",
        reason=reason,
        reasons=[reason],
        formal_done=False,
        live_remeasure_recorded=False,
        run_id=None,
        stall_reproduced=None,
        stall_site=None,
        wait_point="unlocalized",
        cause="unproven",
        proves_cause=False,
        general_incompatibility=False,
        fleet_ranking=False,
        final_report=None,
        native_success_partial=None,
        post=None,
        recv=None,
        counts=None,
        counts_filled=False,
        elapsed_s=None,
        filled_to_16=False,
        history_rewritten=False,
        invented_root_cause=False,
        rs3_soft_ok_redone=False,
        pr105_redone=False,
        image=None,
        host=None,
        engine=None,
    )
    return result


def _formal_labels(capture: Mapping[str, Any]) -> set[str]:
    found = set()
    for key in _LABEL_KEYS:
        value = capture.get(key)
        if isinstance(value, str) and value.strip():
            found.add(value.strip().lower())
    return found


def _formal_run_id(capture: Mapping[str, Any]) -> str | None:
    raw = capture.get("run_id")
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    lowered = text.lower()
    if not text or lowered in _DENY_RUN or text in PUBLISHED_CASE_IDS:
        return None
    if lowered.startswith("run-rs"):
        return None
    if text.startswith(RUN_PREFIX) and len(text) > len(RUN_PREFIX):
        return text
    if capture.get("eng_named_run_id") is True and text.startswith("run-") and len(text) > 4:
        return text
    return None


def _host_windows_docker(capture: Mapping[str, Any]) -> bool:
    host = capture.get("host")
    if host == "windows_docker":
        return True
    return isinstance(host, dict) and host.get("kind") == "windows_docker"


def _probed(capture: Mapping[str, Any]) -> bool:
    return all(
        isinstance(capture.get(key), str) and str(capture.get(key)).strip()
        for key in ("probed_at", "target", "probe_result")
    )


def _rewrites_history(capture: Mapping[str, Any]) -> bool:
    if (
        capture.get("rewrite_history") is True
        or capture.get("history_rewritten") is True
        or capture.get("filled_to_16") is True
        or capture.get("overwrite_published_case") is True
    ):
        return True
    if "cancel_elapsed_s" in capture and str(capture.get("cancel_elapsed_s")) != PUBLISHED_ELAPSED_S:
        return True
    expected = {
        "historical_native_success_partial": 11,
        "historical_post": 12,
        "historical_recv": 11,
    }
    if any(key in capture and capture.get(key) != value for key, value in expected.items()):
        return True
    return capture.get("historical_final_report") is True


def _invented_cause(capture: Mapping[str, Any]) -> bool:
    if capture.get("proves_cause") is True:
        return True
    return capture.get("cause") not in (None, "unproven")


def _environment_soft_ok(
    result: dict[str, Any], capture: Mapping[str, Any], labels: set[str],
) -> dict[str, Any]:
    label = next(name for name in _SOFT_ORDER if name in labels)
    result["eng_accepts_soft_ok_formal"] = capture.get("eng_accepts_soft_ok_formal") is True
    if label == "host_unavailable" and not _probed(capture):
        return _reject_formal(result, "host_unavailable_requires_probe")
    reasons = {
        "host_unavailable": "probed host unavailable; no new formal run id",
        "service_down": "service down; no new formal run id",
        "blocked_on_host": "blocked_on_host is honesty only and does not close Formal",
        "live_contrast_not_executed": "formal remasure was not launched",
    }
    result.update(
        outcome=label,
        reason=reasons[label],
        reasons=[reasons[label]],
        formal_done=False,
        live_remeasure_recorded=False,
        soft_ok_closes_formal=False,
        blocked_on_host_closes_formal=False,
        run_id=None,
    )
    if label == "host_unavailable":
        result["probe"] = {
            "probed_at": str(capture["probed_at"]).strip(),
            "target": str(capture["target"]).strip(),
            "probe_result": str(capture["probe_result"]).strip(),
        }
    return result


def _apply_elapsed(result: dict[str, Any], capture: Mapping[str, Any]) -> str | None:
    if "elapsed_s" not in capture or capture.get("elapsed_s") is None:
        return None
    if capture.get("elapsed_measured") is not True:
        return "elapsed_not_measured"
    elapsed = _exact_elapsed(capture.get("elapsed_s"))
    if elapsed is None:
        return "elapsed_not_exact"
    result["elapsed_s"] = elapsed
    return None


def _count_state(capture: Mapping[str, Any]) -> tuple[str, dict[str, int] | None]:
    values = [capture.get(key) for key in _COUNT_KEYS]
    if any(value is not None and (type(value) is not int or value < 0) for value in values):
        return "invalid", None
    if any(value is None for value in values):
        return "absent", None
    return "exact", {key: value for key, value in zip(_COUNT_KEYS, values)}


def _record_site(result: dict[str, Any], site: str) -> None:
    result["stall_site"] = site
    result["wait_point"] = site
    result["proves_cause"] = False
    result["cause"] = "unproven"


def _live_formal(result: dict[str, Any], capture: Mapping[str, Any]) -> dict[str, Any]:
    """Record one live observation. A named site is not a proven cause."""
    run_id = _formal_run_id(capture)
    image = capture.get("image") if capture.get("image") in SOT_IMAGES else None
    host_ok = _host_windows_docker(capture)
    engine = str(capture.get("engine") or "").strip().lower()
    result["image"] = image
    result["host"] = "windows_docker" if host_ok else None
    result["engine"] = engine if engine in {"sglang", "vllm"} else None
    if run_id is None:
        return _reject_formal(result, "new_formal_run_id_required")
    if image is None:
        return _reject_formal(result, "image_not_sot")
    if not host_ok:
        return _reject_formal(result, "host_provenance_missing")
    elapsed_reason = _apply_elapsed(result, capture)
    if elapsed_reason:
        return _reject_formal(result, elapsed_reason)
    site = capture.get("stall_site", "unlocalized")
    if site not in OBSERVATION_SITES:
        return _reject_formal(result, "stall_site_not_an_observation")
    final_report = capture.get("final_report")
    result.update(
        run_id=run_id,
        live_remeasure_recorded=True,
        formal_done=False,
        counts_filled=False,
        history_rewritten=False,
        general_incompatibility=False,
    )
    if final_report is True:
        if site != "unlocalized":
            return _reject_formal(result, "stall_site_conflicts_with_final_report")
        _record_site(result, "unlocalized")
        result.update(
            outcome="not_reproduced",
            final_report=True,
            stall_reproduced=False,
            reason="new_run_completed_with_final_report",
            reasons=["new_run_completed_with_final_report"],
        )
        return result
    if final_report is False:
        state, counts = _count_state(capture)
        if state == "invalid":
            return _reject_formal(result, "counts_not_exact")
        _record_site(result, str(site))
        result["final_report"] = False
        if state == "absent" or counts is None:
            result.update(
                outcome="honest_residual",
                stall_reproduced=None,
                reason="incomplete_observation_not_filled",
                reasons=["incomplete_observation_not_filled"],
            )
            return result
        same = counts == {"native_success_partial": 11, "post": 12, "recv": 11}
        result.update(
            counts=counts,
            native_success_partial=counts["native_success_partial"],
            post=counts["post"],
            recv=counts["recv"],
            stall_reproduced=True if same else None,
            outcome="live_same_pattern" if same else "different_incomplete_case",
            reason="single_case_pattern" if same else "counts_differ_from_published_case",
            reasons=["single_case_pattern" if same else "counts_differ_from_published_case"],
        )
        return result
    if final_report is not None:
        return _reject_formal(result, "final_report_not_bool")
    _record_site(result, str(site))
    result.update(
        outcome="honest_residual",
        final_report=None,
        stall_reproduced=None,
        reason="final_report_unspecified",
        reasons=["final_report_unspecified"],
    )
    return result


def assess_formal_wait_point(capture: Mapping[str, Any] | None) -> dict[str, Any]:
    """Judge one W3-5 wait-point claim.

    A recorded live remasure still leaves ``formal_done`` false. Researchy
    CLEAR and the Mac dual-green are outside this function. Soft-OK labels
    do not invent a wait-point, a root cause, or a run id.
    """
    result = _formal_shell()
    if not isinstance(capture, Mapping) or not capture:
        result["outcome"] = "live_contrast_not_executed"
        result["reason"] = "formal remasure was not launched"
        result["reasons"] = [result["reason"]]
        return result
    if _rewrites_history(capture):
        return _reject_formal(result, "history_stays")
    labels = _formal_labels(capture)
    if labels & _OUT_OF_SCOPE:
        return _reject_formal(result, "out_of_scope")
    if labels & _RS3_LABELS:
        return _reject_formal(result, "rs3_soft_ok_is_not_formal_remeasure")
    if _fleet_refusal(capture):
        return _reject_formal(result, "fleet_claim_refused")
    if _invented_cause(capture):
        return _reject_formal(result, "invented_root_cause")
    if capture.get("formal_done") is True:
        return _reject_formal(result, "formal_done_refused")
    source = str(capture.get("source") or "").strip().lower()
    if "no_host_requested" in labels:
        result["outcome"] = "no_host_requested"
        result["reason"] = (
            "no_host_requested is not host-unavailable and is not Formal Soft-OK"
        )
        result["reasons"] = [result["reason"]]
        result["run_id"] = None
        return result
    if "not_reproduced" in labels and source != "live":
        return _reject_formal(result, "not_reproduced_requires_live_provenance")
    soft = labels & _ENV_SOFT
    if soft:
        return _environment_soft_ok(result, capture, soft)
    if source != "live":
        result["outcome"] = "live_contrast_not_executed"
        result["reason"] = "formal remasure was not launched"
        result["reasons"] = [result["reason"]]
        return result
    return _live_formal(result, capture)


def required_formal_host() -> dict[str, Any]:
    """Pointer at the Formal host. Recording it does not launch the remasure."""
    return {
        "role": "required_not_measured_until_live_capture",
        "kind": "windows_docker",
        "provider": "xuanyuan",
        "executed": False,
        "measured": False,
        "formal_done": False,
        "image_order": list(SOT_IMAGES),
        "preferred_image": PREFERRED_IMAGE,
        "preferred_family": "sglang",
        "single_engine_ok": True,
        "what": (
            "Re-run the SGLang random C1 R1 AISBench comparison on Windows Docker "
            "xuanyuan. Prefer docker.xuanyuan.run/lmsysorg/sglang:latest. The vLLM "
            "image is next only when Eng scopes it. A new run-w3- id and a named "
            "observation site, or an honest not-reproduced final report, are required. "
            "This pointer does not start the container and does not invent a cause."
        ),
    }


def build_formal_report(capture: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Attach the frozen 2026-10-28 case to one claim. History is not the claim."""
    payload = dict(capture) if isinstance(capture, Mapping) else None
    report = assess_formal_wait_point(payload)
    historical = _published_case()
    historical["role"] = "published_history_not_this_remeasure"
    historical["rewritten"] = False
    report["historical_case"] = historical
    report["later_groups"] = _later_groups()
    host = required_formal_host()
    if report["live_remeasure_recorded"]:
        host["executed"] = True
        host["measured"] = True
    report["required_host"] = host
    report["citations"] = dict(FORMAL_CITATIONS)
    report["history"] = _history(_load(None))
    report["soft_ok_is_formal"] = False
    report["preferred_image"] = PREFERRED_IMAGE
    report["image_order"] = list(SOT_IMAGES)
    return report


def _forbidden_formal_output(path: Path) -> str | None:
    resolved = path.resolve()
    for root, reason in (
        (VALIDATION, "refusing to write inside the 2026-10-28 published reports"),
        (REPO / "researchy", "refusing to write the researchy lock"),
    ):
        try:
            resolved.relative_to(root.resolve())
        except ValueError:
            continue
        return reason
    return None


def _main_formal(args: argparse.Namespace) -> None:
    if args.base_url or args.reverify is not None:
        raise SystemExit("formal remasure reads --capture only and does not probe a service")
    capture = None
    if args.capture is not None:
        capture = json.loads(args.capture.read_text(encoding="utf-8"))
        if not isinstance(capture, dict):
            raise SystemExit("capture JSON must be an object")
    if args.output is not None:
        reason = _forbidden_formal_output(args.output)
        if reason:
            raise SystemExit(reason)
    report = build_formal_report(capture)
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    summary = {
        "clear": report["clear"],
        "outcome": report["outcome"],
        "acceptance": report["acceptance"],
        "formal_done": report["formal_done"],
        "live_remeasure_recorded": report["live_remeasure_recorded"],
        "run_id": report["run_id"],
        "cause": report["cause"],
        "wait_point": report["wait_point"],
        "history_rewritten": report["history_rewritten"],
        "soft_ok_closes_formal": report["soft_ok_closes_formal"],
        "dig_hold": report["dig_hold"],
    }
    if args.output is None:
        print(payload, end="")
        return
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(payload, encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="RS-3 AISBench wait-point label, or a W3-5 Formal claim",
    )
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--reverify", type=Path, default=None)
    parser.add_argument("--formal", action="store_true")
    parser.add_argument("--capture", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.formal:
        _main_formal(args)
        return
    if args.capture is not None:
        raise SystemExit("pass --formal to read a Formal capture; RS-3 reverify uses --reverify")
    reverify = None
    if args.reverify is not None:
        reverify = json.loads(args.reverify.read_text(encoding="utf-8"))
        if not isinstance(reverify, dict):
            raise SystemExit("reverify JSON must be an object")
    report = build_report(base_url=args.base_url, reverify=reverify)
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output is None:
        print(payload, end="")
    else:
        args.output.write_text(payload, encoding="utf-8")
        print(json.dumps({
            "wrote": str(args.output),
            "clear": report["clear"],
            "verdict": report["published_case"]["verdict"],
            "card_failed": report["card_failed"],
        }))


if __name__ == "__main__":
    main()
