"""Record a live same-condition Observation on/off overhead number.

RS-9 Soft-OK stays as it is. A 45-second monitoring link is not this
measurement. An estimate is not a measured delta. Link-up is not DCP support
and is not zero overhead. This harness does not launch an Observation run.

When this host is not probed, or it cannot run the contrast, the gather stays
blocked_on_host and not_yet_accepted. A supplied live pair is exposed as that
pair's on-minus-off number. It does not accept the 2026-10-28 gather.
"""

from __future__ import annotations

import argparse
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.error import URLError
from urllib.request import urlopen

from benchmarks.observation_dcp_overhead import CLEAR as RS9_CLEAR
from benchmarks.observation_dcp_overhead import KEPT_PHRASE, PUBLISHED_RUN_IDS


TIP = "9c42871c99cf1050087ef9ed73ff84684ad323ae"
CARD = "LR-2"
WAVE = "W3-2"
CLEAR = "obs_on_off_overhead"
CLEAR_MEANS = (
    "same-condition Observation on/off overhead number or honest blocked_on_host"
)
CLEAR_DOES_NOT_MEAN = "overhead is zero; DCP works on WSL; redo of RS-9 Soft-OK"
ACCEPTANCE = "not_yet_accepted"
BLOCKED = "blocked_on_host"
NOT_CLOSED_BY = ("RS-9",)
OPEN_ROW = "Observation 深度与开销"
OPEN_EVIDENCE = (
    "两引擎各 45 秒真实监控可用；WSL DCGM 基础 GPU 三字段通过，DCP profiling 不支持"
)
OPEN_MISSING = "需要支持 profiling 的环境；监控开/关同条件性能对照尚未验收"
GAP = "live same-condition Observation on/off overhead beyond RS-9 Soft-OK"
REPO = Path(__file__).resolve().parents[1]
DEFAULT_COMPARISON = (
    REPO / "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
)
CITATIONS = {
    "tip": TIP,
    "lock": "researchy/ac-lock-2026-10-30-lr2-obs-overhead.md",
    "notion": "https://app.notion.com/p/40991aaf20ca8155ad4ceccb17758ebc",
    "comparison": (
        "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
    ),
    "open_observation_row": OPEN_ROW,
    "results": "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
    "map": "researchy/real-serving-open-issues-map-2026-10-28.md",
    "gather": (
        "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
        "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md",
        "benchmarks/real_serving_validation_2026_10_28/sglang_observation_cache_findings.md",
        "benchmarks/real_serving_validation_2026_10_28/observation.md",
        "benchmarks/real_serving_validation_2026_10_28/vllm_seven_tool_results.md",
        "benchmarks/real_serving_validation_2026_10_28/sglang_seven_tool_results.md",
    ),
    "rs9_lock": "researchy/ac-lock-2026-10-29-rs9-observation-dcp-overhead.md",
    "rs9_labeler": "benchmarks/observation_dcp_overhead.py",
    "rs9_narrative": "docs/research/observation-dcp-overhead-2026-10-29.md",
    "narrative": "docs/research/observation-live-overhead-2026-10-30.md",
    "request_analysis": "docs/request-analysis.md",
}
_NOT_LIVE = {
    "estimate": "estimate_is_not_measured",
    "published_link": "link_up_is_not_overhead",
    "link_up": "link_up_is_not_overhead",
    "rs9": "rs9_soft_ok_is_not_live_overhead",
    "rs9_soft_ok": "rs9_soft_ok_is_not_live_overhead",
    "provenance": "rs9_soft_ok_is_not_live_overhead",
}
_HELD = ("engine", "model", "workload_id", "metric")
_SIDE_HELD = ("condition_id", "engine", "model", "workload_id", "metric", "concurrency")
_DECLARED = ("declared_overhead", "overhead", "overhead_s", "overhead_ms")
_TEXT_FIELDS = ("conclusion", "note", "verdict")
_ZERO_MARKERS = (
    "零开销已验证",
    "已验证零开销",
    "overhead is zero",
    "zero overhead verified",
    "proves zero overhead",
)
_HONEST_DCP = frozenset(("unsupported", "unavailable"))


def _decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    try:
        parsed = Decimal(value if isinstance(value, str) else str(value))
    except InvalidOperation:
        return None
    if not parsed.is_finite():
        return None
    return parsed


