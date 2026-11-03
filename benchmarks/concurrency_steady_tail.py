"""Label the published C1/C4 batch. This does not run a load and does not invent p99.

The 2026-10-28 matrix is C1/C4, 16 requests per group, and two repeats. That
sample is not a C1000 run, not GPU saturation, and not a stable p99. A
scheduled same-condition acceptance on a fixed idle load machine is still
required. Historical tables are read, not rewritten. One small batch is not
a fleet high-concurrency result. Closed cards do not close this one.

``--formal`` records a W3-7 claim. It does not start Windows Docker and does
not reuse the RS-11 / #109 Soft-OK label as Formal proof. With no capture the
outcome is ``live_contrast_not_executed``. ``formal_done`` stays false.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.error import URLError
from urllib.request import urlopen


TIP = "26cfc87866c68aaf0d750c4b033c8b7178be7448"
PARENT = "b8825c850ca8a8cbedb569dd06d878216de4c72d"
CARD = "RS-11"
WAVE = "Wave-2 Eng order 5th"
CLEAR = "concurrency_steady_tail"
CLEAR_MEANS = "scheduled same-condition acceptance honesty"
CLEAR_DOES_NOT_MEAN = "small-sample=C1000/p99 or invent rankings"
CLEAR_FORBIDS = (
    "extrapolate this C1/C4×16×2 sample into a C1000 or p99 ranking",
    "invent p99 numbers or ranks",
    "treat one C1/C4 batch as fleet high-concurrency acceptance",
)
SOFT_OK_LABEL = "small_sample_not_fleet"
KEPT_PHRASE = "本次仅 C1/C4、16 请求、两重复"
STILL_MISSING = (
    "固定空闲压测机上的预定同条件验收；不把这批小样本当作 C1000、GPU 饱和或稳定 p99 结论"
)
NOT_CLOSED_BY = ("RS-1", "RS-3", "RS-9", "RS-10")
REQUESTS_PER_GROUP = 16
REPEATS = 2
CONCURRENCY_CAPS = (1, 4)
CONCURRENCY_LABELS = ("C1", "C4")
REPO = Path(__file__).resolve().parents[1]
VALIDATION = REPO / "benchmarks/real_serving_validation_2026_10_28"
_P99_KEYS = (
    "p99", "p99_ms", "ttft_p99", "e2e_p99", "itl_p99", "tpot_p99", "tail_p99", "p99_rank",
)
_P99_NUMBER = re.compile(
    r"(?i)(?:ttft_|e2e_|itl_|tpot_|tail_)?p99\s*(?:is\s*)?(?:=|:|为|是)?\s*\d",
)
_TEXT_FIELDS = ("conclusion", "note", "verdict", "claim")
_HONEST = (
    "不把这批小样本当作 C1000、GPU 饱和或稳定 p99 结论",
    "不能证明饱和吞吐、稳定 p99 或高并发能力",
    "不能证明 GPU 饱和能力或稳定 p99",
    "不能证明GPU饱和能力或稳定尾延迟",
    "不能证明GPU饱和能力或稳定p99",
    "不证明GPU饱和或稳定p99",
    "此次未运行与任务无关的 C1000 实时校准，未声称严格客户端性能无回归",
    "不做实时客户端 C1000 性能校准。该矩阵验证功能和低并发行为，不能证明 GPU 饱和能力或稳定 p99。",
    "不做实时客户端 C1000 性能校准",
    "不足以建立稳定性能排名",
    "不据小样本给引擎或工具排性能名次",
    "未声称严格客户端性能无回归",
    "不能外推",
    "不外推",
    "闸外勿外推",
)
_EXTRAPOLATE = (
    "small sample is c1000",
    "this batch is c1000",
    "this sample is c1000",
    "小样本即 c1000",
    "小样本就是 c1000",
    "小样本当作 c1000",
    "extrapolate to c1000",
    "extrapolate to p99",
    "外推为 c1000",
    "外推为 p99",
    "外推到 c1000",
    "外推到 p99",
    "外推成 c1000",
    "外推成 p99",
)
_C1000_PASS = (
    "c1000 passed",
    "c1000 已通过",
    "c1000通过",
    "passed c1000",
    "fleet c1000",
    "c1000 验收通过",
)
_GPU = (
    "gpu 饱和",
    "gpu饱和",
    "gpu saturated",
    "gpu saturation confirmed",
    "已证明 gpu 饱和",
    "已证明gpu饱和",
)
_STABLE = (
    "stable p99",
    "p99 is stable",
    "稳定 p99",
    "稳定p99",
    "稳定尾延迟",
)
_RANK = (
    "p99 ranking",
    "p99 rank",
    "p99 排名",
    "尾延迟排名",
)
_FLEET = (
    "fleet claim",
    "fleet high-concurrency",
    "fleet c1000 acceptance",
    "机群高并发已验收",
    "机群高并发通过",
)
OUT_OF_SCOPE = (
    "homepage", "dig", "#91", "RS-2", "RS-6", "embedding/rerank", "RS-12",
    "soft-core shrink", "formula change", "ProtocolError loosen",
)
CITATIONS = {
    "tip": TIP,
    "tip_pr": "#108",
    "parent": PARENT,
    "parent_pr": "#106",
    "wave": WAVE,
    "lock": "researchy/ac-lock-2026-10-29-rs11-concurrency-steady-tail.md",
    "notion": "https://app.notion.com/p/40891aaf20ca817caea4cd2e84998147",
    "comparison": (
        "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
    ),
    "results": "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
    "map": "researchy/real-serving-open-issues-map-2026-10-28.md",
    "gather": (
        "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
        "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md",
        "benchmarks/real_serving_validation_2026_10_28/README.md",
        "benchmarks/real_serving_validation_2026_10_28/sglang_seven_tool_results.md",
        "benchmarks/real_serving_validation_2026_10_28/vllm_seven_tool_results.md",
        "benchmarks/real_serving_validation_2026_10_28/natural_eos_control_results.md",
    ),
    "labeler": "benchmarks/concurrency_steady_tail.py",
    "narrative": "docs/research/concurrency-steady-tail-2026-10-29.md",
}
FORMAL_CARD = "W3-7"
FORMAL_CLEAR = "concurrency_steady_tail_live"
FORMAL_TIP = "38e9f3bb"
FORMAL_TIP_SHA = "38e9f3bbf48248ccf488497ebc80688cd189eab3"
FORMAL_LOCK = "researchy/ac-lock-2026-11-03-w3-7-concurrency-steady-tail-live.md"
FORMAL_LOCK_SHA256 = None
FORMAL_NOTION = "https://app.notion.com/p/40991aaf20ca819bb9e9c407c4a436c1"
FORMAL_NARRATIVE = "docs/research/concurrency-steady-tail-live-2026-11-03.md"
FORMAL_CLEAR_MEANS = (
    "scheduled same-condition high-concurrency / long steady-state / tail-latency "
    "live remasure on xuanyuan Windows Docker; live_remeasure_recorded with new "
    "run-w3- ids OR Eng-accepted Soft-OK residual (scheduled_acceptance_pending / "
    "small_sample_not_fleet / not_reproduced) with provenance; formal_done stays "
    "false until Formal CLEAR∥Mac dual-green"
)
FORMAL_CLEAR_DOES_NOT_MEAN = (
    "Soft-OK #109 / RS-11 observe-only reuse alone; C1/C4×16×2 = C1000 / GPU "
    "saturation / stable p99; invent p99 rankings from 16×2; invent C1000 PASS "
    "without an Eng/QA booked idle-machine run; rewrite 2026-10-28 tables or "
    "#109 Soft-OK labels as Formal proof; blocked_on_host / no_host_requested "
    "alone while Eng prefers live; reopen W3-4/W3-5/W3-6; dig unlock"
)
FORMAL_INEQUALITIES = (
    "CLEAR≠#109/RS-11 Soft-OK reuse",
    "CLEAR≠C1/C4×16×2=C1000/GPU saturation/stable p99",
    "CLEAR≠invented p99 ranking from 16×2",
    "CLEAR≠invented C1000 PASS without a booked idle-machine run",
    "CLEAR≠blocked_on_host/no_host_requested alone",
)
OPEN_ROW = "高并发、长稳态、尾延迟"
COMPARISON_LINE = 171
COMPARISON_LINE_SENTENCE = "不能证明饱和吞吐、稳定 p99 或高并发能力"
RESULTS_HONESTY = (
    "样本量适合验证互操作及计算事实，不足以建立稳定性能排名",
    "不据小样本给引擎或工具排性能名次",
    "此次未运行与任务无关的 C1000 实时校准，未声称严格客户端性能无回归",
)
SOT_IMAGES = (
    "docker.xuanyuan.run/lmsysorg/sglang:latest",
    "docker.xuanyuan.run/vllm/vllm-openai:latest",
)
PREFERRED_IMAGE = SOT_IMAGES[0]
RUN_PREFIX = "run-w3-"
RESIDUALS = (
    "scheduled_acceptance_pending",
    "small_sample_not_fleet",
    "not_reproduced",
)
_RS11_LABELS = frozenset({
    "rs11", "rs-11", "rs11_soft_ok", "pr109", "#109", "109",
    "concurrency_steady_tail", "observe_only", "offline_soft_ok",
})
_FORMAL_OUT_OF_SCOPE = frozenset({
    "w3-4", "w3-5", "w3-6", "w3_4", "w3_5", "w3_6",
    "dig", "homepage", "#116", "codex", "codex-116", "weekly", "weekly_deltas",
    "qa", "qa-artifacts", "third_party/agentx-harness", "agentx-harness",
})
_ENV_SOFT = frozenset({
    "service_down", "host_unavailable", "blocked_on_host", "live_contrast_not_executed",
})
_SOFT_ORDER = (
    "host_unavailable", "service_down", "blocked_on_host", "live_contrast_not_executed",
)
_DENY_RUN = frozenset({
    "", "rs11", "rs-11", "#109", "109", "pr109", "concurrency_steady_tail",
    "c1/c4×16×2", "c1/c4x16x2",
})
_FORMAL_LABEL_KEYS = ("source", "claim_basis", "outcome", "soft_ok", "residual")
_BOOKING_KEYS = (
    "eng_qa_booked_idle_machine",
    "appointment_recorded",
    "same_condition",
    "fixed_idle_load_machine",
)
_ACCEPTANCE_CLAIM_KEYS = (
    "high_concurrency_acceptance",
    "long_steady_state_acceptance",
    "tail_latency_acceptance",
)
FORMAL_CITATIONS = {
    "tip": FORMAL_TIP,
    "tip_sha": FORMAL_TIP_SHA,
    "tip_parent_pr": "#129",
    "tip_parent_clear": "agentx_fullgraph_context_live",
    "lock": FORMAL_LOCK,
    "lock_sha256": FORMAL_LOCK_SHA256,
    "lock_sha256_known": False,
    "notion": FORMAL_NOTION,
    "clear": FORMAL_CLEAR,
    "comparison": CITATIONS["comparison"],
    "comparison_line": COMPARISON_LINE,
    "comparison_line_sentence": COMPARISON_LINE_SENTENCE,
    "open_row": OPEN_ROW,
    "kept_phrase": KEPT_PHRASE,
    "still_missing": STILL_MISSING,
    "results": CITATIONS["results"],
    "results_honesty": list(RESULTS_HONESTY),
    "narrative": FORMAL_NARRATIVE,
    "harness": "benchmarks/concurrency_steady_tail.py",
    "rs11_lock": CITATIONS["lock"],
    "rs11_pr": "#109",
    "rs11_clear": CLEAR,
    "rs11_narrative": CITATIONS["narrative"],
    "rs11_role": "prior_soft_ok_history_only",
    "images": list(SOT_IMAGES),
    "preferred_image": PREFERRED_IMAGE,
    "preferred_family": "sglang",
    "dated": "2026-11-03",
}
_SOURCES = {
    "comparison": VALIDATION / "comparison_tables_and_open_issues.md",
    "results": VALIDATION / "RESULTS.md",
    "readme": VALIDATION / "README.md",
    "sglang": VALIDATION / "sglang_seven_tool_results.md",
    "vllm": VALIDATION / "vllm_seven_tool_results.md",
    "natural_eos": VALIDATION / "natural_eos_control_results.md",
}
_ANCHORS = {
    "comparison": (
        "高并发、长稳态、尾延迟",
        "本次仅 C1/C4、16 请求、两重复",
        "固定空闲压测机上的预定同条件验收；不把这批小样本当作 C1000、GPU 饱和或稳定 p99 结论",
        "C1/C4 分别表示并发上限 1/4",
        "不能证明饱和吞吐、稳定 p99 或高并发能力",
    ),
    "results": (
        "各负载分别测 C1、C4，两次独立重复",
        "样本量适合验证互操作及计算事实，不足以建立稳定性能排名",
        "此次未运行与任务无关的 C1000 实时校准，未声称严格客户端性能无回归",
        "不据小样本给引擎或工具排性能名次",
        "每引擎预定 56 组、896 个测量请求",
    ),
    "readme": (
        "不做实时客户端 C1000 性能校准。该矩阵验证功能和低并发行为，不能证明 GPU 饱和能力或稳定 p99。",
        "并发 1、4；各 2 次",
    ),
    "sglang": (
        "两次重复、每组16请求适合验证功能与口径，不能证明GPU饱和能力或稳定尾延迟。",
    ),
    "vllm": (
        "每组16请求与两次重复适合查功能/完整性/口径，不能证明GPU饱和能力或稳定p99。",
    ),
    "natural_eos": (
        "每组16请求、两次重复不证明GPU饱和或稳定p99。",
    ),
}


def required_acceptance() -> dict[str, Any]:
    """Name the acceptance the open row asks for. This is not a measured run."""
    return {
        "role": "required_not_measured",
        "phrase": "固定空闲压测机上的预定同条件验收",
        "kind": "scheduled_same_condition_acceptance",
        "host": "fixed_idle_load_machine",
        "must_be_fixed_idle_load_machine": True,
        "must_be_same_condition": True,
        "must_be_scheduled_in_advance": True,
        "appointment_recorded": False,
        "measured": False,
        "executed": False,
        "c1000_passed": False,
        "gpu_saturated": False,
        "stable_p99": False,
        "p99": None,
        "p99_rank": None,
        "ranked": False,
    }


def published_batch() -> dict[str, Any]:
    return {
        "scope": "one_c1_c4_matrix_not_a_fleet",
        "fleet_claim": False,
        "shape": "C1/C4×16×2",
        "concurrency_labels": list(CONCURRENCY_LABELS),
        "concurrency_caps": list(CONCURRENCY_CAPS),
        "concurrency_cap_meaning": "C1/C4 分别表示并发上限 1/4",
        "requests_per_group": REQUESTS_PER_GROUP,
        "repeats": REPEATS,
        "loads": ["fixed_random_16", "gsm8k_official_test_first_16"],
        "engines": ["SGLang", "vLLM"],
        "planned_groups_per_engine": 56,
        "planned_measurement_requests_per_engine": 896,
        "planned_total_is_serial_small_groups": True,
        "planned_total_is_not_concurrency": True,
        "c1000": False,
        "c1000_calibration_ran": False,
        "c1000_passed": False,
        "gpu_saturated": False,
        "stable_p99": False,
        "high_concurrency_acceptance": False,
        "long_steady_state_acceptance": False,
        "tail_latency_acceptance": False,
        "p99": None,
        "p99_rank": None,
        "ranked": False,
        "painted_green": False,
        "soft_ok": True,
        "soft_ok_label": SOFT_OK_LABEL,
        "scheduled_acceptance_status": "scheduled_acceptance_pending",
        "acceptance": "not_yet_accepted",
        "required_acceptance": required_acceptance(),
        "published_limits": [
            KEPT_PHRASE,
            STILL_MISSING,
            "不能证明饱和吞吐、稳定 p99 或高并发能力",
            "两次重复、每组16请求适合验证功能与口径，不能证明GPU饱和能力或稳定尾延迟。",
            "每组16请求与两次重复适合查功能/完整性/口径，不能证明GPU饱和能力或稳定p99。",
            "每组16请求、两次重复不证明GPU饱和或稳定p99。",
            "不做实时客户端 C1000 性能校准。该矩阵验证功能和低并发行为，不能证明 GPU 饱和能力或稳定 p99。",
            "此次未运行与任务无关的 C1000 实时校准，未声称严格客户端性能无回归",
        ],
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


def _stripped(record: Mapping[str, Any]) -> str:
    text = _blob(record)
    for phrase in sorted(_HONEST, key=len, reverse=True):
        text = text.replace(phrase, "")
    return text.casefold()


def _fleet(record: Mapping[str, Any]) -> bool:
    if record.get("fleet_claim") is True or record.get("fleet") is True:
        return True
    return any(marker in _stripped(record) for marker in _FLEET)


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


def _rewrites_shape(record: Mapping[str, Any]) -> bool:
    concurrency = record.get("concurrency")
    if concurrency in (1000, "C1000", "c1000"):
        return True
    if record.get("treat_planned_total_as_concurrency") is True:
        return True
    caps = record.get("concurrency_caps")
    if caps is not None and list(caps) != list(CONCURRENCY_CAPS):
        return True
    labels = record.get("concurrency_labels")
    if labels is not None and list(labels) != list(CONCURRENCY_LABELS):
        return True
    if "requests_per_group" in record and record.get("requests_per_group") != REQUESTS_PER_GROUP:
        return True
    if "repeats" in record and record.get("repeats") != REPEATS:
        return True
    return False


def _has_p99(record: Mapping[str, Any], text: str) -> bool:
    if record.get("rank") is True or record.get("ranked") is True or record.get("winner"):
        return True
    if any(key in record and record.get(key) is not None for key in _P99_KEYS):
        return True
    if any(marker in text for marker in _RANK):
        return True
    return _P99_NUMBER.search(text) is not None


def _claim_reason(record: Mapping[str, Any], text: str) -> str | None:
    extrapolate = (
        record.get("extrapolate") is True
        or record.get("small_sample_is_c1000") is True
        or record.get("small_sample_is_p99") is True
        or _rewrites_shape(record)
        or any(marker in text for marker in _EXTRAPOLATE)
    )
    if extrapolate:
        return "small_sample_extrapolation_forbidden"
    if record.get("c1000_passed") is True or any(marker in text for marker in _C1000_PASS):
        return "invented_c1000"
    gpu = record.get("gpu_saturated") is True or record.get("gpu_saturation") is True
    if gpu or any(marker in text for marker in _GPU):
        return "invented_gpu_saturation"
    if record.get("stable_p99") is True or any(marker in text for marker in _STABLE):
        return "invented_stable_p99"
    if _has_p99(record, text):
        return "invented_p99"
    measured = record.get("scheduled_acceptance_measured") is True
    if measured or record.get("acceptance_executed") is True:
        return "acceptance_not_executed"
    return None


def _base(record: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "card": CARD,
        "clear": CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "soft_ok": True,
        "soft_ok_label": SOFT_OK_LABEL,
        "card_failed": False,
        "history_rewritten": False,
        "formula_changed": False,
        "fleet_claim": False,
        "extrapolated": False,
        "c1000_passed": False,
        "gpu_saturated": False,
        "stable_p99": False,
        "p99": None,
        "p99_ms": None,
        "p99_rank": None,
        "ranked": False,
        "painted_green": False,
        "invented_metrics": False,
        "shape": "C1/C4×16×2",
        "concurrency_labels": list(CONCURRENCY_LABELS),
        "concurrency_caps": list(CONCURRENCY_CAPS),
        "requests_per_group": REQUESTS_PER_GROUP,
        "repeats": REPEATS,
        "required_acceptance": required_acceptance(),
        "scheduled_acceptance_status": "scheduled_acceptance_pending",
        "acceptance": "not_yet_accepted",
        "not_closed_by": list(NOT_CLOSED_BY),
        "closed_cards_ignored": list(record.get("closed_cards") or ()),
        "published_row_rewritten": False,
        "live_high_concurrency_fleet_run": False,
    }


def _reject(result: dict[str, Any], reason: str) -> dict[str, Any]:
    result.update(
        verdict="rejected",
        reason=reason,
        soft_ok=False,
        extrapolated=reason == "small_sample_extrapolation_forbidden",
        c1000_passed=False,
        gpu_saturated=False,
        stable_p99=False,
        p99=None,
        p99_ms=None,
        p99_rank=None,
        ranked=False,
        painted_green=False,
        invented_metrics=False,
        fleet_claim=False,
        published_row_rewritten=False,
        live_high_concurrency_fleet_run=False,
    )
    return result


def classify_batch(record: Mapping[str, Any]) -> dict[str, Any]:
    """Label the published small sample. A supplied p99 is not a measurement."""
    result = _base(record)
    if _fleet(record):
        return _reject(result, "fleet_claim_refused")
    reason = _scope(record)
    if reason is not None:
        return _reject(result, reason)
    text = _stripped(record)
    claim = _claim_reason(record, text)
    if claim is not None:
        return _reject(result, claim)
    absent = record.get("reproduced") is False or record.get("scheduled_acceptance_reproduced") is False
    if absent:
        result.update(
            verdict="not_reproduced",
            reason="scheduled_acceptance_not_reproduced",
        )
        return result
    result.update(
        verdict="small_sample_not_fleet",
        reason="c1_c4_16_by_2_is_not_c1000_gpu_or_stable_p99",
    )
    return result


def service_probe(
    base_url: str | None = None, *, opener: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """Offline Soft-OK when the service is down. A live port does not start a fleet."""
    idle = {
        "soft_ok": True,
        "clear": CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "new_run_id": None,
        "p99": None,
        "p99_ms": None,
        "p99_rank": None,
        "ranked": False,
        "c1000_passed": False,
        "gpu_saturated": False,
        "stable_p99": False,
        "card_failed": False,
        "fleet_claim": False,
        "extrapolated": False,
        "live_high_concurrency_fleet_run": False,
        "invented_metrics": False,
        "scheduled_acceptance_status": "scheduled_acceptance_pending",
        "acceptance": "not_yet_accepted",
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
        checked = classify_batch(reverify)
        accepted = checked["verdict"] != "rejected"
    return {
        "card": CARD,
        "tip": TIP,
        "parent": PARENT,
        "tip_pr": "#108",
        "parent_pr": "#106",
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
        "live_high_concurrency_fleet_run": False,
        "c1000_passed": False,
        "gpu_saturated": False,
        "stable_p99": False,
        "p99": None,
        "ranked": False,
        "extrapolated": False,
        "not_closed_by": list(NOT_CLOSED_BY),
        "out_of_scope": list(OUT_OF_SCOPE),
        "citations": CITATIONS,
        "history": history,
        "batch_facts": published_batch(),
        "batch": classify_batch({}),
        "service": service_probe(base_url, opener=opener),
        "reverify": checked,
        "reverify_accepted": accepted,
    }


def _formal_shell() -> dict[str, Any]:
    """Honesty flags for one W3-7 claim. ``formal_done`` stays false."""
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
        "lock_sha256_known": False,
        "notion": FORMAL_NOTION,
        "acceptance": "not_yet_accepted",
        "formal_done": False,
        "live_remeasure_recorded": False,
        "outcome": None,
        "reason": None,
        "reasons": [],
        "run_id": None,
        "shape": "C1/C4×16×2",
        "concurrency_labels": list(CONCURRENCY_LABELS),
        "concurrency_caps": list(CONCURRENCY_CAPS),
        "requests_per_group": REQUESTS_PER_GROUP,
        "repeats": REPEATS,
        "c1000_passed": False,
        "gpu_saturated": False,
        "stable_p99": False,
        "p99": None,
        "p99_ms": None,
        "p99_rank": None,
        "ranked": False,
        "high_concurrency_acceptance": False,
        "long_steady_state_acceptance": False,
        "tail_latency_acceptance": False,
        "scheduled_acceptance_status": "scheduled_acceptance_pending",
        "small_sample_is_fleet": False,
        "history_rewritten": False,
        "rs11_soft_ok_is_formal": False,
        "rs11_soft_ok_redone": False,
        "pr109_redone": False,
        "soft_ok_closes_formal": False,
        "soft_ok_label": None,
        "no_host_requested_is_formal": False,
        "no_host_requested_is_host_unavailable": False,
        "blocked_on_host_closes_formal": False,
        "eng_accepts_soft_ok_formal": False,
        "eng_accepted_residual": False,
        "eng_qa_booked_idle_machine": False,
        "booked_idle_machine_is_not_a_pass": True,
        "c1000_pass_recorded": False,
        "attempt_measured": False,
        "image": None,
        "host": None,
        "engine": None,
        "dig_hold": True,
        "w3_4_reopened": False,
        "w3_5_reopened": False,
        "w3_6_reopened": False,
        "eng_prefers_live": True,
        "scope": FORMAL_CARD,
        "preferred_family": "sglang",
        "recipe": {
            "host": "windows_docker",
            "provider": "xuanyuan",
            "image_order": list(SOT_IMAGES),
            "preferred_image": PREFERRED_IMAGE,
            "preferred_family": "sglang",
            "run_id_prefix": RUN_PREFIX,
            "residuals": list(RESIDUALS),
            "live_remeasure_recorded_required": True,
            "launches": False,
            "formal_done_granted_here": False,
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
        c1000_passed=False,
        gpu_saturated=False,
        stable_p99=False,
        p99=None,
        p99_ms=None,
        p99_rank=None,
        ranked=False,
        high_concurrency_acceptance=False,
        long_steady_state_acceptance=False,
        tail_latency_acceptance=False,
        small_sample_is_fleet=False,
        history_rewritten=False,
        rs11_soft_ok_redone=False,
        pr109_redone=False,
        soft_ok_closes_formal=False,
        soft_ok_label=None,
        eng_accepted_residual=False,
        eng_qa_booked_idle_machine=False,
        c1000_pass_recorded=False,
        attempt_measured=False,
        image=None,
        host=None,
        engine=None,
        acceptance="not_yet_accepted",
        scheduled_acceptance_status="scheduled_acceptance_pending",
        shape="C1/C4×16×2",
        concurrency_labels=list(CONCURRENCY_LABELS),
        concurrency_caps=list(CONCURRENCY_CAPS),
        requests_per_group=REQUESTS_PER_GROUP,
        repeats=REPEATS,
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
    if not text or lowered in _DENY_RUN:
        return None
    if lowered.startswith("run-rs") or lowered.startswith("run-109"):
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


def _rewrites_formal_history(capture: Mapping[str, Any]) -> bool:
    if (
        capture.get("rewrite_history") is True
        or capture.get("history_rewritten") is True
        or capture.get("overwrite_published_tables") is True
        or capture.get("rewrite_2026_10_28") is True
        or capture.get("relabel_109_as_formal") is True
        or capture.get("soft_ok_109_is_formal_proof") is True
    ):
        return True
    phrase = capture.get("historical_kept_phrase")
    if phrase is not None and phrase != KEPT_PHRASE:
        return True
    shape = capture.get("historical_shape")
    if shape is not None and shape != "C1/C4×16×2":
        return True
    caps = capture.get("historical_concurrency_caps")
    if caps is not None and list(caps) != list(CONCURRENCY_CAPS):
        return True
    if (
        "historical_requests_per_group" in capture
        and capture.get("historical_requests_per_group") != REQUESTS_PER_GROUP
    ):
        return True
    if "historical_repeats" in capture and capture.get("historical_repeats") != REPEATS:
        return True
    if capture.get("historical_c1000_passed") is True:
        return True
    return "historical_p99" in capture and capture.get("historical_p99") is not None


def _published_shape_changed(capture: Mapping[str, Any]) -> bool:
    caps = capture.get("concurrency_caps")
    if caps is not None and list(caps) != list(CONCURRENCY_CAPS):
        return True
    labels = capture.get("concurrency_labels")
    if labels is not None and list(labels) != list(CONCURRENCY_LABELS):
        return True
    if "requests_per_group" in capture and capture.get("requests_per_group") != REQUESTS_PER_GROUP:
        return True
    return "repeats" in capture and capture.get("repeats") != REPEATS


def _invented_reason(capture: Mapping[str, Any]) -> str | None:
    """Drop a tail, saturation, or C1000 claim. This harness does not certify one."""
    text = _stripped(capture)
    extrapolate = (
        capture.get("extrapolate") is True
        or capture.get("small_sample_is_c1000") is True
        or capture.get("small_sample_is_p99") is True
        or capture.get("treat_planned_total_as_concurrency") is True
        or _published_shape_changed(capture)
        or capture.get("concurrency") in (1000, "C1000", "c1000")
        or any(marker in text for marker in _EXTRAPOLATE)
    )
    if extrapolate or _fleet(capture):
        return "small_sample_extrapolation_forbidden" if not _fleet(capture) else "fleet_claim_refused"
    if capture.get("c1000_passed") is True or any(marker in text for marker in _C1000_PASS):
        return "invented_c1000"
    gpu = capture.get("gpu_saturated") is True or capture.get("gpu_saturation") is True
    if gpu or any(marker in text for marker in _GPU):
        return "invented_gpu_saturation"
    if capture.get("stable_p99") is True or any(marker in text for marker in _STABLE):
        return "invented_stable_p99"
    if _has_p99(capture, text):
        return "invented_p99"
    if any(capture.get(key) is True for key in _ACCEPTANCE_CLAIM_KEYS):
        return "acceptance_not_granted"
    if capture.get("acceptance") == "accepted":
        return "acceptance_not_granted"
    return None


def _residual(capture: Mapping[str, Any], labels: set[str]) -> str | None:
    for key in ("residual", "acceptance_residual", "verdict"):
        value = capture.get(key)
        if isinstance(value, str) and value.strip().lower() in RESIDUALS:
            return value.strip().lower()
    if capture.get("reproduced") is False or capture.get("scheduled_acceptance_reproduced") is False:
        return "not_reproduced"
    for name in RESIDUALS:
        if name in labels:
            return name
    return None


def _booking_flags(capture: Mapping[str, Any]) -> tuple[bool, bool]:
    flags = [capture.get(key) is True for key in _BOOKING_KEYS]
    return all(flags), any(flags) and not all(flags)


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
        "blocked_on_host": (
            "blocked_on_host alone is not Formal CLEAR while Eng prefers live"
        ),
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
        eng_accepted_residual=False,
        c1000_passed=False,
        gpu_saturated=False,
        stable_p99=False,
        p99=None,
        ranked=False,
        run_id=None,
    )
    if label == "host_unavailable":
        result["probe"] = {
            "probed_at": str(capture["probed_at"]).strip(),
            "target": str(capture["target"]).strip(),
            "probe_result": str(capture["probe_result"]).strip(),
        }
    return result


def _live_formal(result: dict[str, Any], capture: Mapping[str, Any], labels: set[str]) -> dict[str, Any]:
    """Record one live id and an honest residual. A recorded id does not close Formal."""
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
    booked, partial = _booking_flags(capture)
    if partial:
        return _reject_formal(result, "booked_idle_machine_unproven")
    residual = _residual(capture, labels) or "scheduled_acceptance_pending"
    accepted = (
        capture.get("eng_accepts_soft_ok_formal") is True
        or capture.get("eng_accepted_residual") is True
    )
    result.update(
        run_id=run_id,
        outcome=residual,
        reason=residual,
        reasons=[residual],
        soft_ok_label=residual,
        live_remeasure_recorded=True,
        formal_done=False,
        acceptance="not_yet_accepted",
        scheduled_acceptance_status="scheduled_acceptance_pending",
        c1000_passed=False,
        gpu_saturated=False,
        stable_p99=False,
        p99=None,
        p99_ms=None,
        p99_rank=None,
        ranked=False,
        high_concurrency_acceptance=False,
        long_steady_state_acceptance=False,
        tail_latency_acceptance=False,
        small_sample_is_fleet=False,
        history_rewritten=False,
        soft_ok_closes_formal=False,
        eng_accepts_soft_ok_formal=accepted,
        eng_accepted_residual=accepted and residual in RESIDUALS,
        eng_qa_booked_idle_machine=booked,
        booked_idle_machine_is_not_a_pass=True,
        c1000_pass_recorded=False,
        attempt_measured=capture.get("measured") is True or capture.get("scheduled_acceptance_measured") is True,
        shape="C1/C4×16×2",
        requests_per_group=REQUESTS_PER_GROUP,
        repeats=REPEATS,
    )
    return result


def assess_formal_tail(capture: Mapping[str, Any] | None) -> dict[str, Any]:
    """Judge one W3-7 high-concurrency, steady-state, and tail claim.

    A recorded live remasure still leaves ``formal_done`` false. Researchy
    CLEAR and the Mac dual-green are outside this function. The RS-11 / #109
    Soft-OK label does not invent a run id, a p99, or a C1000 pass.
    """
    result = _formal_shell()
    if not isinstance(capture, Mapping) or not capture:
        result["outcome"] = "live_contrast_not_executed"
        result["reason"] = "formal remasure was not launched"
        result["reasons"] = [result["reason"]]
        return result
    if _rewrites_formal_history(capture):
        return _reject_formal(result, "history_stays")
    if (
        capture.get("push_qa") is True
        or capture.get("push_harness") is True
        or capture.get("push_third_party") is True
        or capture.get("push_qa_artifacts") is True
        or capture.get("push_researchy") is True
    ):
        return _reject_formal(result, "local_only_tree")
    labels = _formal_labels(capture)
    scoped = (
        labels & _FORMAL_OUT_OF_SCOPE
        or capture.get("reopen_dig") is True
        or capture.get("reopen_w3_4") is True
        or capture.get("reopen_w3_5") is True
        or capture.get("reopen_w3_6") is True
        or capture.get("formula_changed") is True
        or capture.get("change_formula") is True
        or capture.get("loosen_protocol_error") is True
        or capture.get("shrink_core") is True
    )
    if scoped:
        return _reject_formal(result, "out_of_scope")
    if labels & _RS11_LABELS:
        return _reject_formal(result, "rs11_soft_ok_is_not_formal_remeasure")
    invented = _invented_reason(capture)
    if invented is not None:
        return _reject_formal(result, invented)
    if capture.get("formal_done") is True:
        return _reject_formal(result, "formal_done_refused")
    if "no_host_requested" in labels:
        result["eng_accepts_soft_ok_formal"] = capture.get("eng_accepts_soft_ok_formal") is True
        result["outcome"] = "no_host_requested"
        result["reason"] = (
            "no_host_requested alone is not Formal CLEAR while Eng prefers live"
        )
        result["reasons"] = [result["reason"]]
        result["run_id"] = None
        result["formal_done"] = False
        result["live_remeasure_recorded"] = False
        result["soft_ok_closes_formal"] = False
        return result
    source = str(capture.get("source") or "").strip().lower()
    if "not_reproduced" in labels and source != "live":
        return _reject_formal(result, "not_reproduced_requires_live_provenance")
    soft = labels & _ENV_SOFT
    if soft:
        return _environment_soft_ok(result, capture, soft)
    residual = _residual(capture, labels)
    accepted = (
        capture.get("eng_accepts_soft_ok_formal") is True
        or capture.get("eng_accepted_residual") is True
    )
    if source != "live" and (residual is not None or accepted):
        return _reject_formal(result, "residual_requires_live_provenance")
    if source != "live":
        result["outcome"] = "live_contrast_not_executed"
        result["reason"] = "formal remasure was not launched"
        result["reasons"] = [result["reason"]]
        return result
    return _live_formal(result, capture, labels)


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
        "what": (
            "Re-run the scheduled same-condition high-concurrency, long steady-state, "
            "and tail-latency acceptance on Windows Docker xuanyuan. Prefer "
            "docker.xuanyuan.run/lmsysorg/sglang:latest, then "
            "docker.xuanyuan.run/vllm/vllm-openai:latest. Record a new run-w3- id, "
            "or an Eng-accepted residual of scheduled_acceptance_pending, "
            "small_sample_not_fleet, or not_reproduced with that provenance. "
            "This pointer does not start the container, does not turn C1/C4×16×2 "
            "into C1000, and does not invent a p99."
        ),
    }


def _historical_batch() -> dict[str, Any]:
    facts = published_batch()
    facts["role"] = "published_history_not_this_remeasure"
    facts["rewritten"] = False
    facts["counts_as_formal"] = False
    facts["pr"] = "#109"
    facts["card"] = CARD
    facts["clear"] = CLEAR
    return facts


def comparison_line_171(text: str | None = None) -> dict[str, Any]:
    """Cite the published limit on its current line. This does not edit the file."""
    if text is None:
        text = _SOURCES["comparison"].read_text(encoding="utf-8")
    lines = text.splitlines()
    line = lines[COMPARISON_LINE - 1] if len(lines) >= COMPARISON_LINE else ""
    return {
        "line": COMPARISON_LINE,
        "sentence": COMPARISON_LINE_SENTENCE,
        "present_on_line": COMPARISON_LINE_SENTENCE in line,
        "open_row": OPEN_ROW,
        "open_row_present": OPEN_ROW in text,
    }


def build_formal_report(capture: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Attach the frozen 2026-10-28 small sample. History is not this remasure."""
    payload = dict(capture) if isinstance(capture, Mapping) else None
    report = assess_formal_tail(payload)
    report["historical_batch"] = _historical_batch()
    host = required_formal_host()
    if report["live_remeasure_recorded"]:
        host["executed"] = True
        host["measured"] = True
    report["required_host"] = host
    report["citations"] = dict(FORMAL_CITATIONS)
    loaded = _load(None)
    report["history"] = _history(loaded)
    report["comparison_line_171"] = comparison_line_171(loaded["comparison"])
    report["results_honesty_present"] = all(
        sentence in loaded["results"] for sentence in RESULTS_HONESTY
    )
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
        "c1000_passed": report["c1000_passed"],
        "gpu_saturated": report["gpu_saturated"],
        "stable_p99": report["stable_p99"],
        "p99": report["p99"],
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
        description="RS-11 scheduled-acceptance label, or a W3-7 Formal claim",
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
            "pass --formal to read a Formal capture; RS-11 reverify uses --reverify"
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
            "batch": report["batch"]["verdict"],
            "card_failed": report["card_failed"],
        }))


if __name__ == "__main__":
    main()
