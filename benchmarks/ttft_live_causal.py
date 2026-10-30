"""Record a live same-request clock and its send→first-output segment.

RS-1 Soft-OK provenance stays as it is. Published seven-tool means are not
this measurement. An estimate is not a measured span. Tool-native first-output
definitions stay the RS-1 objects. This harness does not change a formula,
rank engines, or close every cross-tool TTFT gap.

When no serving host is probed, or the host is down, the gather stays
offline and not_yet_accepted. A supplied live capture is exposed as that
capture's segment. It does not accept the 2026-10-28 gather.
"""

from __future__ import annotations

import argparse
import json
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.error import URLError
from urllib.request import urlopen

from benchmarks.ttft_cross_tool_provenance import DEFINITIONS, segment_send_to_first_output


TIP = "04b636e9ca760876d954e43559edc5a907bc995e"
CARD = "LR-1"
WAVE = "W3-1"
CLEAR = "ttft_live_causal"
CLEAR_MEANS = "live same-request clock + send→first-output causal evidence"
CLEAR_DOES_NOT_MEAN = (
    "all cross-tool TTFT gaps gone; engine ranking; redo of RS-1 Soft-OK"
)
ACCEPTANCE = "not_yet_accepted"
NOT_CLOSED_BY = ("RS-1",)
NATIVE_DEFINITIONS = DEFINITIONS
OPEN_ROW = "工具间 TTFT 差异"
OPEN_MISSING = "同一请求时钟及发送/首输出语义的逐段对照，才能定位原因"
SECTION = "TTFT 的差异比解码阶段明显"
GAP = (
    "live same-request clock and send→first-output causal evidence "
    "beyond RS-1 Soft-OK labels"
)
REPO = Path(__file__).resolve().parents[1]
DEFAULT_COMPARISON = (
    REPO / "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
)
CITATIONS = {
    "tip": TIP,
    "lock": "researchy/ac-lock-2026-10-30-lr1-ttft-causal.md",
    "notion": "https://app.notion.com/p/40991aaf20ca81019f75d4ed5a3d1632",
    "comparison": "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md",
    "open_ttft_row": OPEN_ROW,
    "results": "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
    "map": "researchy/real-serving-open-issues-map-2026-10-28.md",
    "gather": (
        "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
        "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md",
        "benchmarks/real_serving_validation_2026_10_28/vllm_seven_tool_results.md",
        "benchmarks/real_serving_validation_2026_10_28/sglang_seven_tool_results.md",
    ),
    "rs1_lock": "researchy/ac-lock-2026-10-29-rs1-ttft-cross-tool.md",
    "rs1_provenance": "docs/research/ttft-cross-tool-provenance-2026-10-29.md",
    "narrative": "docs/research/ttft-live-causal-2026-10-30.md",
}
_NOT_LIVE = {
    "estimate": "estimate_is_not_measured",
    "published_mean": "published_mean_is_not_live_causal",
    "provenance": "rs1_provenance_is_not_live_causal",
}


def _ms(ns: int) -> str:
    """Display helper. The span itself stays an integer nanosecond difference."""
    return format(Decimal(ns) / Decimal(1_000_000), "f")


def _shell() -> dict[str, Any]:
    return {
        "card": CARD,
        "clear": CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "engine_ranking": False,
        "formula_changed": False,
        "gaps_closed": False,
        "history_rewritten": False,
        "rs1_soft_ok_redone": False,
        "not_closed_by": list(NOT_CLOSED_BY),
        "acceptance": ACCEPTANCE,
        "measured_ttft_ms": None,
        "measured_segment": False,
        "capture_recorded": False,
    }


def required_live_check() -> dict[str, Any]:
    """Pointer at the serving-host check. Recording this pointer does not run it."""
    return {
        "role": "required_not_measured",
        "kind": "live_same_request_clock_and_send_to_first_output",
        "phrase": OPEN_MISSING,
        "executed": False,
        "measured": False,
        "appointment_recorded": False,
        "what": (
            "One live request on one shared monotonic clock, with integer-nanosecond "
            "send and first_output stamps and that tool's native first-output predicate. "
            "RS-1 provenance labels are not this check."
        ),
    }


def _relate(ours: Mapping[str, Any], peer_capture: Mapping[str, Any]) -> dict[str, Any]:
    peer = record_live_causal(peer_capture)
    if peer["verdict"] != "live_causal":
        return peer
    peer["own_segment"] = "live_causal"
    if peer["request_id"] != ours["request_id"] or peer["clock_id"] != ours["clock_id"]:
        peer["verdict"] = "non_comparable"
        peer["reason"] = "no_shared_request_clock"
        return peer
    predicate = ours.get("predicate_id")
    if not predicate or predicate != peer.get("predicate_id"):
        peer["verdict"] = "semantics_unmapped"
        return peer
    delta = ours["send_to_first_output_ns"] - peer["send_to_first_output_ns"]
    peer["residual_ns"] = delta
    peer["verdict"] = "mapped_residual" if delta else "mapped_match"
    peer["status"] = "warn" if delta else "match"
    return peer