def _shell() -> dict[str, Any]:
    return {
        "card": CARD,
        "clear": CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "acceptance": ACCEPTANCE,
        "overhead": None,
        "overhead_s": None,
        "zero_overhead": False,
        "dcp_works_on_wsl": False,
        "formula_changed": False,
        "rs9_soft_ok_redone": False,
        "history_rewritten": False,
        "link_up_is_overhead": False,
        "published_link_is_live_overhead": False,
        "measured": False,
        "same_condition": False,
        "capture_recorded": False,
        "not_closed_by": list(NOT_CLOSED_BY),
    }


def _reject(result: dict[str, Any], reason: str) -> dict[str, Any]:
    result.update(verdict="rejected", reason=reason, overhead=None, measured=False)
    return result


def required_host() -> dict[str, Any]:
    """Pointer at the host that can run the contrast. Recording it does not run it."""
    return {
        "role": "required_not_measured",
        "kind": "host_that_can_run_same_condition_observation_on_off",
        "phrase": OPEN_MISSING,
        "executed": False,
        "measured": False,
        "overhead": None,
        "what": (
            "One same-condition pair: Observation on and off, server collection "
            "actually toggled, shared workload, model, engine, and concurrency. "
            "RS-9 Soft-OK labels are not this check. A 45-second link-up is not this check."
        ),
    }


def _blob(capture: Mapping[str, Any]) -> str:
    return " ".join(str(capture.get(key) or "") for key in _TEXT_FIELDS)


def _claims_zero(capture: Mapping[str, Any]) -> bool:
    if capture.get("zero_overhead") is True:
        return True
    blob = _blob(capture).lower()
    return any(marker.lower() in blob for marker in _ZERO_MARKERS)


def _claims_dcp(capture: Mapping[str, Any]) -> bool:
    if capture.get("dcp_supported") is True or capture.get("profiling_passed") is True:
        return True
    if capture.get("dcp_works_on_wsl") is True:
        return True
    status = capture.get("dcp_profiling")
    return isinstance(status, str) and status not in _HONEST_DCP


def _held(capture: Mapping[str, Any]) -> bool:
    condition_id = capture.get("condition_id")
    if not isinstance(condition_id, str) or not condition_id:
        return False
    for key in _HELD:
        value = capture.get(key)
        if not isinstance(value, str) or not value.strip():
            return False
    concurrency = capture.get("concurrency")
    return type(concurrency) is int and concurrency >= 1


def _run_id(side: Mapping[str, Any]) -> str | None:
    run_id = side.get("run_id")
    if not isinstance(run_id, str) or not run_id.strip():
        return None
    return run_id.strip()


def _side_problem(capture: Mapping[str, Any], side: Mapping[str, Any], role: str) -> str | None:
    for key in _SIDE_HELD:
        if key in side and side[key] != capture[key]:
            return "not_same_condition"
    observation = side.get("observation")
    server = side.get("server_collection")
    if role == "off" and observation == "off" and server != "off":
        return "alloy_stop_is_not_server_off"
    if observation != role or server != role:
        return "on_off_not_toggled"
    if _decimal(side.get("value")) is None:
        return "overhead_not_exact"
    run_id = _run_id(side)
    if run_id is None:
        return "new_run_id_required"
    if run_id in PUBLISHED_RUN_IDS:
        return "published_run_is_not_live"
    return None


def record_live_overhead(capture: Mapping[str, Any] | None) -> dict[str, Any]:
    """Expose one live on-minus-off number, or reject a non-live claim."""
    result = _shell()
    if not isinstance(capture, Mapping) or not capture:
        result.update(verdict="unobserved", reason="no_live_capture")
        return result
    source = capture.get("source")
    if source != "live":
        return _reject(result, _NOT_LIVE.get(source, "source_is_not_live"))
    if capture.get("estimated") is True:
        return _reject(result, "estimate_is_not_measured")
    if capture.get("link_up") is True or capture.get("monitoring_available") is True:
        return _reject(result, "link_up_is_not_overhead")
    if _claims_zero(capture):
        return _reject(result, "zero_overhead_claim")
    if _claims_dcp(capture):
        return _reject(result, "dcp_claim_refused")
    if not _held(capture):
        return _reject(result, "not_same_condition")
    on = capture.get("on")
    off = capture.get("off")
    if not isinstance(on, Mapping) or not isinstance(off, Mapping):
        return _reject(result, "on_off_not_toggled")
    for role, side in (("on", on), ("off", off)):
        problem = _side_problem(capture, side, role)
        if problem is not None:
            return _reject(result, problem)
    on_id = _run_id(on)
    off_id = _run_id(off)
    if on_id == off_id:
        return _reject(result, "distinct_run_ids_required")
    on_value = _decimal(on.get("value"))
    off_value = _decimal(off.get("value"))
    if on_value is None or off_value is None:
        return _reject(result, "overhead_not_exact")
    delta = on_value - off_value
    for key in _DECLARED:
        if key in capture and capture.get(key) is not None:
            declared = _decimal(capture.get(key))
            if declared is None or declared != delta:
                return _reject(result, "declared_overhead_disagrees")
    result.update(
        verdict="measured_same_condition",
        capture_recorded=True,
        measured=True,
        same_condition=True,
        measurement_source="live_sides",
        overhead=format(delta, "f"),
        on_value=format(on_value, "f"),
        off_value=format(off_value, "f"),
        metric=capture["metric"],
        on_run_id=on_id,
        off_run_id=off_id,
        condition_id=capture["condition_id"],
        zero_overhead=False,
        dcp_works_on_wsl=False,
    )
    return result


