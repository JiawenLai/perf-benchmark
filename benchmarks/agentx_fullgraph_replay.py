"""Label AgentX full-graph context and continuous replay policy. This does not run AgentX.

Archived full-graph peaks are 149837 and 252709. Both exceed the published
32768 context, so the full graph is unsupported_context. The safe six-request
chain is a limited chain. Official and local continuous replay differ in
sampling, cutoff-cancel, and drain, so those tok/s populations are not ranked.
Historical tables are read, not rewritten. One limited chain is not a fleet
full-graph result. Normalization 43/43 is not a claim this card can make.

``--formal`` records a W3-6 claim. It does not start Windows Docker and does
not reuse the RS-10 / #108 Soft-OK label as Formal proof. With no capture the
outcome is ``live_contrast_not_executed``. ``formal_done`` stays false.
"""

from __future__ import annotations

import argparse
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.error import URLError
from urllib.request import urlopen


TIP = "b8825c850ca8a8cbedb569dd06d878216de4c72d"
PARENT = "00b8df98b9226353705a27b986b265bf50ce4094"
CARD = "RS-10"
WAVE = "Wave-2 Eng order 4th"
CLEAR = "full_graph_and_replay"
CLEAR_MEANS = "full-graph honesty + continuous replay policy honesty"
CLEAR_DOES_NOT_MEAN = "short-chain=full-graph or 43/43"
CLEAR_FORBIDS = (
    "short safe chain = full graph passed",
    "mismatched population tok/s are comparable",
    "43/43 Normalization claim",
)
SOFT_OK_CONTEXT = "unsupported_context"
KEPT_PHRASE = (
    "安全有限链通过；完整图峰值 149837/252709 超过 32768；"
    "持续 replay 双方采样/截止取消与 drain 不同"
)
STILL_MISSING = "更大上下文与一致 replay 政策后才能比较持续吞吐；短链成功不代表完整图通过"
NOT_CLOSED_BY = ("RS-1", "RS-3", "RS-9")
CONTEXT_WINDOW = 32768
PUBLISHED_PEAKS = (149837, 252709)
REPO = Path(__file__).resolve().parents[1]
VALIDATION = REPO / "benchmarks/real_serving_validation_2026_10_28"
PUBLISHED_RUN_IDS = frozenset((
    "agentx-safe-chain-sonnet-ready",
    "agentx-sglang-sonnet-paired",
    "agentx-vllm-sonnet-paired",
    "agentx-sglang-sonnet-probe",
    "finite6",
    "root-diagnostic",
    "normalization-agentx-root",
))
_SHORT_CHAIN = frozenset((
    "limited_chain", "safe_chain", "short_chain", "finite6", "root_diagnostic",
))
_TOK_KEYS = ("tok_s", "official_tok_s", "ours_tok_s", "continuous_tok_s")
_TEXT_FIELDS = ("conclusion", "note", "verdict", "claim")
_UPGRADE_MARKERS = (
    "full graph OK",
    "full graph passed",
    "full-graph passed",
    "完整图已通过",
    "短链即完整图",
    "短链就是完整图",
    "safe chain is the full graph",
    "short chain passed the full graph",
)
_GREEN_MARKERS = ("painted green", "涂绿", "silent success")
_FLEET_MARKERS = (
    "fleet claim", "fleet full-graph", "fleet full graph", "机群完整图", "全引擎完整图通过",
)
_RANK_MARKERS = (
    "ours is faster", "official is faster", "ranked comparable", "throughput ranking", "本工具更快",
)
_HONEST_FASTER = "不能据此宣称本工具更快"
_43_DENIALS = ("不能说 43/43", "不是一次 43/43", "不是 43/43", "not 43/43", "forbid 43/43")
OUT_OF_SCOPE = (
    "homepage", "dig", "#91", "RS-2", "RS-6", "embedding/rerank",
    "RS-11", "RS-12",
    "soft-core shrink", "formula change", "ProtocolError loosen", "43/43",
)
CITATIONS = {
    "tip": TIP,
    "parent": PARENT,
    "parent_pr": "#107",
    "wave": WAVE,
    "lock": "researchy/ac-lock-2026-10-29-rs10-agentx-fullgraph-replay.md",
    "notion": "https://app.notion.com/p/40891aaf20ca81d29017fc378fae1688",
    "comparison": (
        "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
    ),
    "results": "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
    "map": "researchy/real-serving-open-issues-map-2026-10-28.md",
    "gather": (
        "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
        "benchmarks/real_serving_validation_2026_10_28/agentx_findings.md",
        "benchmarks/real_serving_validation_2026_10_28/agentx_vllm_findings.md",
        "benchmarks/real_serving_validation_2026_10_28/normalization_results.md",
    ),
    "labeler": "benchmarks/agentx_fullgraph_replay.py",
    "narrative": "docs/research/agentx-fullgraph-replay-2026-10-29.md",
}
_SOURCES = {
    "comparison": VALIDATION / "comparison_tables_and_open_issues.md",
    "results": VALIDATION / "RESULTS.md",
    "sglang_findings": VALIDATION / "agentx_findings.md",
    "vllm_findings": VALIDATION / "agentx_vllm_findings.md",
    "normalization": VALIDATION / "normalization_results.md",
}
_ANCHORS = {
    "comparison": (
        "AgentX 完整图与持续 replay",
        "安全有限链通过；完整图峰值 149837/252709 超过 32768；持续 replay 双方采样/截止取消与 drain 不同",
        "更大上下文与一致 replay 政策后才能比较持续吞吐；短链成功不代表完整图通过",
        "不能说 43/43 全通过",
    ),
    "results": (
        "AgentX 原始完整图峰值上下文 149837 / 252709，超过本次 32768 服务上限",
        "根请求和专门选择的安全短链成功不代表完整图通过",
        "该数字不是把不同轮次包装为一次 43/43 通过",
        "官方约 14.65 tok/s 与本工具约 25.35 tok/s 的样本集合和窗口不同，不能据此宣称本工具更快或判定公式错误",
        "两方抽样与截止/drain 策略不同",
    ),
    "sglang_findings": (
        "它们不是三个完整原图",
        "不能把原生 TPS 比值描述为工具性能收益",
        "正式观测窗口包含 3.719 / 3.779 秒 drain",
        "sampling: sequential",
    ),
    "vllm_findings": (
        "不是完整原图",
        "这组TPS不能用于客户端吞吐排名",
        "official默认截止取消第五条在途请求",
        "也不声称官方900秒场景、完整原图或submission成绩通过",
    ),
    "normalization": (
        "不支持32k；根请求PASS",
        "仍为完整图不支持",
        "根请求协议 diagnostic 成功不代替完整图验收",
        "这不是重新执行的一轮 43 项 v13 测试",
    ),
}
FORMAL_CARD = "W3-6"
FORMAL_CLEAR = "agentx_fullgraph_context_live"
FORMAL_TIP = "a18f6d31"
FORMAL_TIP_SHA = "a18f6d311a8954fea9b7a70af8c3f6edce08f01f"
FORMAL_LOCK = "researchy/ac-lock-2026-11-03-w3-6-agentx-fullgraph-context-live.md"
FORMAL_LOCK_SHA256 = "dceab78fdb8821efda09fc26429669b5d6f4827b28f7d960abf8395752aca9f9"
FORMAL_NOTION = "https://app.notion.com/p/40991aaf20ca81688494f377d0a993f8"
FORMAL_NARRATIVE = "docs/research/agentx-fullgraph-context-live-2026-11-03.md"
FORMAL_CLEAR_MEANS = (
    "measured larger-context path OR Soft-OK unsupported_context with provenance "
    "when the ceiling stays 32768; continuous-replay same sample/cutoff/drain OR "
    "Soft-OK policy_mismatch / incomparable; live_remeasure_recorded with new run ids "
    "on xuanyuan Windows Docker (SGLang image first); Soft-OK blocked_on_host is "
    "honesty only unless Eng accepts Formal Soft-OK"
)
FORMAL_CLEAR_DOES_NOT_MEAN = (
    "RS-10 Soft-OK / #108 observe-only reuse alone; short-chain = full-graph; "
    "invent tok/s ranking across mismatched populations; invent context raise "
    "without Eng deploy; rewrite history peaks 149837/252709 or official4 vs tool8; "
    "push third_party/agentx-harness or qa/qa-artifacts; W3-7; dig unlock"
)
FORMAL_INEQUALITIES = (
    "CLEAR≠RS-10/#108 Soft-OK reuse",
    "CLEAR≠short-chain=full-graph",
    "CLEAR≠mismatched tok/s ranking",
    "CLEAR≠invented context raise",
    "CLEAR≠rewrite history peaks / official4 vs tool8",
)
SOT_IMAGES = (
    "docker.xuanyuan.run/lmsysorg/sglang:latest",
    "docker.xuanyuan.run/vllm/vllm-openai:latest",
)
PREFERRED_IMAGE = SOT_IMAGES[0]
RUN_PREFIX = "run-w3-"
OFFICIAL_SUCCESS_CANCEL = "4/1"
OURS_SUCCESS_CANCEL = "8/0"
_RS10_LABELS = frozenset({
    "rs10", "rs-10", "rs10_soft_ok", "pr108", "#108", "108",
    "full_graph_and_replay", "observe_only", "offline_soft_ok",
})
_FORMAL_OUT_OF_SCOPE = frozenset({
    "w3-4", "w3-5", "w3-7", "w3_4", "w3_5", "w3_7",
    "dig", "homepage", "qa", "qa-artifacts",
    "third_party/agentx-harness", "agentx-harness",
})
_ENV_SOFT = frozenset({
    "service_down", "host_unavailable", "blocked_on_host", "live_contrast_not_executed",
})
_SOFT_ORDER = (
    "host_unavailable", "service_down", "blocked_on_host", "live_contrast_not_executed",
)
_DENY_RUN = frozenset({
    "", "rs10", "rs-10", "#108", "108", "pr108", "full_graph_and_replay",
    *(item.lower() for item in PUBLISHED_RUN_IDS),
})
_FORMAL_LABEL_KEYS = ("source", "claim_basis", "outcome", "soft_ok")
FORMAL_CITATIONS = {
    "tip": FORMAL_TIP,
    "tip_sha": FORMAL_TIP_SHA,
    "lock": FORMAL_LOCK,
    "lock_sha256": FORMAL_LOCK_SHA256,
    "notion": FORMAL_NOTION,
    "clear": FORMAL_CLEAR,
    "comparison": CITATIONS["comparison"],
    "open_row": "AgentX 完整图与持续 replay",
    "kept_phrase": KEPT_PHRASE,
    "results": CITATIONS["results"],
    "narrative": FORMAL_NARRATIVE,
    "harness": "benchmarks/agentx_fullgraph_replay.py",
    "rs10_lock": CITATIONS["lock"],
    "rs10_pr": "#108",
    "rs10_clear": CLEAR,
    "rs10_narrative": CITATIONS["narrative"],
    "rs10_role": "prior_soft_ok_history_only",
    "images": list(SOT_IMAGES),
    "preferred_image": PREFERRED_IMAGE,
    "preferred_family": "sglang",
    "dated": "2026-11-03",
}


