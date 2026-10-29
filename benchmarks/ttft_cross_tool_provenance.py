"""Label cross-tool TTFT comparisons. This does not measure or rank engines.

Published seven-tool means are separate runs. A peer TTFT becomes our Trial
TTFT only after a shared request clock and the same first-output predicate
are recorded. Close TPOT does not prove those clocks match. Historical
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


TIP = "66ad6fa01e5378553bfb7492b08beba7beebaa4d"
CARD = "RS-1"
NOT_CLOSED_BY = ("RS-5", "RS-8")
REPO = Path(__file__).resolve().parents[1]
DEFAULT_COMPARISON = (
    REPO / "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
)
MATRIX_START = "## 原始七工具结果"
MATRIX_END = "## 修正 GuideLLM"
CITATIONS = {
    "tip": TIP,
    "lock": "researchy/ac-lock-2026-10-29-rs1-ttft-cross-tool.md",
    "notion": "https://app.notion.com/p/40891aaf20ca8119a2d2defcf2010918",
    "comparison": "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md",
    "results": "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
    "map": "researchy/real-serving-open-issues-map-2026-10-28.md",
    "gather": (
        "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
        "benchmarks/real_serving_validation_2026_10_28/vllm_seven_tool_results.md",
        "benchmarks/real_serving_validation_2026_10_28/sglang_seven_tool_results.md",
    ),
    "definitions": "docs/serving-benchmark-metrics.md",
    "provenance": "docs/research/ttft-cross-tool-provenance-2026-10-29.md",
}

# Tool-native clocks. Variants stay distinct; the 2026-10-28 matrix does not
# record which vLLM bench predicate produced each published mean.
DEFINITIONS: dict[str, dict[str, Any]] = {
    "perf-benchmark": {
        "send_clock": "request_ns at request send; client monotonic nanoseconds",
        "first_output": (
            "first_output_ns: transport read of the first SSE frame whose "
            "component mask is non-zero"
        ),
        "counts_role_only": False,
        "counts_usage_only": False,
        "source": "perf_benchmark/plugins/metrics/standard/formulas.py",
    },
    "vllm": {
        "send_clock": "time.perf_counter() before POST; process-local, not the Trial clock",
        "first_output_variants": {
            "pre_62341_and_vllm_0_32_0": (
                "first SSE JSON with a nonempty choices array; role-only and "
                "empty content qualify"
            ),
            "main_after_62341": (
                "content-free chat frames do not advance the clock; the "
                "predicate can match perf-benchmark Chat and is still another process"
            ),
        },
        "published_matrix_variant": "unmapped",
        "counts_role_only": "depends_on_unmapped_variant",
        "counts_usage_only": False,
        "source": "docs/serving-benchmark-metrics.md",
    },
    "sglang": {
        "send_clock": "request start inside the bench process",
        "first_output": "first nonempty content or reasoning_content",
        "counts_role_only": False,
        "counts_usage_only": False,
        "source": "benchmarks/real_serving_validation_2026_10_28/sglang_native.py",
    },
    "guidellm": {
        "send_clock": "request_start inside the GuideLLM process",
        "first_output": "first nonempty output iteration",
        "counts_role_only": False,
        "counts_usage_only": False,
        "source": "benchmarks/cross_tool_runners/normalize_clients.py",
    },
    "aiperf": {
        "send_clock": "request send timestamp inside the AIPerf process",
        "first_output": "first content response; usage-only excluded",
        "counts_role_only": False,
        "counts_usage_only": False,
        "percentile_note": "TTFT percentiles may include eligible failed requests",
        "source": "benchmarks/cross_tool_runners/normalize_clients.py",
    },
    "evalscope": {
        "send_clock": "request start inside the EvalScope process",
        "first_output": "first qualifying parsed response chunk; 2026-10-13 snapshot uses nonempty choices",
        "counts_role_only": True,
        "counts_usage_only": False,
        "source": "docs/research/cross-tool-metric-contracts-2026-10-13.md",
    },
    "aisbench": {
        "send_clock": "request start inside the AISBench process",
        "first_output": "first nonempty, non-comment, non-DONE SSE JSON, including role-only and usage-only",
        "counts_role_only": True,
        "counts_usage_only": True,
        "source": "docs/research/cross-tool-metric-contracts-2026-10-13.md",
    },
}

_PEER_KEYS = {
    "GuideLLM": "guidellm",
    "AISBench": "aisbench",
    "EvalScope": "evalscope",
    "vLLM bench": "vllm",
    "AIPerf": "aiperf",
    "SGLang bench": "sglang",
}


def _decimal(token: str) -> str | None:
    try:
        Decimal(token)
    except InvalidOperation:
        return None
    return token


def _side(cell: str, index: int) -> str | None:
    parts = [part.strip() for part in cell.split("/")]
    if len(parts) != 2:
        return None
    return _decimal(parts[index])


def _cells(line: str) -> list[str] | None:
    if not line.startswith("| ") or line.startswith("| ---") or line.startswith("| 工具"):
        return None
    cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
    return cells if len(cells) == 8 else None


def _concurrency(section: str) -> str:
    if "并发4" in section:
        return "C4"
    if "并发1" in section:
        return "C1"
    return "unknown"


def _residual(ours: str | None, peer: str | None) -> dict[str, Any] | None:
    if ours is None or peer is None:
        return None
    return {
        "kind": "published_mean_difference",
        "peer_minus_ours_ms": format(Decimal(peer) - Decimal(ours), "f"),
        "status": "warn",
        "measured_segment": False,
        "engine_ranking": False,
    }


def _tpot(ours: str | None, peer: str | None) -> dict[str, Any]:
    if ours is None or peer is None:
        return {"compared": False, "proves_first_output_alignment": False}
    return {
        "compared": True,
        "absolute_delta_ms": format(abs(Decimal(peer) - Decimal(ours)), "f"),
        "proves_first_output_alignment": False,
    }


def _pair(engine: str, section: str, ours: list[str], peer_name: str,
          peer: list[str], index: int, repetition: str) -> dict[str, Any]:
    our_ttft, peer_ttft = _side(ours[2], index), _side(peer[2], index)
    present = our_ttft is not None and peer_ttft is not None
    return {
        "engine": engine,
        "section": section,
        "concurrency": _concurrency(section),
        "repetition": repetition,
        "our_tool": "perf-benchmark",
        "peer_tool": peer_name,
        "peer_definition": _PEER_KEYS[peer_name],
        "kind": "published_aggregate",
        "clock": "separate_process",
        "first_output": "unmapped",
        "segment": "unobserved",
        "same_request": False,
        "published_our_ttft_ms": our_ttft,
        "published_peer_ttft_ms": peer_ttft,
        "published_our_tpot_ms": _side(ours[4], index),
        "published_peer_tpot_ms": _side(peer[4], index),
        "our_trial_ttft_ms": None,
        "verdict": "non_comparable" if present else "published_value_absent",
        "reason": "separate_runs_no_shared_request_clock" if present else "missing_published_ttft",
        "residual": _residual(our_ttft, peer_ttft),
        "tpot": _tpot(_side(ours[4], index), _side(peer[4], index)),
        "clear": "provenance",
        "engine_ranking": False,
        "formula_changed": False,
    }


def published_pairs(text: str) -> list[dict[str, Any]]:
    """Read the original seven-tool means. The EOS supplement is left untouched."""
    start, end = text.index(MATRIX_START), text.index(MATRIX_END)
    engine = section = None
    grouped: list[tuple[str, str, list[list[str]]]] = []
    rows: list[list[str]] = []

    def flush() -> None:
        nonlocal rows
        if engine and section and rows:
            grouped.append((engine, section, rows))
        rows = []

    for line in text[start:end].splitlines():
        if line.startswith("### "):
            flush()
            engine, section = line[4:].strip(), None
        elif line.startswith("#### "):
            flush()
            section = line[5:].strip()
        else:
            cells = _cells(line)
            if cells is not None:
                rows.append(cells)
            elif rows:
                flush()
    flush()
    pairs = []
    for engine, section, group in grouped:
        indexed = {cells[0].strip("*").strip(): cells for cells in group}
        ours = indexed.get("perf-benchmark")
        if ours is None:
            continue
        for name, cells in indexed.items():
            if name not in _PEER_KEYS:
                continue
            for index, repetition in ((0, "R1"), (1, "R2")):
                pairs.append(_pair(engine, section, ours, name, cells, index, repetition))
    return pairs


def _integer_ns(value: Any) -> int | None:
    if type(value) is not int:
        return None
    return value


def segment_send_to_first_output(stamps: Mapping[str, Any] | None,
                                 order: tuple[str, ...] = ("send", "first_output")) -> dict[str, Any]:
    """Opaque send→first-output span. Missing middles stay unobserved."""
    if order[0] != "send" or order[-1] != "first_output":
        return {"status": "rejected", "reason": "order_must_start_at_send_and_end_at_first_output"}
    if not stamps:
        return {"status": "unobserved", "reason": "no_stamps", "decomposition": "unobserved"}
    send, first = _integer_ns(stamps.get("send")), _integer_ns(stamps.get("first_output"))
    if "send" in stamps and stamps.get("send") is not None and send is None:
        return {"status": "rejected", "reason": "clock_not_integer_ns"}
    if "first_output" in stamps and stamps.get("first_output") is not None and first is None:
        return {"status": "rejected", "reason": "clock_not_integer_ns"}
    if send is None or first is None:
        missing = [name for name, value in (("send", send), ("first_output", first)) if value is None]
        return {"status": "unobserved", "reason": "missing_" + "_".join(missing),
                "missing": missing, "decomposition": "unobserved"}
    if first < send:
        return {"status": "rejected", "reason": "reversed_timing"}
    missing = [name for name in order if stamps.get(name) is None]
    span = first - send
    if missing:
        return {"status": "observed", "send_to_first_output_ns": span,
                "decomposition": "unobserved", "missing": missing, "parts": None}
    values = []
    for name in order:
        value = _integer_ns(stamps.get(name))
        if value is None:
            return {"status": "rejected", "reason": "clock_not_integer_ns"}
        values.append(value)
    if any(right < left for left, right in zip(values, values[1:])):
        return {"status": "rejected", "reason": "reversed_timing"}
    parts = [{"from": left, "to": right, "ns": right_ns - left_ns}
             for left, right, left_ns, right_ns in zip(order, order[1:], values, values[1:])]
    if sum(part["ns"] for part in parts) != span:
        return {"status": "rejected", "reason": "segments_do_not_sum"}
    return {"status": "observed", "send_to_first_output_ns": span,
            "decomposition": "observed", "parts": parts}


def _ms(ns: int) -> str:
    return format(Decimal(ns) / Decimal(1_000_000), "f")


def classify_same_request(record: Mapping[str, Any]) -> dict[str, Any]:
    """Map one request only when the clock and first-output predicate are the same."""
    order = tuple(record.get("order") or ("send", "first_output"))
    result: dict[str, Any] = {
        "card": CARD,
        "clear": "provenance",
        "engine_ranking": False,
        "formula_changed": False,
        "not_closed_by": list(NOT_CLOSED_BY),
        "closed_cards_ignored": list(record.get("closed_cards") or ()),
        "our_trial_ttft_ms": None,
        "peer_native_ttft_ms": record.get("peer_ttft_ms"),
        "tpot_proves_first_output_alignment": False,
        "request_id": record.get("request_id"),
    }
    if not record.get("request_id") or record.get("clock") != "shared_monotonic":
        result.update(verdict="non_comparable", reason="no_shared_request_clock", segment="unobserved")
        return result
    if record.get("first_output") != "same_predicate":
        result.update(verdict="semantics_unmapped", reason="first_output_predicate_not_mapped",
                      segment="unobserved")
        return result
    ours = segment_send_to_first_output(record.get("stamps"), order)
    result["segment"] = ours
    if ours["status"] == "rejected":
        result.update(verdict="rejected", reason=ours["reason"])
        return result
    if ours["status"] != "observed":
        result.update(verdict="segment_unobserved", reason=ours["reason"])
        return result
    result["our_trial_ttft_ms"] = _ms(ours["send_to_first_output_ns"])
    peer = segment_send_to_first_output(record.get("peer_stamps"), order)
    result["peer_segment"] = peer
    if peer["status"] == "rejected":
        result.update(verdict="rejected", reason=peer["reason"])
        return result
    if peer["status"] != "observed":
        result.update(verdict="mapped_peer_segment_unobserved", reason=peer["reason"])
        return result
    declared = record.get("peer_ttft_ms")
    measured = Decimal(_ms(peer["send_to_first_output_ns"]))
    if declared is not None and Decimal(str(declared)) != measured:
        result.update(verdict="rejected", reason="peer_ttft_disagrees_with_stamps")
        return result
    delta = ours["send_to_first_output_ns"] - peer["send_to_first_output_ns"]
    result.update(
        verdict="mapped_residual" if delta else "mapped_match",
        status="warn" if delta else "match",
        residual_ns=delta,
        measured_segment=True,
    )
    return result


def service_probe(base_url: str | None = None, *, opener: Callable[[str], Any] | None = None) -> dict[str, Any]:
    """Offline Soft-OK when the service is down. A live port does not invent TTFT."""
    if not base_url:
        return {"mode": "offline", "soft_ok": True, "clear": "provenance",
                "reason": "no_service_requested", "new_run_id": None, "measured_ttft_ms": None}
    try:
        if opener is None:
            with urlopen(base_url, timeout=2) as response:
                response.read(1)
        else:
            opener(base_url)
    except (OSError, URLError, TimeoutError):
        return {"mode": "offline", "soft_ok": True, "clear": "provenance",
                "reason": "service_down", "endpoint": base_url, "new_run_id": None,
                "measured_ttft_ms": None}
    return {"mode": "service_up", "soft_ok": True, "clear": "provenance",
            "reason": "scoped_c4_not_executed", "endpoint": base_url,
            "new_run_id": None, "measured_ttft_ms": None}


def build_report(text: str, *, base_url: str | None = None,
                 opener: Callable[[str], Any] | None = None) -> dict[str, Any]:
    pairs = published_pairs(text)
    c4_vllm = [pair for pair in pairs if pair["concurrency"] == "C4" and pair["peer_tool"] == "vLLM bench"]
    return {
        "card": CARD,
        "tip": TIP,
        "clear": "provenance",
        "engine_ranking": False,
        "formula_changed": False,
        "history_rewritten": False,
        "not_closed_by": list(NOT_CLOSED_BY),
        "gap": "published means have no shared request clock and no recorded first-output predicate",
        "citations": CITATIONS,
        "definitions": DEFINITIONS,
        "published_pairs": pairs,
        "c4_vllm_bench": c4_vllm,
        "service": service_probe(base_url, opener=opener),
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="RS-1 TTFT provenance report")
    parser.add_argument("--comparison", type=Path, default=DEFAULT_COMPARISON)
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    report = build_report(args.comparison.read_text(encoding="utf-8"), base_url=args.base_url)
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output is None:
        print(payload, end="")
    else:
        args.output.write_text(payload, encoding="utf-8")
        print(json.dumps({"wrote": str(args.output), "clear": report["clear"],
                          "pairs": len(report["published_pairs"])}))


if __name__ == "__main__":
    main()