def service_probe(
    base_url: str | None = None, *, opener: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """Blocked Soft-OK when the host cannot run the contrast. An open port starts no run."""
    report = {
        "soft_ok": True,
        "clear": CLEAR,
        "acceptance": ACCEPTANCE,
        "label": BLOCKED,
        "overhead": None,
        "new_run_id": None,
        "live_observation_run": False,
        "zero_overhead": False,
        "dcp_works_on_wsl": False,
        "endpoint": base_url,
    }
    if not base_url:
        report.update(mode=BLOCKED, reason="no_host_requested")
        return report
    try:
        if opener is None:
            with urlopen(base_url, timeout=2) as response:
                response.read(1)
        else:
            opener(base_url)
    except (OSError, URLError, TimeoutError):
        report.update(mode=BLOCKED, reason="service_down")
        return report
    report.update(mode="service_up", reason="live_contrast_not_executed")
    return report


def build_report(
    text: str,
    *,
    base_url: str | None = None,
    opener: Callable[[str], Any] | None = None,
    capture: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Cite the open Observation row. A capture does not rewrite that row."""
    present = OPEN_ROW in text and OPEN_EVIDENCE in text and OPEN_MISSING in text
    return {
        "card": CARD,
        "wave": WAVE,
        "tip": TIP,
        "clear": CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "outcome": BLOCKED,
        "acceptance": ACCEPTANCE,
        "soft_ok": True,
        "soft_ok_label": BLOCKED,
        "overhead": None,
        "overhead_s": None,
        "zero_overhead": False,
        "dcp_works_on_wsl": False,
        "rs9_soft_ok_redone": False,
        "rs9_clear": RS9_CLEAR,
        "history_rewritten": False,
        "formula_changed": False,
        "link_up_is_overhead": False,
        "published_link_is_live_overhead": False,
        "live_observation_run": False,
        "dig_hold": True,
        "wave2_reopened": False,
        "cobalt_reopened": False,
        "scope": "LR-2/W3-2",
        "excluded": [
            "LR-3", "W3-4", "W3-5", "W3-6", "W3-7",
            "dig", "homepage", "#91", "wave-2 reopen",
            "cobalt", "#114", "#115",
        ],
        "gap": GAP,
        "gap_row_present": present,
        "kept_published_summary": KEPT_PHRASE,
        "not_closed_by": list(NOT_CLOSED_BY),
        "required_host": required_host(),
        "service": service_probe(base_url, opener=opener),
        "live": record_live_overhead(capture) if capture else None,
        "citations": CITATIONS,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="LR-2 live Observation on/off overhead report")
    parser.add_argument("--comparison", type=Path, default=DEFAULT_COMPARISON)
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--capture", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    capture = None
    if args.capture is not None:
        capture = json.loads(args.capture.read_text(encoding="utf-8"))
    report = build_report(
        args.comparison.read_text(encoding="utf-8"),
        base_url=args.base_url,
        capture=capture,
    )
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output is None:
        print(payload, end="")
    else:
        args.output.write_text(payload, encoding="utf-8")
        print(json.dumps({
            "wrote": str(args.output),
            "clear": report["clear"],
            "outcome": report["outcome"],
            "acceptance": report["acceptance"],
            "overhead": report["overhead"],
        }))


if __name__ == "__main__":
    main()