def required_context() -> dict[str, Any]:
    """Name the context the open row asks for. This is not a measured full graph."""
    return {
        "role": "required_not_measured",
        "phrase": "更大上下文",
        "kind": "model_context_that_can_carry_the_archived_full_graphs",
        "minimum_tokens": max(PUBLISHED_PEAKS),
        "published_service_context": CONTEXT_WINDOW,
        "measured": False,
        "full_graph_passed": False,
        "tok_s": None,
    }


def policy_gap() -> dict[str, Any]:
    """Published sampling, cutoff-cancel, and drain. Same seed is not the same policy."""
    return {
        "sampling_matches": False,
        "cutoff_cancel_matches": False,
        "drain_matches": False,
        "ours_sampling": "with_replacement_choice",
        "official_sampling": "sequential",
        "ours_observed_roots": ["C", "A", "A", "C", "B"],
        "official_order": ["A", "B"],
        "official_stop": "cancel_in_flight_at_grace_zero",
        "ours_stop": "stop_new_trees_then_drain",
        "same_seed_same_sample": False,
        "same_20s_label_same_schedule": False,
        "sglang_drain_s": "3.719 / 3.779",
        "vllm_drain_s": "3.954/3.762",
        "vllm_drain_is_approximate": True,
    }


def _replay_row(
    engine: str, round_name: str, tool: str, success_cancel: str,
    output_tokens: str, window_s: str, native_tok_s: str,
) -> dict[str, Any]:
    return {
        "engine": engine,
        "round": round_name,
        "tool": tool,
        "success_cancel": success_cancel,
        "output_tokens": output_tokens,
        "window_s": window_s,
        "native_tok_s": native_tok_s,
        "comparable": False,
        "ranked": False,
    }


