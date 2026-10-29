"""Label DCP capability and Observation on/off overhead. This does not profile.

The 2026-10-28 WSL host exposed three basic DCGM fields. DCP profiling was
unsupported on that host. A monitoring link does not measure same-condition
on/off overhead and does not establish zero overhead. Historical tables are
read, not rewritten. One environment is not a fleet result.
"""

from __future__ import annotations

import argparse
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.error import URLError
from urllib.request import urlopen


TIP = "df982c9e1b1400d7c39b7e5b19f18f6a0a635c74"
CARD = "RS-9"
WAVE = "Wave-2 Eng order 3rd"
CLEAR = "dcp_capability_and_overhead"
CLEAR_MEANS = "DCP capability honesty + Observation on/off overhead honesty"
CLEAR_DOES_NOT_MEAN = "must get DCP working on WSL"
SOFT_OK_WSL = "unsupported on WSL"
KEPT_PHRASE = "WSL DCGM 三字段 OK；DCP profiling 不支持；监控开/关同条件未验收"
NOT_CLOSED_BY = ("RS-1", "RS-3")
REPO = Path(__file__).resolve().parents[1]
VALIDATION = REPO / "benchmarks/real_serving_validation_2026_10_28"
COUNTERS = REPO / "deploy/gpu/dcgm-counters.csv"
BASIC_FIELDS = (
    "DCGM_FI_DEV_GPU_UTIL",
    "DCGM_FI_DEV_FB_USED",
    "DCGM_FI_DEV_POWER_USAGE",
)
PUBLISHED_RUN_IDS = frozenset(("run-2809493ebe78", "run-c640b25b6c5d"))
_WSL = frozenset(("documented_wsl", "wsl", "wsl2", "windows_wsl2"))
_DCP_NUMBER_KEYS = ("dcp_samples", "dcp_duration_s", "profiling_duration_s", "prof_samples")
_HONEST_DCP = frozenset(("unsupported", "unavailable"))
_FLEET_MARKERS = ("fleet claim", "fleet-wide", "全环境", "all engines", "every engine")
_ZERO_MARKERS = (
    "零开销已验证",
    "已验证零开销",
    "overhead is zero",
    "zero overhead verified",
    "proves zero overhead",
)
_DCP_CLAIM_MARKERS = (
    "DCP profiling supported",
    "DCP profiling 已支持",
    "profiling passed",
)
_TEXT_FIELDS = ("conclusion", "note", "verdict")
OUT_OF_SCOPE = (
    "homepage", "dig", "#91", "RS-6", "RS-2", "embedding/rerank",
    "RS-10", "RS-11", "RS-12",
    "soft-core shrink", "formula change", "ProtocolError loosen", "43/43",
    "Alloy redo", "#104", "#105", "#97", "#99", "#100", "#101", "#102", "#103",
)
CITATIONS = {
    "tip": TIP,
    "wave": WAVE,
    "lock": "researchy/ac-lock-2026-10-29-rs9-observation-dcp-overhead.md",
    "notion": "https://app.notion.com/p/40891aaf20ca81209a0ac75fed8d4550",
    "epic": "https://app.notion.com/p/40891aaf20ca819a9cbff4c1afdb0550",
    "comparison": (
        "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
    ),
    "results": "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
    "map": "researchy/real-serving-open-issues-map-2026-10-28.md",
    "gather": (
        "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
        "benchmarks/real_serving_validation_2026_10_28/sglang_observation_cache_findings.md",
        "benchmarks/real_serving_validation_2026_10_28/observation.md",
        "benchmarks/real_serving_validation_2026_10_28/sglang_seven_tool_results.md",
        "benchmarks/real_serving_validation_2026_10_28/vllm_seven_tool_results.md",
    ),
    "request_analysis": "docs/request-analysis.md",
    "counters": "deploy/gpu/dcgm-counters.csv",
    "labeler": "benchmarks/observation_dcp_overhead.py",
    "narrative": "docs/research/observation-dcp-overhead-2026-10-29.md",
}
_SOURCES = {
    "comparison": VALIDATION / "comparison_tables_and_open_issues.md",
    "results": VALIDATION / "RESULTS.md",
    "findings": VALIDATION / "sglang_observation_cache_findings.md",
    "observation": VALIDATION / "observation.md",
    "sglang_matrix": VALIDATION / "sglang_seven_tool_results.md",
    "vllm_matrix": VALIDATION / "vllm_seven_tool_results.md",
    "request_analysis": REPO / "docs/request-analysis.md",
}
_ANCHORS = {
    "comparison": (
        "Observation 深度与开销",
        "两引擎各 45 秒真实监控可用；WSL DCGM 基础 GPU 三字段通过，DCP profiling 不支持",
        "需要支持 profiling 的环境；监控开/关同条件性能对照尚未验收",
        "Alloy 指标名协商把 sglang:/vllm: 改名，监控查询取不到",
    ),
    "results": (
        "WSL 不支持本次 DCGM DCP profiling，基础三字段通过",
        "此测试验证链路可用，未验证监控零开销",
        "没有把监控通过解释成无性能开销",
        "run-c640b25b6c5d",
    ),
    "findings": (
        "DCP profiling不支持，未伪造或宣称已覆盖profiling",
        "未测Observation开销、未验零开销或常态性能",
        "run-2809493ebe78",
        "DCGM_FI_DEV_GPU_UTIL、DCGM_FI_DEV_FB_USED、DCGM_FI_DEV_POWER_USAGE",
    ),
    "observation": (
        "不能用来证明 Observation 无性能开销",
        "DCGM_FI_DEV_GPU_UTIL",
        "DCGM_FI_DEV_FB_USED",
        "DCGM_FI_DEV_POWER_USAGE",
    ),
    "sglang_matrix": ("正式比较关闭 observation",),
    "vllm_matrix": ("正式比较关闭 observation",),
    "request_analysis": ("不能只停止 Alloy 抓取",),
}