def record_live_causal(capture: Mapping[str, Any] | None) -> dict[str, Any]:
    """Expose one live send→first-output segment, or reject a non-live claim."""
    result = _shell()
    if not isinstance(capture, Mapping) or not capture:
        result.update(verdict="unobserved", reason="no_live_capture", segment="unobserved")
        return result
    source = capture.get("source")
    if source != "live":
        result.update(
            verdict="rejected",
            reason=_NOT_LIVE.get(source, "source_is_not_live"),
            segment="unobserved",
        )
        return result
    if capture.get("estimated") is True:
        result.update(verdict="rejected", reason="estimate_is_not_measured", segment="unobserved")
        return result
    tool = capture.get("tool")
    if tool not in DEFINITIONS:
        result.update(verdict="rejected", reason="unknown_tool", segment="unobserved")
        return result
    request_id = capture.get("request_id")
    clock_id = capture.get("clock_id")
    shared = (
        capture.get("clock") == "shared_monotonic"
        and type(request_id) is str and bool(request_id)
        and type(clock_id) is str and bool(clock_id)
    )
    if not shared:
        result.update(verdict="non_comparable", reason="no_shared_request_clock", segment="unobserved")
        return result
    order = tuple(capture.get("order") or ("send", "first_output"))
    segment = segment_send_to_first_output(capture.get("stamps"), order)
    result.update(
        segment=segment,
        tool=tool,
        native_definition=DEFINITIONS[tool],
        predicate_id=capture.get("predicate_id"),
        request_id=request_id,
        clock_id=clock_id,
    )
    if segment["status"] == "rejected":
        result.update(verdict="rejected", reason=segment["reason"])
        return result
    if segment["status"] != "observed":
        result.update(verdict="segment_unobserved", reason=segment.get("reason", "segment_unobserved"))
        return result
    span = segment["send_to_first_output_ns"]
    declared = capture.get("declared_ttft_ms")
    if declared is not None and Decimal(str(declared)) != Decimal(_ms(span)):
        result.update(verdict="rejected", reason="declared_ttft_disagrees_with_stamps")
        return result
    result.update(
        verdict="live_causal",
        capture_recorded=True,
        measured_segment=True,
        measurement_source="live_stamps",
        send_to_first_output_ns=span,
        measured_ttft_ms=_ms(span),
    )
    peer = capture.get("peer")
    if isinstance(peer, Mapping):
        result["peer"] = _relate(result, peer)
    return result


def service_probe(base_url: str | None = None, *, opener: Callable[[str], Any] | None = None) -> dict[str, Any]:
    """Offline Soft-OK when the host is absent or down. An open port starts no run."""
    report = {
        "soft_ok": True,
        "clear": CLEAR,
        "acceptance": ACCEPTANCE,
        "measured_ttft_ms": None,
        "new_run_id": None,
        "endpoint": base_url,
    }
    if not base_url:
        report.update(mode="offline", label="offline", reason="no_service_requested")
        return report
    try:
        if opener is None:
            with urlopen(base_url, timeout=2) as response:
                response.read(1)
        else:
            opener(base_url)
    except (OSError, URLError, TimeoutError):
        report.update(mode="offline", label="offline", reason="service_down")
        return report
    report.update(mode="service_up", label="live_check_not_executed", reason="live_check_not_executed")
    return report


def build_report(text: str, *, base_url: str | None = None,
                 opener: Callable[[str], Any] | None = None,
                 capture: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Cite the open TTFT row and expose a capture without rewriting history."""
    service = service_probe(base_url, opener=opener)
    distinct = (
        DEFINITIONS["perf-benchmark"]["first_output"]
        != DEFINITIONS["vllm"]["first_output_variants"]["pre_62341_and_vllm_0_32_0"]
    )
    return {
        "card": CARD,
        "wave": WAVE,
        "tip": TIP,
        "clear": CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "engine_ranking": False,
        "formula_changed": False,
        "gaps_closed": False,
        "history_rewritten": False,
        "rs1_soft_ok_redone": False,
        "rs1_clear": "provenance",
        "not_closed_by": list(NOT_CLOSED_BY),
        "acceptance": ACCEPTANCE,
        "soft_ok": True,
        "soft_ok_label": service["label"],
        "measured_ttft_ms": None,
        "published_means_are_live_causal": False,
        "live": record_live_causal(capture) if capture else None,
        "dig_hold": True,
        "wave2_reopened": False,
        "scope": "LR-1/W3-1",
        "excluded": [
            "LR-2", "LR-3", "W3-4", "W3-5", "W3-6", "W3-7",
            "dig", "homepage", "#91", "wave-2 reopen",
        ],
        "gap": GAP,
        "gap_row_present": OPEN_ROW in text and OPEN_MISSING in text and SECTION in text,
        "definitions_distinct": distinct,
        "native_tools": sorted(DEFINITIONS),
        "required_live_check": required_live_check(),
        "service": service,
        "citations": CITATIONS,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="LR-1 live TTFT causal report")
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
    payload = json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n"
    if args.output is None:
        print(payload, end="")
    else:
        args.output.write_text(payload, encoding="utf-8")
        print(json.dumps({
            "wrote": str(args.output),
            "clear": report["clear"],
            "acceptance": report["acceptance"],
            "service": report["service"]["reason"],
            "measured_ttft_ms": report["measured_ttft_ms"],
        }))


if __name__ == "__main__":
    main()
