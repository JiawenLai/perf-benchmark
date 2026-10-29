"""Label the published C1/C4 batch. This does not run a load and does not invent p99.

The 2026-10-28 matrix is C1/C4, 16 requests per group, and two repeats. That
sample is not a C1000 run, not GPU saturation, and not a stable p99. A
scheduled same-condition acceptance on a fixed idle load machine is still
required. Historical tables are read, not rewritten. One small batch is not
a fleet high-concurrency result. Closed cards do not close this one.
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


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="RS-11 scheduled same-condition acceptance honesty report",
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
            "clear_does_not_mean": report["clear_does_not_mean"],
            "batch": report["batch"]["verdict"],
            "card_failed": report["card_failed"],
        }))


if __name__ == "__main__":
    main()