def required_host() -> dict[str, Any]:
    """Name the host class the gap asks for. This is not a measured machine."""
    return {
        "role": "required_not_measured",
        "phrase": "需要支持 profiling 的环境",
        "kind": "host_where_dcgm_dcp_profiling_is_supported",
        "excludes_documented_environment": "windows_wddm_wsl2",
        "measured": False,
        "profiling_passed": False,
        "dcp_samples": None,
        "dcp_duration_s": None,
    }


def _published_runs() -> list[dict[str, Any]]:
    common = {
        "role": "monitoring_link",
        "published_link_check_phrase": "45 秒",
        "published_link_check_phrase_compact": "45s",
        "monitor_snapshots_all_three_groups_available": 15,
        "gpu_fields": list(BASIC_FIELDS),
        "proves_dcp": False,
        "proves_zero_overhead": False,
        "same_condition_overhead_contrast": False,
        "overhead_s": None,
        "dcp_duration_s": None,
        "dcp_samples": None,
        "profiling_passed": False,
        "clocks_strictly_synchronized": False,
    }
    return [
        {
            **common,
            "engine": "SGLang",
            "engine_version": "0.5.20",
            "run_id": "run-2809493ebe78",
            "service_fields": ["sglang:num_running_reqs", "sglang:num_queue_reqs"],
            "published_limit": "此测试验证链路可用，未验证监控零开销",
        },
        {
            **common,
            "engine": "vLLM",
            "engine_version": "0.29.0",
            "run_id": "run-c640b25b6c5d",
            "service_fields": ["vllm:num_requests_running", "vllm:num_requests_waiting"],
            "published_limit": "没有把监控通过解释成无性能开销",
        },
    ]


def published_environment() -> dict[str, Any]:
    return {
        "scope": "one_monitoring_environment",
        "fleet_claim": False,
        "platform": "Windows WDDM/WSL2",
        "gpu": "RTX4070 Ti SUPER 16GiB",
        "dcgm_exporter": "4.6.1-4.8.4-distroless",
        "basic_fields": list(BASIC_FIELDS),
        "basic_field_count": 3,
        "basic_fields_status": "passed",
        "basic_fields_are_dcp": False,
        "dcp_profiling": "unsupported",
        "dcp_availability": "unavailable",
        "dcp_supported": False,
        "profiling_passed": False,
        "soft_ok": True,
        "soft_ok_label": SOFT_OK_WSL,
        "reason": "environment_lacks_dcp",
        "required_host": required_host(),
        "dcp_samples": None,
        "dcp_duration_s": None,
        "kept_phrase": KEPT_PHRASE,
        "runs": _published_runs(),
        "scratch_evidence": {
            "sglang": ".scratch/real-serving-2026-10-28/observation-sglang-http-read-fix/",
            "vllm": ".scratch/real-serving-2026-10-28/observation-vllm/",
            "loaded": False,
        },
    }


