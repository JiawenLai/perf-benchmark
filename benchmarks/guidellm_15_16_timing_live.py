"""W3-4 Formal claim path for the GuideLLM 15/16 timing remasure.

The in-process handoff replay stays prior RS-2 / #97 history. This module
does not start Windows Docker, does not write ``benchmarks.json``, and does
not rewrite the 2026-10-28 native reports. With no capture the outcome is
``live_contrast_not_executed``. A supplied capture is judged by
``assess_formal_timing_claim``. ``formal_done`` stays false: Researchy CLEAR
and the Mac dual-green are outside this repository.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Mapping


if __name__ == "__main__" and __package__ in {None, ""}:
    _ROOT = Path(__file__).resolve().parents[1]
    if str(_ROOT) not in sys.path:
        sys.path.insert(0, str(_ROOT))

from benchmarks.cross_tool_runners.guidellm_completion import (  # noqa: E402
    CLEAR,
    CLEAR_DOES_NOT_MEAN,
    CLEAR_MEANS,
    FORMAL_INEQUALITIES,
    LOCK_PATH,
    NOTION_URL,
    PREFERRED_IMAGE,
    SOT_IMAGES,
    TIP,
    TIP_SHA,
    assess_formal_timing_claim,
)


REPO = Path(__file__).resolve().parents[1]
NATIVE_ROOT = REPO / "benchmarks/real_serving_validation_2026_10_28"
NARRATIVE = "docs/research/guidellm-15-16-timing-live-2026-11-03.md"
HISTORICAL_NATIVE = {
    "label": "2026-10-28 GuideLLM GSM8K C1",
    "expected_requests": 16,
    "exported_successes": 15,
    "processing_requests": 1,
    "process_exit_code": 0,
    "http200_stream_starts": 16,
    "input_tokens": 1106,
    "output_tokens": 1920,
    "rewritten": False,
    "role": "published_history_not_this_remeasure",
}
CITATIONS = {
    "tip": TIP,
    "tip_sha": TIP_SHA,
    "lock": LOCK_PATH,
    "notion": NOTION_URL,
    "clear": CLEAR,
    "comparison": (
        "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
    ),
    "open_row": "GuideLLM 少收口 1 条",
    "results": "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
    "review": "benchmarks/real_serving_validation_2026_10_28/guidellm_final_update_review.md",
    "shutdown": "docs/guidellm-completion-shutdown.md",
    "narrative": NARRATIVE,
    "harness": "benchmarks/guidellm_15_16_timing_live.py",
    "completion": "benchmarks/cross_tool_runners/guidellm_completion.py",
    "adapter": "benchmarks/cross_tool_runners/guidellm_aiperf.py",
    "rs2_lock": "researchy/ac-lock-2026-10-28-rs2-guidellm-completion.md",
    "rs2_clear": "researchy/clear-2026-10-29-pr97-rs2-guidellm.md",
    "rs2_role": "prior_soft_ok_history_only",
    "images": list(SOT_IMAGES),
    "preferred_image": PREFERRED_IMAGE,
}


def required_host() -> dict[str, Any]:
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
        "preferred_family": "vllm",
        "single_engine_ok": True,
        "what": (
            "Re-run the GuideLLM comparison that ended 15/16 on Windows Docker "
            "xuanyuan. SGLang image first, then the vLLM image that evidenced "
            "15/16. One engine is enough when Eng scopes it. A new run id and "
            "a monotonic live trace are required. This pointer does not start "
            "the container."
        ),
    }


def build_report(capture: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Attach the frozen 15/16 history to one claim. History is not the claim."""
    report = assess_formal_timing_claim(dict(capture) if isinstance(capture, Mapping) else None)
    report["historical_native"] = dict(HISTORICAL_NATIVE)
    host = required_host()
    if report["live_remeasure_recorded"]:
        host["executed"] = True
        host["measured"] = True
    report["required_host"] = host
    report["citations"] = dict(CITATIONS)
    report["clear_means"] = CLEAR_MEANS
    report["clear_does_not_mean"] = CLEAR_DOES_NOT_MEAN
    report["inequalities"] = list(FORMAL_INEQUALITIES)
    report["preferred_image"] = PREFERRED_IMAGE
    report["image_order"] = list(SOT_IMAGES)
    report["soft_ok_is_formal"] = False
    return report


def _forbidden_output(path: Path) -> str | None:
    if path.name == "benchmarks.json":
        return "refusing to write benchmarks.json"
    try:
        path.resolve().relative_to(NATIVE_ROOT.resolve())
    except ValueError:
        return None
    return "refusing to write inside the 2026-10-28 native reports"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="W3-4 GuideLLM 15/16 timing claim")
    parser.add_argument("--capture", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    capture = None
    if args.capture is not None:
        capture = json.loads(args.capture.read_text(encoding="utf-8"))
        if not isinstance(capture, dict):
            raise SystemExit("capture JSON must be an object")
    if args.output is not None:
        reason = _forbidden_output(args.output)
        if reason:
            raise SystemExit(reason)
    report = build_report(capture)
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    summary = {
        "clear": report["clear"],
        "outcome": report["outcome"],
        "acceptance": report["acceptance"],
        "formal_done": report["formal_done"],
        "live_remeasure_recorded": report["live_remeasure_recorded"],
        "run_id": report["run_id"],
        "exported_successes": report["exported_successes"],
        "measurement_complete": report["measurement_complete"],
        "soft_ok_closes_formal": report["soft_ok_closes_formal"],
        "dig_hold": report["dig_hold"],
        "inequalities": report["inequalities"],
    }
    if args.output is None:
        print(payload, end="")
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload, encoding="utf-8")
        print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