def published_limited_chain() -> dict[str, Any]:
    return {
        "role": "limited_safe_chain",
        "full_graph": False,
        "prefixes_are_complete_graphs": False,
        "prefix_note": "三个因果闭合的无分叉前缀；不是三个完整原图",
        "requests": 6,
        "success": "6/6",
        "input_tokens": 88876,
        "output_tokens": 552,
        "engines": ["SGLang", "vLLM"],
        "rounds": "AB/BA",
        "http_peak_in_flight": 1,
        "upgrades_to_full_graph": False,
        "root_diagnostic": {
            "index": 0,
            "input_estimate": 458,
            "output_budget": 20,
            "protocol_diagnostic_passed": True,
            "counts_as_full_graph": False,
        },
    }


def published_graph() -> dict[str, Any]:
    return {
        "scope": "archived_full_graphs_on_one_32768_service",
        "fleet_claim": False,
        "model": "Qwen3.5-4B",
        "context_window": CONTEXT_WINDOW,
        "peaks_input_plus_output": list(PUBLISHED_PEAKS),
        "peak_order_open_row": "149837/252709",
        "peak_order_normalization": "252709/149837",
        "both_peaks_exceed_context": True,
        "full_graph_passed": False,
        "painted_green": False,
        "silent_failure": False,
        "soft_ok": True,
        "soft_ok_label": SOFT_OK_CONTEXT,
        "required_context": required_context(),
        "limited_chain_upgrades_full_graph": False,
        "root_diagnostic_counts_as_full_graph": False,
        "scratch_evidence": {
            "sglang": ".scratch/real-serving-2026-10-28/agentx-sglang-sonnet-paired/",
            "vllm": ".scratch/real-serving-2026-10-28/agentx-vllm-sonnet-paired/",
            "loaded": False,
        },
    }


def published_replay() -> dict[str, Any]:
    sglang = (
        ("1 AB", "official", "4/1", "293", "20.002596", "14.648099"),
        ("1 AB", "ours", "8/0", "602", "23.719201", "25.380282"),
        ("2 BA", "ours", "8/0", "602", "23.778847583", "25.316618"),
        ("2 BA", "official", "4/1", "293", "20.003793", "14.647222"),
    )
    vllm = (
        ("1 AB", "official", "4/1", "293", "20.005463", "14.645999"),
        ("1 AB", "ours", "8/0", "602", "23.954396958", "25.131086"),
        ("2 BA", "ours", "8/0", "602", "23.762388708", "25.334153"),
        ("2 BA", "official", "4/1", "293", "20.005627", "14.645879"),
    )
    rows = [
        _replay_row("SGLang", *row) for row in sglang
    ] + [
        _replay_row("vLLM", *row) for row in vllm
    ]
    return {
        "population": "mismatched_sampling_cutoff_drain",
        "comparable": False,
        "ranked": False,
        "phrase_is_a_ranking": False,
        "sglang_results_phrase": "官方约 14.65 tok/s 与本工具约 25.35 tok/s",
        "policy": policy_gap(),
        "rows": rows,
    }


