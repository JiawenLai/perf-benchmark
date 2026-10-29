"""Label one AISBench stall. This does not run a benchmark or rank engines.

The 2026-10-28 SGLang random C1 R1 case stopped without a final report.
Published facts stay as recorded. A wait site that was not captured stays
unlocalized. One case is not a fleet incompatibility finding. Historical
tables are read, not rewritten.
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


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="RS-3 single-case AISBench wait-point report")
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--reverify", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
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