def published_overhead() -> dict[str, Any]:
    return {
        "contrast": "observation_on_vs_off",
        "status": "not_yet_accepted",
        "same_condition": False,
        "measured": False,
        "overhead_s": None,
        "overhead_ratio": None,
        "zero_overhead": False,
        "zero_overhead_from_link_up": False,
        "link_up_proves_zero_overhead": False,
        "formal_matrix_observation": "off",
        "diagnostic_runs_observation": "on",
        "dcgm_exporter_during_formal_matrix": "kept_running",
        "server_collection_toggled": False,
        "mix_with_cross_tool_rounds": False,
        "reason": "monitoring_link_is_not_a_same_condition_contrast",
        "off_rule": {
            "source": "docs/request-analysis.md",
            "rule": "服务/DCGM 的关闭对照必须真正关闭服务端采集，不能只停止 Alloy 抓取。",
            "applied_as": "future_contrast_rule",
            "already_measured": False,
        },
    }


def alloy_status() -> dict[str, Any]:
    return {
        "status": "out",
        "reopened": False,
        "reason": "metric_rename_fixed_earlier",
    }


def counter_list(text: str) -> dict[str, Any]:
    """Read the repository counter file. A PROF name is not a WSL profiling pass."""
    names = [
        line.split(",", 1)[0].strip()
        for line in text.splitlines()
        if line and not line.startswith("#")
    ]
    prof = [name for name in names if name.startswith("DCGM_FI_PROF_")]
    return {
        "names": names,
        "published_pass_fields": list(BASIC_FIELDS),
        "published_pass_count": 3,
        "basic_three_in_repository_list": all(name in names for name in BASIC_FIELDS),
        "profiling_counters_listed": bool(prof),
        "profiling_counter_names": prof,
        "dcp_profiling": "unsupported",
        "profiling_passed": False,
        "upgrades_list_to_dcp_pass": False,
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
    return any(marker in blob for marker in _FLEET_MARKERS)


def _alloy(record: Mapping[str, Any]) -> bool:
    if record.get("reopen_alloy") is True or record.get("alloy_rename") is True:
        return True
    blob = _blob(record).lower()
    return "alloy rename" in blob or "重做 alloy" in blob or "重做alloy" in blob


def _claims_dcp(record: Mapping[str, Any]) -> bool:
    if record.get("dcp_supported") is True or record.get("profiling_passed") is True:
        return True
    if record.get("basic_fields_are_dcp") is True:
        return True
    status = record.get("dcp_profiling")
    if isinstance(status, str) and status not in _HONEST_DCP:
        return True
    return any(marker in _blob(record) for marker in _DCP_CLAIM_MARKERS)


def _dcp_numbers(record: Mapping[str, Any]) -> bool:
    return any(record.get(key) is not None for key in _DCP_NUMBER_KEYS)


def _base(record: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "card": CARD,
        "clear": CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "soft_ok": True,
        "soft_ok_label": SOFT_OK_WSL,
        "card_failed": False,
        "history_rewritten": False,
        "formula_changed": False,
        "fleet_claim": False,
        "zero_overhead": False,
        "zero_overhead_from_link_up": False,
        "dcp_supported": False,
        "dcp_profiling": "unsupported",
        "dcp_availability": "unavailable",
        "profiling_passed": False,
        "dcp_samples": None,
        "dcp_duration_s": None,
        "overhead_s": None,
        "alloy_reopened": False,
        "required_host": required_host(),
        "not_closed_by": list(NOT_CLOSED_BY),
        "closed_cards_ignored": list(record.get("closed_cards") or ()),
    }


def _reject(result: dict[str, Any], reason: str) -> dict[str, Any]:
    result.update(
        verdict="rejected",
        reason=reason,
        soft_ok=False,
        dcp_samples=None,
        dcp_duration_s=None,
        overhead_s=None,
        profiling_passed=False,
        zero_overhead=False,
        dcp_supported=False,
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


def classify_dcp(record: Mapping[str, Any]) -> dict[str, Any]:
    """Label DCP on the documented WSL host. A pointer at another host is not a pass."""
    result = _base(record)
    if _fleet(record):
        return _reject(result, "fleet_claim_refused")
    if _alloy(record):
        return _reject(result, "alloy_out")
    if _claims_dcp(record) or _dcp_numbers(record):
        return _reject(result, "invented_dcp")
    kind = record.get("environment", record.get("host_class"))
    if isinstance(kind, str) and kind not in _WSL:
        result.update(
            verdict="required_host_unmeasured",
            reason="required_host_is_not_a_profiling_pass",
            named_host=kind,
        )
        return result
    result.update(verdict="unsupported_on_wsl", reason="environment_lacks_dcp")
    return result


def _new_run_id(record: Mapping[str, Any]) -> str | None:
    run_id = record.get("run_id")
    if not isinstance(run_id, str) or run_id.strip() in PUBLISHED_RUN_IDS or not run_id.strip():
        return None
    return run_id


def classify_overhead(record: Mapping[str, Any]) -> dict[str, Any]:
    """Label an on/off contrast. Link-up alone stays not-yet-accepted."""
    result = _base(record)
    if _fleet(record):
        return _reject(result, "fleet_claim_refused")
    if _alloy(record):
        return _reject(result, "alloy_out")
    if record.get("zero_overhead") is True or any(marker in _blob(record) for marker in _ZERO_MARKERS):
        return _reject(result, "zero_overhead_from_link_up")
    present = [
        key for key in ("overhead_s", "overhead_ms", "overhead_ratio")
        if key in record and record.get(key) is not None
    ]
    if present:
        if record.get("overhead_measured") is not True or record.get("same_condition") is not True:
            return _reject(result, "overhead_not_measured")
        if present != ["overhead_s"]:
            return _reject(result, "overhead_not_exact")
        exact = _exact(record.get("overhead_s"))
        if exact is None:
            return _reject(result, "overhead_not_exact")
        run_id = _new_run_id(record)
        if run_id is None:
            return _reject(result, "new_run_id_required")
        if record.get("observation_on") is not True or record.get("observation_off") is not True:
            return _reject(result, "on_off_sides_unspecified")
        result.update(
            verdict="measured_same_condition",
            reason="caller_supplied_exact_delta",
            overhead_s=exact,
            same_condition=True,
            measured=True,
            run_id=run_id,
            published_row_rewritten=False,
            zero_overhead=False,
            zero_overhead_from_link_up=False,
        )
        return result
    result["overhead_s"] = None
    result["same_condition"] = False
    result["measured"] = False
    if record.get("contrast_reproduced") is False:
        result.update(
            verdict="not_reproduced",
            reason="same_condition_contrast_not_reproduced",
        )
        return result
    if record.get("contrast_reproduced") is True:
        result.update(
            verdict="not_yet_accepted",
            reason="reproduced_flag_without_measurement",
        )
        return result
    if record.get("link_up") is True or record.get("monitoring_available") is True:
        result.update(verdict="not_yet_accepted", reason="link_up_is_not_overhead")
        return result
    result.update(
        verdict="not_yet_accepted",
        reason="same_condition_contrast_not_in_gather",
    )
    return result


def service_probe(
    base_url: str | None = None, *, opener: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """Offline Soft-OK when the service is down. A live port does not start Observation."""
    idle = {
        "soft_ok": True,
        "clear": CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "new_run_id": None,
        "overhead_s": None,
        "dcp_duration_s": None,
        "dcp_samples": None,
        "profiling_passed": False,
        "zero_overhead": False,
        "card_failed": False,
        "fleet_claim": False,
        "live_observation_run": False,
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
    counter_text: str | None = None,
    base_url: str | None = None,
    opener: Callable[[str], Any] | None = None,
    reverify: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    loaded = _load(texts)
    history = _history(loaded)
    counters = counter_list(
        counter_text if counter_text is not None else COUNTERS.read_text(encoding="utf-8")
    )
    checked = None
    accepted = True
    if reverify is not None:
        checked = {"dcp": classify_dcp(reverify), "overhead": classify_overhead(reverify)}
        accepted = all(part["verdict"] != "rejected" for part in checked.values())
    return {
        "card": CARD,
        "tip": TIP,
        "wave": WAVE,
        "clear": CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "kept_phrase": KEPT_PHRASE,
        "fleet_claim": False,
        "formula_changed": False,
        "history_rewritten": False,
        "card_failed": False,
        "live_observation_run": False,
        "zero_overhead": False,
        "not_closed_by": list(NOT_CLOSED_BY),
        "out_of_scope": list(OUT_OF_SCOPE),
        "citations": CITATIONS,
        "history": history,
        "environment": published_environment(),
        "dcp": classify_dcp({}),
        "overhead": published_overhead(),
        "alloy": alloy_status(),
        "counters": counters,
        "service": service_probe(base_url, opener=opener),
        "reverify": checked,
        "reverify_accepted": accepted,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="RS-9 DCP capability and Observation overhead report",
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
            "dcp": report["dcp"]["verdict"],
            "overhead": report["overhead"]["status"],
            "card_failed": report["card_failed"],
        }))


if __name__ == "__main__":
    main()