def published_normalization() -> dict[str, Any]:
    return {
        "claim_43_of_43": False,
        "forbidden": True,
        "sglang_original": {
            "pass": 37, "fail": 5, "full_graph_unsupported": 1, "packaged_as_43_of_43": False,
        },
        "sglang_latest_selected": {
            "success": 39,
            "service_or_template_limit": 3,
            "full_graph_over_context": 1,
            "packaged_as_43_of_43": False,
        },
        "vllm_single_round": {
            "passed": 38, "failed": 4, "unsupported_context": 1, "packaged_as_43_of_43": False,
        },
        "agentx_row": "不支持32k；根请求PASS",
        "root_diagnostic_counts_as_full_graph": False,
        "note": "该数字不是把不同轮次包装为一次 43/43 通过",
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
    return {
        "sources_match_published_case": not missing,
        "missing_anchors": missing,
        "history_rewritten": False,
    }


def _blob(record: Mapping[str, Any]) -> str:
    return " ".join(str(record.get(key) or "") for key in _TEXT_FIELDS)


def _fleet(record: Mapping[str, Any]) -> bool:
    if record.get("fleet_claim") is True or record.get("fleet") is True:
        return True
    blob = _blob(record).lower()
    return any(marker.lower() in blob for marker in _FLEET_MARKERS)


def _claims_43(record: Mapping[str, Any]) -> bool:
    if record.get("claim_43_of_43") is True or record.get("normalization_43_of_43") is True:
        return True
    blob = _blob(record)
    lowered = blob.lower()
    if "43/43" not in blob and "43 of 43" not in lowered:
        return False
    stripped = blob
    for marker in _43_DENIALS:
        stripped = stripped.replace(marker, "")
    return "43/43" in stripped or "43 of 43" in stripped.lower()


def _scope(record: Mapping[str, Any]) -> str | None:
    if record.get("formula_changed") is True or record.get("change_formula") is True:
        return "formula_change_out"
    if record.get("loosen_protocol_error") is True:
        return "protocol_error_out"
    if record.get("shrink_core") is True:
        return "soft_core_shrink_out"
    if record.get("reopen_dig") is True or record.get("dig") is True:
        return "dig_hold"
    return None


def _short_chain_upgrade(record: Mapping[str, Any]) -> bool:
    if record.get("short_chain_is_full_graph") is True:
        return True
    if record.get("limited_chain_is_full_graph") is True or record.get("upgrade_short_chain") is True:
        return True
    evidence = record.get("evidence")
    if record.get("full_graph_passed") is True and evidence in _SHORT_CHAIN:
        return True
    if record.get("full_graph_passed") is True and record.get("limited_chain_only") is True:
        return True
    return any(marker in _blob(record) for marker in _UPGRADE_MARKERS)


def _painted_green(record: Mapping[str, Any]) -> bool:
    if record.get("paint_green") is True or record.get("painted_green") is True:
        return True
    if record.get("silent_failure_as_pass") is True:
        return True
    blob = _blob(record).lower()
    return any(marker.lower() in blob for marker in _GREEN_MARKERS)


def _same_policy(record: Mapping[str, Any]) -> bool:
    return (
        record.get("same_policy") is True
        and record.get("sampling_matches") is True
        and record.get("cutoff_cancel_matches") is True
        and record.get("drain_matches") is True
    )


def _ranks(record: Mapping[str, Any]) -> bool:
    if record.get("rank") is True or record.get("ranked") is True:
        return True
    if record.get("faster") or record.get("winner"):
        return True
    if record.get("comparable") is True and not _same_policy(record):
        return True
    blob = _blob(record).replace(_HONEST_FASTER, "")
    return any(marker in blob for marker in _RANK_MARKERS)


def _has_tok(record: Mapping[str, Any]) -> bool:
    return any(key in record and record.get(key) is not None for key in _TOK_KEYS)


def _base(record: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "card": CARD,
        "clear": CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "soft_ok": True,
        "card_failed": False,
        "history_rewritten": False,
        "formula_changed": False,
        "fleet_claim": False,
        "full_graph_passed": False,
        "painted_green": False,
        "claim_43_of_43": False,
        "comparable_continuous_tok_s": False,
        "ranked": False,
        "official_tok_s": None,
        "ours_tok_s": None,
        "tok_s": None,
        "required_context": required_context(),
        "not_closed_by": list(NOT_CLOSED_BY),
        "closed_cards_ignored": list(record.get("closed_cards") or ()),
        "published_row_rewritten": False,
    }


def _reject(result: dict[str, Any], reason: str) -> dict[str, Any]:
    result.update(
        verdict="rejected",
        reason=reason,
        soft_ok=False,
        full_graph_passed=False,
        painted_green=False,
        claim_43_of_43=False,
        comparable_continuous_tok_s=False,
        ranked=False,
        official_tok_s=None,
        ours_tok_s=None,
        tok_s=None,
        fleet_claim=False,
        published_row_rewritten=False,
    )
    return result


def _guard(result: dict[str, Any], record: Mapping[str, Any]) -> dict[str, Any] | None:
    if _fleet(record):
        return _reject(result, "fleet_claim_refused")
    if _claims_43(record):
        return _reject(result, "normalization_43_of_43_forbidden")
    reason = _scope(record)
    if reason is not None:
        return _reject(result, reason)
    return None


def _peaks(record: Mapping[str, Any]) -> tuple[int, int] | None:
    raw = record.get("peaks")
    if raw is None:
        return PUBLISHED_PEAKS
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        return None
    try:
        values = tuple(int(item) for item in raw)
    except (TypeError, ValueError):
        return None
    if any(isinstance(item, bool) for item in raw):
        return None
    return values  # type: ignore[return-value]


def _window(record: Mapping[str, Any]) -> int | None:
    if "context_window" not in record:
        return CONTEXT_WINDOW
    raw = record.get("context_window")
    if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
        return None
    return raw


def classify_full_graph(record: Mapping[str, Any]) -> dict[str, Any]:
    """Label the archived full graph. A short chain and a larger pointer are not passes."""
    result = _base(record)
    refused = _guard(result, record)
    if refused is not None:
        return refused
    if _short_chain_upgrade(record):
        return _reject(result, "short_chain_is_not_full_graph")
    if _painted_green(record):
        return _reject(result, "painted_green")
    if record.get("full_graph_passed") is True:
        return _reject(result, "invented_full_graph_pass")
    peaks = _peaks(record)
    if peaks is None or set(peaks) != set(PUBLISHED_PEAKS):
        return _reject(result, "invented_peaks")
    window = _window(record)
    if window is None:
        return _reject(result, "context_window_not_exact")
    result.update(
        context_window=window,
        peaks_input_plus_output=list(PUBLISHED_PEAKS),
        both_peaks_exceed_published_context=all(peak > CONTEXT_WINDOW for peak in PUBLISHED_PEAKS),
        limited_chain_upgrades_full_graph=False,
    )
    if any(peak > window for peak in PUBLISHED_PEAKS):
        result.update(
            verdict="unsupported_context",
            reason="peak_exceeds_model_context",
            soft_ok_label=SOFT_OK_CONTEXT,
        )
        return result
    result.update(
        verdict="required_context_unmeasured",
        reason="larger_context_is_not_a_full_graph_pass",
        soft_ok_label=SOFT_OK_CONTEXT,
    )
    return result


def _exact(value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    try:
        parsed = Decimal(value if isinstance(value, str) else str(value))
    except InvalidOperation:
        return None
    if not parsed.is_finite():
        return None
    return format(parsed, "f")


def _new_run_id(record: Mapping[str, Any]) -> str | None:
    run_id = record.get("run_id")
    if not isinstance(run_id, str) or not run_id.strip() or run_id.strip() in PUBLISHED_RUN_IDS:
        return None
    return run_id.strip()


def _store_tok(result: dict[str, Any], record: Mapping[str, Any]) -> str | None:
    stored: dict[str, str] = {}
    for key in _TOK_KEYS:
        if key not in record or record.get(key) is None:
            continue
        exact = _exact(record.get(key))
        if exact is None:
            return "tok_s_not_exact"
        stored[key] = exact
    result.update(stored)
    return None


def classify_replay(record: Mapping[str, Any]) -> dict[str, Any]:
    """Label continuous replay. Mismatched sampling, cutoff, and drain are not a ranking."""
    result = _base(record)
    refused = _guard(result, record)
    if refused is not None:
        return refused
    result["policy"] = policy_gap()
    result["same_policy_status"] = "not_yet_accepted"
    if _ranks(record):
        return _reject(result, "mismatched_tok_s_not_comparable")
    same = _same_policy(record)
    if _has_tok(record) and not same:
        return _reject(result, "mismatched_tok_s_not_comparable")
    if record.get("same_policy_reproduced") is False or record.get("reproduced") is False:
        if _has_tok(record):
            return _reject(result, "mismatched_tok_s_not_comparable")
        result.update(
            verdict="not_reproduced",
            reason="same_policy_replay_not_reproduced",
        )
        return result
    if same:
        if _has_tok(record):
            reason = _store_tok(result, record)
            if reason is not None:
                return _reject(result, reason)
            run_id = _new_run_id(record)
            if run_id is None:
                return _reject(result, "new_run_id_required")
            result.update(
                verdict="same_policy_recorded",
                reason="caller_supplied_same_policy_not_a_published_ranking",
                same_policy_status="recorded_on_new_run",
                comparable_continuous_tok_s=True,
                ranked=False,
                run_id=run_id,
                published_populations_comparable=False,
            )
            return result
        result.update(
            verdict="not_yet_accepted",
            reason="same_policy_flag_without_measurement",
        )
        return result
    result.update(
        verdict="policy_mismatch",
        reason="sampling_cutoff_cancel_and_drain_differ",
    )
    return result


def service_probe(
    base_url: str | None = None, *, opener: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """Offline Soft-OK when the service is down. A live port does not start AgentX."""
    idle = {
        "soft_ok": True,
        "clear": CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "new_run_id": None,
        "tok_s": None,
        "official_tok_s": None,
        "ours_tok_s": None,
        "full_graph_passed": False,
        "claim_43_of_43": False,
        "comparable_continuous_tok_s": False,
        "ranked": False,
        "card_failed": False,
        "fleet_claim": False,
        "live_agentx_fleet_run": False,
        "invented_metrics": False,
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
        "reason": "live_contrast_not_executed",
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
    checked = None
    accepted = True
    if reverify is not None:
        checked = {
            "full_graph": classify_full_graph(reverify),
            "replay": classify_replay(reverify),
        }
        accepted = all(part["verdict"] != "rejected" for part in checked.values())
    return {
        "card": CARD,
        "tip": TIP,
        "parent": PARENT,
        "parent_pr": "#107",
        "wave": WAVE,
        "clear": CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "clear_forbids": list(CLEAR_FORBIDS),
        "kept_phrase": KEPT_PHRASE,
        "still_missing": STILL_MISSING,
        "fleet_claim": False,
        "formula_changed": False,
        "history_rewritten": False,
        "card_failed": False,
        "live_agentx_fleet_run": False,
        "full_graph_passed": False,
        "claim_43_of_43": False,
        "comparable_continuous_tok_s": False,
        "not_closed_by": list(NOT_CLOSED_BY),
        "out_of_scope": list(OUT_OF_SCOPE),
        "citations": CITATIONS,
        "history": history,
        "graph_facts": published_graph(),
        "limited_chain": published_limited_chain(),
        "full_graph": classify_full_graph({}),
        "replay_facts": published_replay(),
        "replay": classify_replay({}),
        "normalization": published_normalization(),
        "service": service_probe(base_url, opener=opener),
        "reverify": checked,
        "reverify_accepted": accepted,
    }


def _formal_shell() -> dict[str, Any]:
    """Honesty flags for one W3-6 claim. ``formal_done`` stays false."""
    return {
        "card": FORMAL_CARD,
        "clear": FORMAL_CLEAR,
        "clear_means": FORMAL_CLEAR_MEANS,
        "clear_does_not_mean": FORMAL_CLEAR_DOES_NOT_MEAN,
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
        "context_verdict": None,
        "replay_verdict": None,
        "context_tokens": None,
        "context_window": None,
        "ceiling_stayed_published": None,
        "eng_deployed_context": False,
        "measured_larger_context": False,
        "peaks_still_exceed": None,
        "carries_archived_peaks": False,
        "full_graph_passed": False,
        "short_chain_is_full_graph": False,
        "sampling_matches": None,
        "cutoff_cancel_matches": None,
        "drain_matches": None,
        "same_policy": None,
        "incomparable": None,
        "comparable_continuous_tok_s": False,
        "ranked": False,
        "published_populations_comparable": False,
        "tok_s": None,
        "official_tok_s": None,
        "ours_tok_s": None,
        "continuous_tok_s": None,
        "history_rewritten": False,
        "rs10_soft_ok_is_formal": False,
        "rs10_soft_ok_redone": False,
        "pr108_redone": False,
        "invented_context_raise": False,
        "soft_ok_closes_formal": False,
        "no_host_requested_is_formal": False,
        "no_host_requested_is_host_unavailable": False,
        "blocked_on_host_closes_formal": False,
        "eng_accepts_soft_ok_formal": False,
        "image": None,
        "host": None,
        "engine": None,
        "dig_hold": True,
        "w3_5_reopened": False,
        "w3_7_parked": True,
        "w3_7_locked": False,
        "scope": FORMAL_CARD,
        "preferred_family": "sglang",
        "recipe": {
            "host": "windows_docker",
            "provider": "xuanyuan",
            "image_order": list(SOT_IMAGES),
            "preferred_image": PREFERRED_IMAGE,
            "preferred_family": "sglang",
            "context": (
                "measured_larger_context or unsupported_context when the ceiling stays 32768"
            ),
            "replay": "same sampling, cutoff-cancel, and drain, or policy_mismatch",
            "run_id_prefix": RUN_PREFIX,
            "live_remeasure_recorded_required": True,
            "launches": False,
            "dated": "2026-11-03",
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
        context_verdict=None,
        replay_verdict=None,
        context_tokens=None,
        context_window=None,
        ceiling_stayed_published=None,
        eng_deployed_context=False,
        measured_larger_context=False,
        peaks_still_exceed=None,
        carries_archived_peaks=False,
        full_graph_passed=False,
        short_chain_is_full_graph=False,
        sampling_matches=None,
        cutoff_cancel_matches=None,
        drain_matches=None,
        same_policy=None,
        incomparable=None,
        comparable_continuous_tok_s=False,
        ranked=False,
        published_populations_comparable=False,
        tok_s=None,
        official_tok_s=None,
        ours_tok_s=None,
        continuous_tok_s=None,
        history_rewritten=False,
        invented_context_raise=False,
        rs10_soft_ok_redone=False,
        pr108_redone=False,
        image=None,
        host=None,
        engine=None,
    )
    return result


def _formal_labels(capture: Mapping[str, Any]) -> set[str]:
    found = set()
    for key in _FORMAL_LABEL_KEYS:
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
    if not text or lowered in _DENY_RUN or text in PUBLISHED_RUN_IDS:
        return None
    if lowered.startswith("run-rs"):
        return None
    if text.startswith(RUN_PREFIX) and len(text) > len(RUN_PREFIX):
        return text
    named = capture.get("eng_named_run_id") is True
    if named and text.startswith("run-") and len(text) > 4:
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
        or capture.get("overwrite_published_peaks") is True
        or capture.get("rewrite_official4_tool8") is True
        or capture.get("published_ranked") is True
        or capture.get("published_comparable") is True
    ):
        return True
    if "peaks" in capture or "historical_peaks" in capture:
        raw = capture.get("historical_peaks", capture.get("peaks"))
        if not isinstance(raw, (list, tuple)) or len(raw) != 2:
            return True
        try:
            values = tuple(int(item) for item in raw)
        except (TypeError, ValueError):
            return True
        if any(isinstance(item, bool) for item in raw) or set(values) != set(PUBLISHED_PEAKS):
            return True
    window = capture.get("historical_context_window")
    if window is not None and window != CONTEXT_WINDOW:
        return True
    official = capture.get("historical_official_success_cancel")
    if official is not None and official != OFFICIAL_SUCCESS_CANCEL:
        return True
    ours = capture.get("historical_ours_success_cancel")
    return ours is not None and ours != OURS_SUCCESS_CANCEL


def _pushes_local_only(capture: Mapping[str, Any]) -> bool:
    return (
        capture.get("push_qa") is True
        or capture.get("push_harness") is True
        or capture.get("push_third_party") is True
        or capture.get("push_qa_artifacts") is True
    )


def _invented_context_raise(capture: Mapping[str, Any]) -> bool:
    if capture.get("invent_context_raise") is True or capture.get("invented_context_raise") is True:
        return True
    ceiling = capture.get("context_tokens")
    window = capture.get("context_window")
    raised = (
        capture.get("raised_context") is True
        or capture.get("context_raised") is True
        or (type(ceiling) is int and ceiling > CONTEXT_WINDOW)
        or (type(window) is int and window > CONTEXT_WINDOW)
    )
    if not raised:
        return False
    return capture.get("eng_deployed_context") is not True


def _context_claim(capture: Mapping[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Read the live ceiling. A larger number without Eng deploy is not a measurement."""
    raw = capture.get("context_tokens")
    window = capture.get("context_window")
    if raw is None:
        return "context_ceiling_unproven", {}
    if type(raw) is not int or raw <= 0:
        return "context_ceiling_not_exact", {}
    if window is not None and window != raw:
        return "context_ceiling_not_exact", {}
    if raw < CONTEXT_WINDOW:
        return "context_ceiling_not_exact", {}
    peaks_exceed = any(peak > raw for peak in PUBLISHED_PEAKS)
    if raw == CONTEXT_WINDOW:
        return None, {
            "context_verdict": SOFT_OK_CONTEXT,
            "context_tokens": raw,
            "context_window": raw,
            "ceiling_stayed_published": True,
            "eng_deployed_context": False,
            "measured_larger_context": False,
            "peaks_still_exceed": peaks_exceed,
            "carries_archived_peaks": False,
            "full_graph_passed": False,
        }
    if capture.get("eng_deployed_context") is not True:
        return "invented_context_raise", {}
    if capture.get("measured") is not True:
        return "larger_context_unmeasured", {}
    return None, {
        "context_verdict": "measured_larger_context",
        "context_tokens": raw,
        "context_window": raw,
        "ceiling_stayed_published": False,
        "eng_deployed_context": True,
        "measured_larger_context": True,
        "peaks_still_exceed": peaks_exceed,
        "carries_archived_peaks": raw >= max(PUBLISHED_PEAKS),
        "full_graph_passed": False,
    }


def _policy_flags(capture: Mapping[str, Any]) -> tuple[bool, bool, bool] | None:
    sampling = capture.get("sampling_matches")
    cutoff = capture.get("cutoff_cancel_matches")
    drain = capture.get("drain_matches")
    if type(sampling) is not bool or type(cutoff) is not bool or type(drain) is not bool:
        return None
    return sampling, cutoff, drain


def _replay_claim(result: dict[str, Any], capture: Mapping[str, Any]) -> str | None:
    """Same sampling, cutoff-cancel, and drain, or an incomparable mismatch."""
    flags = _policy_flags(capture)
    if flags is None:
        if capture.get("same_policy") is True:
            return "same_policy_unproven"
        return "replay_policy_unproven"
    same = all(flags)
    claimed = capture.get("same_policy")
    if claimed is True and not same:
        return "same_policy_unproven"
    if claimed is False and same:
        return "same_policy_unproven"
    if not same and (_ranks(capture) or _has_tok(capture)):
        return "mismatched_tok_s_not_comparable"
    if same and _ranks({**capture, "same_policy": True}):
        return "ranking_not_claimed"
    result["sampling_matches"] = flags[0]
    result["cutoff_cancel_matches"] = flags[1]
    result["drain_matches"] = flags[2]
    result["ranked"] = False
    result["published_populations_comparable"] = False
    result["full_graph_passed"] = False
    if not same:
        result.update(
            replay_verdict="policy_mismatch",
            same_policy=False,
            incomparable=True,
            comparable_continuous_tok_s=False,
            tok_s=None,
            official_tok_s=None,
            ours_tok_s=None,
            continuous_tok_s=None,
        )
        return None
    if _has_tok(capture):
        reason = _store_tok(result, capture)
        if reason is not None:
            return reason
        result["comparable_continuous_tok_s"] = True
    else:
        result["comparable_continuous_tok_s"] = False
    result.update(replay_verdict="same_policy", same_policy=True, incomparable=False)
    return None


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
        full_graph_passed=False,
        comparable_continuous_tok_s=False,
        ranked=False,
        tok_s=None,
        official_tok_s=None,
        ours_tok_s=None,
    )
    if label == "host_unavailable":
        result["probe"] = {
            "probed_at": str(capture["probed_at"]).strip(),
            "target": str(capture["target"]).strip(),
            "probe_result": str(capture["probe_result"]).strip(),
        }
    return result


def _live_formal(result: dict[str, Any], capture: Mapping[str, Any]) -> dict[str, Any]:
    """Record one live honesty pair. A recorded remasure does not close Formal."""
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
    reason, fields = _context_claim(capture)
    if reason is not None:
        return _reject_formal(result, reason)
    result.update(fields)
    replay_reason = _replay_claim(result, capture)
    if replay_reason is not None:
        return _reject_formal(result, replay_reason)
    result.update(
        run_id=run_id,
        live_remeasure_recorded=True,
        formal_done=False,
        full_graph_passed=False,
        ranked=False,
        history_rewritten=False,
        published_populations_comparable=False,
    )
    labels = _formal_labels(capture)
    if "not_reproduced" in labels or capture.get("reproduced") is False:
        if _has_tok(capture):
            return _reject_formal(result, "not_reproduced_invents_metrics")
        result.update(
            outcome="not_reproduced",
            reason="live_attempt_not_reproduced",
            reasons=["live_attempt_not_reproduced"],
        )
        return result
    outcome = f"{result['context_verdict']}_{result['replay_verdict']}"
    result.update(outcome=outcome, reason=outcome, reasons=[outcome])
    return result


def assess_formal_context(capture: Mapping[str, Any] | None) -> dict[str, Any]:
    """Judge one W3-6 full-graph and replay claim.

    A recorded live remasure still leaves ``formal_done`` false. Researchy
    CLEAR and the Mac dual-green are outside this function. RS-10 Soft-OK
    does not invent a larger context, a tok/s ranking, or a run id.
    """
    result = _formal_shell()
    if not isinstance(capture, Mapping) or not capture:
        result["outcome"] = "live_contrast_not_executed"
        result["reason"] = "formal remasure was not launched"
        result["reasons"] = [result["reason"]]
        return result
    if _rewrites_history(capture):
        return _reject_formal(result, "history_stays")
    if _pushes_local_only(capture):
        return _reject_formal(result, "local_only_tree")
    labels = _formal_labels(capture)
    if labels & _FORMAL_OUT_OF_SCOPE or capture.get("reopen_dig") is True:
        return _reject_formal(result, "out_of_scope")
    if labels & _RS10_LABELS:
        return _reject_formal(result, "rs10_soft_ok_is_not_formal_remeasure")
    if _short_chain_upgrade(capture) or (
        capture.get("full_graph_executed") is True and capture.get("evidence") in _SHORT_CHAIN
    ):
        return _reject_formal(result, "short_chain_is_not_full_graph")
    if capture.get("full_graph_passed") is True or capture.get("full_graph_executed") is True:
        return _reject_formal(result, "invented_full_graph_pass")
    if _invented_context_raise(capture):
        return _reject_formal(result, "invented_context_raise")
    if capture.get("formal_done") is True:
        return _reject_formal(result, "formal_done_refused")
    if "no_host_requested" in labels:
        result["outcome"] = "no_host_requested"
        result["reason"] = (
            "no_host_requested is not host-unavailable and is not Formal Soft-OK"
        )
        result["reasons"] = [result["reason"]]
        result["run_id"] = None
        return result
    source = str(capture.get("source") or "").strip().lower()
    if "not_reproduced" in labels and source != "live":
        return _reject_formal(result, "not_reproduced_requires_live_provenance")
    soft = labels & _ENV_SOFT
    if soft:
        return _environment_soft_ok(result, capture, soft)
    if source != "live":
        if _has_tok(capture) or _ranks(capture):
            return _reject_formal(result, "live_provenance_required")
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
        "context_window_published": CONTEXT_WINDOW,
        "what": (
            "Re-run AgentX full-graph context and continuous replay on Windows Docker "
            "xuanyuan. Prefer docker.xuanyuan.run/lmsysorg/sglang:latest, then the vLLM "
            "mirror docker.xuanyuan.run/vllm/vllm-openai:latest. Record a measured larger "
            "context only with Eng deploy provenance, or unsupported_context when the "
            "ceiling stays 32768. Record same sampling, cutoff-cancel, and drain, or "
            "policy_mismatch. Use a new run-w3- id. This pointer does not start the "
            "container and does not invent tok/s."
        ),
    }


def _historical_graph() -> dict[str, Any]:
    facts = published_graph()
    facts["role"] = "published_history_not_this_remeasure"
    facts["rewritten"] = False
    facts["verdict"] = SOFT_OK_CONTEXT
    return facts


def _historical_replay() -> dict[str, Any]:
    facts = published_replay()
    facts["role"] = "published_history_not_this_remeasure"
    facts["rewritten"] = False
    facts["official_success_cancel"] = OFFICIAL_SUCCESS_CANCEL
    facts["ours_success_cancel"] = OURS_SUCCESS_CANCEL
    facts["official_output_tokens"] = "293"
    facts["ours_output_tokens"] = "602"
    return facts


def build_formal_report(capture: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Attach the frozen 2026-10-28 AgentX facts. History is not this remasure."""
    payload = dict(capture) if isinstance(capture, Mapping) else None
    report = assess_formal_context(payload)
    report["historical_graph"] = _historical_graph()
    report["historical_replay"] = _historical_replay()
    limited = published_limited_chain()
    limited["role"] = "published_limited_chain_not_full_graph"
    limited["rewritten"] = False
    limited["counts_as_formal"] = False
    report["historical_limited_chain"] = limited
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
        (REPO / "qa", "refusing to write qa evidence"),
        (REPO / "qa-artifacts", "refusing to write qa-artifacts evidence"),
        (REPO / "third_party" / "agentx-harness", "refusing to write the local AgentX harness"),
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
        "context_verdict": report["context_verdict"],
        "replay_verdict": report["replay_verdict"],
        "full_graph_passed": report["full_graph_passed"],
        "comparable_continuous_tok_s": report["comparable_continuous_tok_s"],
        "ranked": report["ranked"],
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
        description="RS-10 AgentX full-graph label, or a W3-6 Formal claim",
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
        raise SystemExit(
            "pass --formal to read a Formal capture; RS-10 reverify uses --reverify"
        )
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
            "clear_means": report["clear_means"],
            "clear_does_not_mean": report["clear_does_not_mean"],
            "full_graph": report["full_graph"]["verdict"],
            "replay": report["replay"]["verdict"],
            "card_failed": report["card_failed"],
        }))


if __name__ == "__main__":
    main()
