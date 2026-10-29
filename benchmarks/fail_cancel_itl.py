"""Label the published fail/cancel and ITL gap. This does not run a load.

The 2026-10-28 main comparison is all-success. ITL was checked as event-interval
counts and a telescope mean. Per-interval percentiles and stddev were not
persisted and were not rebuilt. A dedicated non-zero fail/cancel contrast is
still required. Historical tables are read, not rewritten. Event-ITL and
token-ITL use different denominators; that mismatch is not a product bug.
Closed cards do not close this one.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.error import URLError
from urllib.request import urlopen


TIP = "aa0f3921536e8834b426470cfd47f1604abaf594"
PARENT = "26cfc87866c68aaf0d750c4b033c8b7178be7448"
CARD = "RS-12"
WAVE = "Wave-2 Eng order 6th"
CLEAR = "fail_cancel_and_itl"
CLEAR_MEANS = "fail/cancel population honesty + per-interval ITL honesty"
CLEAR_DOES_NOT_MEAN = (
    "invent fail rate from all-success runs; invent ITL percentiles without "
    "persistence/rebuild; treat Event-ITL vs token-ITL mismatch as a product bug"
)
CLEAR_FORBIDS = (
    "invent failure or cancel rates from all-success history",
    "invent ITL p50, p99, or stddev without persisted or rebuilt intervals",
    "treat the Event-ITL vs token-ITL denominator mismatch as a product bug",
    "close RS-12 because RS-1, RS-3, RS-9, RS-10, or RS-11 is done",
)
POPULATION_LABEL = "success_only_not_fail_cancel"
CONTRAST_STATUS = "fail_cancel_contrast_pending"
ACCEPTANCE = "not_yet_accepted"
ITL_LABEL = "itl_interval_not_persisted"
ITL_REBUILD_STATUS = "itl_rebuild_pending"
MISMATCH_LABEL = "event_vs_token_itl_non_bug"
KEPT_PHRASE = (
    "主比较全成功；ITL 独立核对事件数/望远镜均值，未重建未持久化逐间隔分位/标准差"
)
STILL_MISSING = "有非零失败/取消人口的专门真实对照，以及逐间隔证据；不能补造为已验证"
COMPLETE_GROUP = "16 成功、0 失败、0 取消"
EVENT_TOKEN_SENTENCE = (
    "官方 token ITL 应对照本工具 TPOT；本工具事件 ITL 的分母是输出事件间隔数"
    "（N_events−1），token ITL/TPOT 的分母是 completion_tokens−1，多 token 合并输出时"
    "数值自然不同。本次没有发现这一差异构成本项目 bug。"
)
NOT_CLOSED_BY = ("RS-1", "RS-3", "RS-9", "RS-10", "RS-11")
REPO = Path(__file__).resolve().parents[1]
VALIDATION = REPO / "benchmarks/real_serving_validation_2026_10_28"
_CARD_NAME = re.compile(r"RS-\d+")
_TEXT_FIELDS = ("conclusion", "note", "verdict", "claim")
_RATE_KEYS = (
    "fail_rate", "cancel_rate", "failure_rate", "cancel_ratio", "fail_ratio",
    "failure_ratio",
)
_ITL_KEYS = (
    "itl_p50", "itl_p99", "itl_stddev", "itl_p50_ms", "itl_p99_ms", "itl_std",
    "interval_p50", "interval_p99", "interval_stddev", "interval_std",
    "itl_percentile",
)
_RATE_NUMBER = re.compile(
    r"(?:fail(?:ure)?|cancel|失败|取消)\s*(?:rate|ratio|比率|率)\s*(?:is\s*)?(?:=|:|为|是)?\s*\d",
)
_ITL_NUMBER = re.compile(
    r"(?:itl|inter[- ]token|逐间隔).{0,48}?(?:p50|p99|p90|stddev|std|标准差|分位)"
    r"\s*(?:is\s*)?(?:=|:|为|是)?\s*\d",
)
_RATE_WORDS = (
    "fail rate is",
    "failure rate is",
    "cancel rate is",
    "失败率为",
    "取消率为",
    "失败率是",
    "取消率是",
    "失败率已验证",
    "取消率已验证",
    "verified fail rate",
    "verified cancel rate",
    "all-success fail rate",
    "全成功失败率",
    "失败率已验收",
    "取消率已验收",
)
_DONE_WORDS = (
    "all-success verifies fail/cancel",
    "all-success is fail/cancel done",
    "success-only closes rs-12",
    "success only is fail/cancel done",
    "全成功即失败取消已验收",
    "全成功已验收失败取消",
    "主比较全成功所以已验收",
    "主比较全成功即 done",
    "全成功即已验证失败取消",
)
_ITL_WORDS = (
    "itl p50 is",
    "itl p99 is",
    "itl stddev is",
    "itl percentiles verified",
    "percentiles rebuilt",
    "逐间隔 p50",
    "逐间隔 p99",
    "逐间隔标准差为",
    "分位已重建",
    "标准差已重建",
    "逐间隔分位已验证",
)
_BUG_WORDS = (
    "product bug",
    "产品 bug",
    "产品缺陷",
    "mismatch is a bug",
    "fix the itl",
    "fix event itl",
    "fix event-itl",
    "应当修复",
    "需要修复这一差异",
    "把事件 itl 改成",
    "treat the mismatch as a bug",
    "事件 itl 是 bug",
    "token itl mismatch is a bug",
)
_CLOSE_WORDS = (
    "rs-11 closes rs-12",
    "rs-1 closes rs-12",
    "rs-10 closes rs-12",
    "prior cards close rs-12",
    "because rs-11 is done, close rs-12",
    "rs-1/3/9/10/11 done closes rs-12",
    "wave-2 done so rs-12 is done",
    "因为 rs-11 完成所以关闭 rs-12",
    "前序完成即关闭 rs-12",
)
_REWRITE_WORDS = (
    "rewrite the usage table",
    "rewrite the cache table",
    "rewrite historical usage",
    "改写历史 usage",
    "改写缓存表",
    "回写 usage 表",
    "回写缓存表",
)
_INCIDENTAL_WORDS = (
    "aisbench stall is the fail/cancel contrast",
    "aisbench 取消就是本卡对照",
    "guidellm 15/16 is the fail population",
    "embedding failure is the contrast",
    "四个失败 run 就是非零对照",
    "normalization failures are the contrast",
)
_HONEST = (
    KEPT_PHRASE,
    STILL_MISSING,
    "正常完整组为每轮 16 成功、0 失败、0 取消",
    "不能外推为所有失败/取消边界均已真实服务验收。",
    "不能外推为所有失败/取消边界均已真实服务验收",
    "ITL只独立验证事件间隔数量与望远镜均值；单个间隔未持久化，未把其分位或标准差补造为已验证。"
    "完整成功组没有非零失败或取消人口，不能据此验收它们的非零分母语义。",
    "未独立重建未持久化的逐ITL分位或标准差。包括104token自然stop的不同分母场景；"
    "这些全成功组仍不能验证非零失败/取消cohort，亦不能替代空成功mean的typed事实红绿验证。",
    "ITL仅独立校验事件数/望远镜均值，未重建不可用的逐间隔分位或标准差。"
    "全成功样本不证明非零失败/取消cohort语义；每组16请求、两次重复不证明GPU饱和或稳定p99。",
    EVENT_TOKEN_SENTENCE,
    "这四个 Run 没有非零取消或混合成功/失败，不能称这些路径已真实服务验收。",
    "没有恢复 ITL 原间隔或分位数。",
    "Turn ITL mean 仅核对首尾事件跨度除以事件间隔数，未把事件数当 token，未恢复原始间隔、标准差或分位数。",
    "不虚构 HTTP 失败记录。",
    "完整成功组没有非零失败或取消人口，不能据此验收它们的非零分母语义。",
    "这些全成功组仍不能验证非零失败/取消cohort",
    "全成功样本不证明非零失败/取消cohort语义",
    "未把其分位或标准差补造为已验证",
    "未重建未持久化逐间隔分位/标准差",
    "不能补造为已验证",
    "本次没有发现这一差异构成本项目 bug。",
    "本次没有发现这一差异构成本项目 bug",
    "RS-1, RS-3, RS-9, RS-10, and RS-11 being done does not close RS-12",
    "不从全成功历史补造失败率",
    "不补造逐间隔分位",
)
OUT_OF_SCOPE = (
    "homepage", "dig", "#91", "RS-2", "RS-6", "embedding/rerank",
    "soft-core shrink", "formula change", "ProtocolError loosen",
)
DO_NOT_REDO = ("RS-1", "RS-3", "RS-9", "RS-10", "RS-11")
CITATIONS = {
    "tip": TIP,
    "tip_pr": "#109",
    "parent": PARENT,
    "parent_pr": "#108",
    "wave": WAVE,
    "lock": "researchy/ac-lock-2026-10-29-rs12-fail-cancel-itl.md",
    "notion": "https://app.notion.com/p/40891aaf20ca81b9b5c9cf629139ca29",
    "comparison": (
        "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
    ),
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
    "labeler": "benchmarks/fail_cancel_itl.py",
    "narrative": "docs/research/fail-cancel-itl-2026-10-29.md",
}
_SOURCES = {
    "comparison": VALIDATION / "comparison_tables_and_open_issues.md",
    "results": VALIDATION / "RESULTS.md",
    "sglang": VALIDATION / "sglang_seven_tool_results.md",
    "vllm": VALIDATION / "vllm_seven_tool_results.md",
    "natural_eos": VALIDATION / "natural_eos_control_results.md",
    "failed_facts": VALIDATION / "failed_facts_audit.md",
}
_ANCHORS = {
    "comparison": (
        "真实失败/取消统计与 ITL 细分核验",
        KEPT_PHRASE,
        STILL_MISSING,
        "正常完整组为每轮 16 成功、0 失败、0 取消",
        "不能外推为所有失败/取消边界均已真实服务验收。",
        "perf-benchmark 在两个引擎的原始矩阵中共 16 个独立组全部 16/16 成功",
    ),
    "results": (EVENT_TOKEN_SENTENCE,),
    "sglang": (
        "ITL只独立验证事件间隔数量与望远镜均值；单个间隔未持久化，未把其分位或标准差补造为已验证。"
        "完整成功组没有非零失败或取消人口，不能据此验收它们的非零分母语义。",
    ),
    "vllm": (
        "未独立重建未持久化的逐ITL分位或标准差。",
        "这些全成功组仍不能验证非零失败/取消cohort",
    ),
    "natural_eos": (
        "ITL仅独立校验事件数/望远镜均值，未重建不可用的逐间隔分位或标准差。",
        "全成功样本不证明非零失败/取消cohort语义",
    ),
    "failed_facts": (
        "这四个 Run 没有非零取消或混合成功/失败，不能称这些路径已真实服务验收。",
        "没有恢复 ITL 原间隔或分位数。",
        "未恢复原始间隔、标准差或分位数。",
        "不虚构 HTTP 失败记录。",
    ),
}


def required_contrast() -> dict[str, Any]:
    """Name the contrast the open row asks for. This is not a measured run."""
    return {
        "role": "required_not_measured",
        "phrase": "有非零失败/取消人口的专门真实对照，以及逐间隔证据",
        "kind": "dedicated_nonzero_fail_cancel_and_per_interval_itl",
        "must_be_dedicated_nonzero_fail_cancel": True,
        "must_persist_or_rebuild_per_interval_itl": True,
        "appointment_recorded": False,
        "measured": False,
        "executed": False,
        "fail_rate": None,
        "cancel_rate": None,
        "itl_p50": None,
        "itl_p99": None,
        "itl_stddev": None,
        "painted_green": False,
    }


def published_population() -> dict[str, Any]:
    return {
        "scope": "main_comparison_all_success",
        "main_comparison_all_success": True,
        "published_complete_group": COMPLETE_GROUP,
        "complete_group_sentence": "正常完整组为每轮 16 成功、0 失败、0 取消",
        "perf_benchmark_groups_sentence": (
            "perf-benchmark 在两个引擎的原始矩阵中共 16 个独立组全部 16/16 成功"
        ),
        "counts_are_a_verified_fail_rate": False,
        "counts_are_a_verified_cancel_rate": False,
        "nonzero_fail_cancel_population": False,
        "dedicated_contrast": False,
        "fail_rate": None,
        "cancel_rate": None,
        "fail_rate_verified": False,
        "cancel_rate_verified": False,
        "incidental_cases_are_not_the_contrast": True,
        "aisbench_stall_is_not_this_contrast": True,
        "guidellm_short_close_is_not_this_contrast": True,
        "normalization_failures_are_not_this_contrast": True,
        "failed_facts_audit_is_not_this_contrast": True,
        "soft_ok": True,
        "soft_ok_label": POPULATION_LABEL,
        "fail_cancel_contrast_status": CONTRAST_STATUS,
        "acceptance": ACCEPTANCE,
        "painted_green": False,
        "required_contrast": required_contrast(),
    }


def published_itl() -> dict[str, Any]:
    return {
        "checked": ["event_interval_count", "telescope_mean"],
        "per_interval_persisted": False,
        "per_interval_rebuilt": False,
        "percentiles_rebuilt": False,
        "stddev_rebuilt": False,
        "itl_p50": None,
        "itl_p99": None,
        "itl_stddev": None,
        "soft_ok": True,
        "soft_ok_label": ITL_LABEL,
        "rebuild_status": ITL_REBUILD_STATUS,
        "acceptance": ACCEPTANCE,
        "painted_green": False,
    }


def published_mismatch() -> dict[str, Any]:
    return {
        "soft_ok": True,
        "non_bug": True,
        "product_bug": False,
        "fix_applied": False,
        "label": MISMATCH_LABEL,
        "event_itl_denominator": "N_events−1",
        "token_itl_denominator": "completion_tokens−1",
        "token_itl_aligns_with": "TPOT",
        "mismatch_expected_when_multi_token_chunks": True,
        "published_sentence": EVENT_TOKEN_SENTENCE,
    }


def published_limits() -> list[str]:
    return [
        KEPT_PHRASE,
        STILL_MISSING,
        "正常完整组为每轮 16 成功、0 失败、0 取消",
        "不能外推为所有失败/取消边界均已真实服务验收。",
        "ITL只独立验证事件间隔数量与望远镜均值；单个间隔未持久化，未把其分位或标准差补造为已验证。"
        "完整成功组没有非零失败或取消人口，不能据此验收它们的非零分母语义。",
        "未独立重建未持久化的逐ITL分位或标准差。包括104token自然stop的不同分母场景；"
        "这些全成功组仍不能验证非零失败/取消cohort，亦不能替代空成功mean的typed事实红绿验证。",
        "ITL仅独立校验事件数/望远镜均值，未重建不可用的逐间隔分位或标准差。"
        "全成功样本不证明非零失败/取消cohort语义；每组16请求、两次重复不证明GPU饱和或稳定p99。",
        EVENT_TOKEN_SENTENCE,
        "这四个 Run 没有非零取消或混合成功/失败，不能称这些路径已真实服务验收。",
        "没有恢复 ITL 原间隔或分位数。",
        "不虚构 HTTP 失败记录。",
        "RS-1, RS-3, RS-9, RS-10, and RS-11 being done does not close RS-12",
    ]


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


def _stripped(record: Mapping[str, Any]) -> str:
    text = _blob(record).casefold()
    for phrase in sorted(_HONEST, key=len, reverse=True):
        text = text.replace(phrase.casefold(), " ")
    return text


def _has_rate(record: Mapping[str, Any], text: str) -> bool:
    if any(key in record and record.get(key) is not None for key in _RATE_KEYS):
        return True
    if record.get("fail_rate_verified") is True or record.get("cancel_rate_verified") is True:
        return True
    if any(marker in text for marker in _RATE_WORDS):
        return True
    return _RATE_NUMBER.search(text) is not None


def _has_itl_number(record: Mapping[str, Any], text: str) -> bool:
    if any(key in record and record.get(key) is not None for key in _ITL_KEYS):
        return True
    if any(marker in text for marker in _ITL_WORDS):
        return True
    return _ITL_NUMBER.search(text) is not None


def _mismatch_bug(record: Mapping[str, Any], text: str) -> bool:
    if record.get("product_bug") is True or record.get("fix_mismatch") is True:
        return True
    if record.get("treat_mismatch_as_bug") is True:
        return True
    return any(marker in text for marker in _BUG_WORDS)


def _incidental(record: Mapping[str, Any], text: str) -> bool:
    flags = (
        "aisbench_is_the_contrast",
        "guidellm_shortfall_is_the_contrast",
        "normalization_is_the_contrast",
        "failed_facts_audit_is_the_contrast",
        "use_incidental_as_contrast",
    )
    if any(record.get(flag) is True for flag in flags):
        return True
    return any(marker in text for marker in _INCIDENTAL_WORDS)


def _scope(record: Mapping[str, Any]) -> str | None:
    if record.get("formula_changed") is True or record.get("change_formula") is True:
        return "formula_change_out"
    if record.get("loosen_protocol_error") is True:
        return "protocol_error_out"
    if record.get("shrink_core") is True:
        return "soft_core_shrink_out"
    if record.get("reopen_dig") is True or record.get("dig") is True:
        return "dig_hold"
    if record.get("rewrite_usage_cache") is True or record.get("rewrite_history") is True:
        return "history_rewrite_forbidden"
    if record.get("rewrite_cache_table") is True:
        return "history_rewrite_forbidden"
    if record.get("redo_prior_card") is True:
        return "prior_card_redo_out"
    return None


def _closes(record: Mapping[str, Any], text: str) -> bool:
    if record.get("close_rs12") is True or record.get("closed_by_prior_cards") is True:
        return True
    if record.get("rs12_done_because_priors") is True:
        return True
    return any(marker in text for marker in _CLOSE_WORDS)


def _claim_reason(record: Mapping[str, Any], text: str) -> str | None:
    if _has_rate(record, text):
        return "invented_fail_cancel_rate"
    done = record.get("fail_cancel_done") is True or record.get("success_only_closes_population") is True
    if done or any(marker in text for marker in _DONE_WORDS):
        return "success_only_is_not_fail_cancel_done"
    if _has_itl_number(record, text):
        return "invented_itl"
    if _mismatch_bug(record, text):
        return "mismatch_is_not_a_product_bug"
    if _incidental(record, text):
        return "incidental_case_is_not_the_contrast"
    if any(marker in text for marker in _REWRITE_WORDS):
        return "history_rewrite_forbidden"
    if _closes(record, text):
        return "prior_cards_do_not_close"
    measured = (
        record.get("contrast_executed") is True
        or record.get("fail_cancel_contrast_measured") is True
        or record.get("population_accepted") is True
    )
    if measured:
        return "contrast_not_executed"
    rebuilt = (
        record.get("per_interval_persisted") is True
        or record.get("itl_rebuilt") is True
        or record.get("percentiles_rebuilt") is True
    )
    if rebuilt:
        return "itl_evidence_not_observed"
    return None


def _closed_cards(record: Mapping[str, Any]) -> list[str]:
    raw = record.get("closed_cards") or ()
    return [item for item in raw if isinstance(item, str) and _CARD_NAME.fullmatch(item)]


def _population_block(*, verdict: str, soft_ok: bool) -> dict[str, Any]:
    return {
        "verdict": verdict,
        "fail_cancel_contrast_status": CONTRAST_STATUS,
        "acceptance": ACCEPTANCE,
        "fail_rate": None,
        "cancel_rate": None,
        "soft_ok": soft_ok,
        "dedicated_contrast": False,
    }


def _itl_block(*, verdict: str, soft_ok: bool) -> dict[str, Any]:
    return {
        "verdict": verdict,
        "rebuild_status": ITL_REBUILD_STATUS,
        "acceptance": ACCEPTANCE,
        "itl_p50": None,
        "itl_p99": None,
        "itl_stddev": None,
        "per_interval_persisted": False,
        "per_interval_rebuilt": False,
        "soft_ok": soft_ok,
    }


def _mismatch_block(*, verdict: str, soft_ok: bool) -> dict[str, Any]:
    return {
        "verdict": verdict,
        "product_bug": False,
        "fix_applied": False,
        "non_bug": True,
        "soft_ok": soft_ok,
    }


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
        "fail_rate": None,
        "cancel_rate": None,
        "itl_p50": None,
        "itl_p99": None,
        "itl_stddev": None,
        "product_bug": False,
        "fix_applied": False,
        "painted_green": False,
        "invented_metrics": False,
        "population": _population_block(verdict=POPULATION_LABEL, soft_ok=True),
        "itl": _itl_block(verdict=ITL_LABEL, soft_ok=True),
        "event_vs_token": _mismatch_block(verdict=MISMATCH_LABEL, soft_ok=True),
        "required_contrast": required_contrast(),
        "fail_cancel_contrast_status": CONTRAST_STATUS,
        "itl_rebuild_status": ITL_REBUILD_STATUS,
        "acceptance": ACCEPTANCE,
        "not_closed_by": list(NOT_CLOSED_BY),
        "closed_cards_ignored": _closed_cards(record),
        "published_row_rewritten": False,
        "live_fail_cancel_run": False,
        "live_itl_rebuild": False,
    }


def _reject(result: dict[str, Any], reason: str) -> dict[str, Any]:
    result.update(
        verdict="rejected",
        reason=reason,
        soft_ok=False,
        fail_rate=None,
        cancel_rate=None,
        itl_p50=None,
        itl_p99=None,
        itl_stddev=None,
        product_bug=False,
        fix_applied=False,
        painted_green=False,
        invented_metrics=False,
        history_rewritten=False,
        formula_changed=False,
        published_row_rewritten=False,
        live_fail_cancel_run=False,
        live_itl_rebuild=False,
        population=_population_block(verdict="rejected", soft_ok=False),
        itl=_itl_block(verdict="rejected", soft_ok=False),
        event_vs_token=_mismatch_block(verdict="rejected", soft_ok=False),
        fail_cancel_contrast_status=CONTRAST_STATUS,
        itl_rebuild_status=ITL_REBUILD_STATUS,
        acceptance=ACCEPTANCE,
    )
    return result


def classify_case(record: Mapping[str, Any]) -> dict[str, Any]:
    """Label one caller record. Supplied rates and percentiles are not measurements."""
    result = _base(record)
    scoped = _scope(record)
    if scoped is not None:
        return _reject(result, scoped)
    text = _stripped(record)
    claim = _claim_reason(record, text)
    if claim is not None:
        return _reject(result, claim)
    absent = record.get("reproduced") is False or record.get("contrast_reproduced") is False
    if absent:
        result.update(
            verdict="not_reproduced",
            reason="dedicated_contrast_not_reproduced",
            population=_population_block(verdict="not_reproduced", soft_ok=True),
            itl=_itl_block(verdict=ITL_LABEL, soft_ok=True),
        )
        return result
    result.update(
        verdict=POPULATION_LABEL,
        reason="main_comparison_all_success_and_itl_intervals_not_rebuilt",
    )
    return result


def service_probe(
    base_url: str | None = None, *, opener: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """Offline Soft-OK when the service is down. A live port does not start a run."""
    idle = {
        "soft_ok": True,
        "clear": CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "new_run_id": None,
        "fail_rate": None,
        "cancel_rate": None,
        "itl_p50": None,
        "itl_p99": None,
        "itl_stddev": None,
        "product_bug": False,
        "fix_applied": False,
        "card_failed": False,
        "invented_metrics": False,
        "live_fail_cancel_run": False,
        "live_itl_rebuild": False,
        "population_label": POPULATION_LABEL,
        "fail_cancel_contrast_status": CONTRAST_STATUS,
        "itl_label": ITL_LABEL,
        "itl_rebuild_status": ITL_REBUILD_STATUS,
        "acceptance": ACCEPTANCE,
        "mismatch_label": MISMATCH_LABEL,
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
        checked = classify_case(reverify)
        accepted = checked["verdict"] != "rejected"
    case = classify_case({})
    return {
        "card": CARD,
        "tip": TIP,
        "parent": PARENT,
        "tip_pr": "#109",
        "parent_pr": "#108",
        "wave": WAVE,
        "clear": CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "clear_forbids": list(CLEAR_FORBIDS),
        "kept_phrase": KEPT_PHRASE,
        "still_missing": STILL_MISSING,
        "formula_changed": False,
        "history_rewritten": False,
        "card_failed": False,
        "fail_rate": None,
        "cancel_rate": None,
        "itl_p50": None,
        "itl_p99": None,
        "itl_stddev": None,
        "product_bug": False,
        "fix_applied": False,
        "painted_green": False,
        "live_fail_cancel_run": False,
        "live_itl_rebuild": False,
        "not_closed_by": list(NOT_CLOSED_BY),
        "do_not_redo": list(DO_NOT_REDO),
        "out_of_scope": list(OUT_OF_SCOPE),
        "soft_ok_keys": [
            POPULATION_LABEL,
            CONTRAST_STATUS,
            ACCEPTANCE,
            ITL_LABEL,
            ITL_REBUILD_STATUS,
            MISMATCH_LABEL,
        ],
        "citations": CITATIONS,
        "history": history,
        "population_facts": published_population(),
        "itl_facts": published_itl(),
        "mismatch_facts": published_mismatch(),
        "case": case,
        "service": service_probe(base_url, opener=opener),
        "reverify": checked,
        "reverify_accepted": accepted,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="RS-12 fail/cancel population and per-interval ITL honesty report",
    )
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
            "clear_means": report["clear_means"],
            "population": report["case"]["population"]["verdict"],
            "itl": report["case"]["itl"]["verdict"],
            "mismatch": report["case"]["event_vs_token"]["verdict"],
            "card_failed": report["card_failed"],
        }))


if __name__ == "__main__":
    main()
