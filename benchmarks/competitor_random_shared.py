"""Record a Wave-4 competitor compare on random and shared datasets. Probe only.

The default path calls ``GET /v1/models`` and ``GET /metrics``. It does not
start competitor tools, does not switch the host from SGLang to vLLM, and
does not invent pass rates or matrix numbers. A reviewer capture can record
new ``run-w4-`` + 12 hex run ids for perf-benchmark and at least one
competitor, on random generation and one shared-supported dataset, SGLang
then vLLM. ``formal_done`` stays false: Soft-OK does not close Formal W4-1,
and dual-green is outside this repository.

The 2026-10-28 seven-tool MATRIX stays history. Reusing it as this card's
proof is refused. Missing fields stay missing. Null is not zero and not a pass.
"""

from __future__ import annotations

import argparse
import json
import re
import secrets
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


TIP = "cf546068dbeaa6587674fd0472e17a6f8b5c81d2"
PARENT_TIP = "3912814131a924c42dda7c6b31564db170ee9b02"
FORMAL_STAMP_TIP = "0f3df1030814ebb73d1fb91023fa666712b03531"
TIP_MOVE = "after #119"
CARD = "W4-1"
WAVE = "W4-1"
CLEAR = "competitor_random_shared"
CLEAR_MEANS = (
    "measured competitor compare remasure (random + shared datasets) with new run ids "
    "(host UP preferred); Soft-OK blocked_on_host is honesty only unless Eng accepts Formal Soft-OK"
)
CLEAR_DOES_NOT_MEAN = (
    "Soft-OK MATRIX alone; invent pass rates; rewrite 2026-10-28 tables; "
    "Soft-OK blocked_on_host / no_host_requested alone while Eng prefers live; "
    "W4-2/W4-3/W4-4 redo"
)
ACCEPTANCE = "not_yet_accepted"
BLOCKED = "blocked_on_host"
LIVE_BASE_URL = "http://100.113.93.11:30000"
IMAGE_PREFIX = "f832b5c39559"
PRIOR_IMAGE_PREFIX = "06e4f2ed21af"
SGLANG_IMAGE_REPO = "docker.xuanyuan.run/lmsysorg/sglang:latest"
VLLM_IMAGE_REPO = "docker.xuanyuan.run/vllm/vllm-openai:latest"
VLLM_IMAGE_PREFIX = None
SGLANG_CONTAINER = "perf-validation-sglang"
EXPECTED_MODEL = "Qwen3.5-4B"
EXPECTED_OWNED_BY = "sglang"
PROBE_TIMEOUT_S = 5
RUN_PREFIX = "run-w4-"
RUN_HEX_LENGTH = 12
RUN_ID_RE = re.compile(rf"^{RUN_PREFIX}[0-9a-f]{{{RUN_HEX_LENGTH}}}$")
ENGINE_ORDER = ("sglang", "vllm")
OURS = "perf-benchmark"
SHARED_DATASET = "gsm8k"
DATASETS = ("random", SHARED_DATASET)
COMPETITOR_CATALOG = (
    OURS,
    "vllm-bench",
    "sglang-bench",
    "evalscope",
    "aisbench",
    "guidellm",
    "aiperf",
)
COMPETITORS = tuple(name for name in COMPETITOR_CATALOG if name != OURS)
INTEGRITY = frozenset(
    ("passed", "failed", "indeterminate", "tool_limit", "missing", "not_in_scope")
)
METRIC_KEYS = frozenset(("ttft_ms", "e2e_s", "tpot_ms", "request_rate", "output_rate"))
NOT_CLOSED_BY = ("W4-2", "W4-3", "W4-4", "Soft-OK MATRIX")
GAP = (
    "Wave-4 Formal remasure of competitor tools versus perf-benchmark on random "
    "generation and a shared-supported dataset, SGLang then vLLM. The 2026-10-28 "
    "seven-tool MATRIX is history."
)
EVIDENCE_DIR = "qa/w4-1-competitor-random-shared"
REPO = Path(__file__).resolve().parents[1]
DEFAULT_COMPARISON = (
    REPO / "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
)
DEFAULT_RESULTS = REPO / "benchmarks/real_serving_validation_2026_10_28/RESULTS.md"
PUBLISHED_RUN_IDS = frozenset(
    (
        "run-1228f4c07993",
        "run-1a96c3ac4dff",
        "run-e81c8ee56e82",
        "run-cbcfa2966e69",
        "run-2e1996874d04",
        "run-b1700d659e16",
        "run-e7d932462174",
        "run-cc979c52e069",
        "run-3203e2abd442",
        "run-6dc31ad6a23e",
        "run-4a012084018e",
        "run-f5b833ec0074",
        "run-2809493ebe78",
        "run-c640b25b6c5d",
    )
)
PUBLISHED_IMAGE_MARKERS = ("9c0bebd40abe", "b5416a515191", PRIOR_IMAGE_PREFIX)
CITATIONS = {
    "tip": TIP,
    "parent_tip": PARENT_TIP,
    "formal_stamp_tip": FORMAL_STAMP_TIP,
    "tip_move": TIP_MOVE,
    "formal_stamp": "Wave-4 OPEN",
    "lock": "researchy/ac-lock-2026-11-01-w4-1-competitor-random-shared.md",
    "notion": "https://app.notion.com/p/40a91aaf20ca81aebeb0de5f06d46a59",
    "epic": "https://app.notion.com/p/40a91aaf20ca817ba41ce41ba6e5d6db",
    "map": "researchy/real-serving-open-issues-map-2026-10-28.md",
    "narrative": "docs/research/competitor-random-shared-2026-11-01.md",
    "evidence": EVIDENCE_DIR,
    "run_id_minting": EVIDENCE_DIR + "/run-id-minting.md",
    "comparison": (
        "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
    ),
    "results": "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
    "sglang_matrix": "benchmarks/real_serving_validation_2026_10_28/sglang_seven_tool_results.md",
    "vllm_matrix": "benchmarks/real_serving_validation_2026_10_28/vllm_seven_tool_results.md",
    "w4_3_lock": "researchy/ac-lock-2026-11-01-w4-3-obs-on-off-remeasure.md",
    "w4_4_lock": "researchy/ac-lock-2026-11-01-w4-4-cache-salt-prefix.md",
    "live_host": LIVE_BASE_URL,
    "models_path": "/v1/models",
    "metrics_path": "/metrics",
    "sglang_image_repo": SGLANG_IMAGE_REPO,
    "sglang_image_prefix": IMAGE_PREFIX,
    "vllm_image_repo": VLLM_IMAGE_REPO,
    "vllm_image_prefix": VLLM_IMAGE_PREFIX,
    "prior_image_prefix": PRIOR_IMAGE_PREFIX,
    "sglang_container": SGLANG_CONTAINER,
    "configured_model": EXPECTED_MODEL,
    "probe_owned_by": EXPECTED_OWNED_BY,
    "shared_dataset": SHARED_DATASET,
    "competitor_catalog": list(COMPETITOR_CATALOG),
}
_REDO = {
    "matrix": "soft_ok_matrix_is_not_wave4",
    "soft_ok_matrix": "soft_ok_matrix_is_not_wave4",
    "seven_tool": "soft_ok_matrix_is_not_wave4",
    "comparison_tables": "soft_ok_matrix_is_not_wave4",
    "2026-10-28": "soft_ok_matrix_is_not_wave4",
    "w4-3": "w4_3_is_not_competitor_compare",
    "w4_3": "w4_3_is_not_competitor_compare",
    "obs_on_off_remeasure": "w4_3_is_not_competitor_compare",
    "observation": "w4_3_is_not_competitor_compare",
    "w4-4": "w4_4_is_not_competitor_compare",
    "w4_4": "w4_4_is_not_competitor_compare",
    "cache_salt": "w4_4_is_not_competitor_compare",
    "cache_salt_prefix_dual_run": "w4_4_is_not_competitor_compare",
    "w4-2": "w4_2_is_not_this_card",
    "w4_2": "w4_2_is_not_this_card",
    "normalization": "w4_2_is_not_this_card",
    "estimate": "estimate_is_not_measured",
    "dig": "out_of_scope",
}
_HOST_BLOCK = frozenset(
    (
        "no_host_requested",
        "host_unavailable",
        "service_down",
        "metrics_off",
        "metrics_unreachable",
        "model_mismatch",
        "owned_by_mismatch",
    )
)
_PASS_RATE_KEYS = frozenset(("pass_rate", "success_rate", "canonical_rate"))
_ZERO_FLAGS = ("zero_claim", "zero_pass", "null_as_zero", "matrix_closes_formal")
_ZERO_MARKERS = (
    "pass rate is zero",
    "success rate is zero",
    "null is zero",
    "missing is pass",
    "soft-ok matrix closes",
)
_TOOL_ALIASES = {
    "perf-benchmark": OURS,
    "ours": OURS,
    "perf_benchmark": OURS,
    "vllm-bench": "vllm-bench",
    "vllm bench": "vllm-bench",
    "vllm_bench": "vllm-bench",
    "sglang-bench": "sglang-bench",
    "sglang bench": "sglang-bench",
    "sglang_bench": "sglang-bench",
    "evalscope": "evalscope",
    "aisbench": "aisbench",
    "guidellm": "guidellm",
    "aiperf": "aiperf",
}
_IMAGE_REPOS = {"sglang": SGLANG_IMAGE_REPO, "vllm": VLLM_IMAGE_REPO}
_MEASURED = INTEGRITY - {"not_in_scope"}


def mint_run_id() -> str:
    """Mint one Wave-4 run id: ``run-w4-`` plus 12 lowercase hex digits.

    ``secrets.token_hex(6)`` is 12 hex characters. This does not contact the
    host and does not allocate a run in SQLite.
    """
    return RUN_PREFIX + secrets.token_hex(RUN_HEX_LENGTH // 2)


def _shell() -> dict[str, Any]:
    return {
        "card": CARD,
        "clear": CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "acceptance": ACCEPTANCE,
        "formal_done": False,
        "formal_soft_ok": False,
        "pass_rate": None,
        "zero_claim": False,
        "null_metrics_as_zero": False,
        "matrix_reused_as_formal": False,
        "matrix_numbers_invented": False,
        "w4_2_redone": False,
        "w4_3_redone": False,
        "w4_4_redone": False,
        "formula_changed": False,
        "history_rewritten": False,
        "capture_recorded": False,
        "comparison_executed": False,
        "observation_started": False,
        "competitors_started": False,
        "image_verified": False,
        "soft_ok_closes_formal": False,
        "blocked_on_host_closes_formal": False,
        "no_host_requested_closes_formal": False,
        "no_host_requested_is_formal_soft_ok": False,
        "no_host_requested_is_host_unavailable": False,
        "not_closed_by": list(NOT_CLOSED_BY),
    }


def _reject(result: dict[str, Any], reason: str) -> dict[str, Any]:
    result.update(
        verdict="rejected",
        reason=reason,
        formal_done=False,
        formal_soft_ok=False,
        pass_rate=None,
        zero_claim=False,
        null_metrics_as_zero=False,
        matrix_reused_as_formal=False,
        matrix_numbers_invented=False,
        capture_recorded=False,
        comparison_executed=False,
        run_ids=None,
    )
    return result


def required_host() -> dict[str, Any]:
    """Pointer at the Formal host. Recording it does not run the compare."""
    return {
        "role": "required_not_measured",
        "kind": "windows_docker_formal_sglang_then_vllm",
        "executed": False,
        "measured": False,
        "formal_done": False,
        "pass_rate": None,
        "base_url": LIVE_BASE_URL,
        "order": list(ENGINE_ORDER),
        "model": EXPECTED_MODEL,
        "datasets": list(DATASETS),
        "shared_dataset": SHARED_DATASET,
        "competitor_catalog": list(COMPETITOR_CATALOG),
        "sglang": {
            "image_repo": SGLANG_IMAGE_REPO,
            "image_prefix": IMAGE_PREFIX,
            "container": SGLANG_CONTAINER,
            "owned_by": "sglang",
        },
        "vllm": {
            "image_repo": VLLM_IMAGE_REPO,
            "image_prefix": VLLM_IMAGE_PREFIX,
            "owned_by": "vllm",
        },
        "what": (
            "SGLang first, then vLLM, on this Windows Docker host. Compare "
            "perf-benchmark with the competitor set on random generation and "
            "the shared-supported dataset, with new run-w4- hex run ids. A "
            "models/metrics probe does not start that compare and does not "
            "invent a pass rate. The 2026-10-28 MATRIX is not this remasure."
        ),
    }


def _host(url: str) -> str:
    return url.strip().rstrip("/")


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _zero_text(value: object) -> bool:
    if not isinstance(value, str):
        return False
    lowered = value.lower()
    return any(marker in lowered for marker in _ZERO_MARKERS)


def _tool_name(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    return _TOOL_ALIASES.get(value.strip().casefold())


def _wave4_run_id(side: Mapping[str, Any]) -> tuple[str | None, str | None]:
    run_id = side.get("run_id")
    if not isinstance(run_id, str):
        return None, "wave4_run_id_required"
    text = run_id.strip()
    if text in PUBLISHED_RUN_IDS:
        return None, "published_run_is_not_live"
    if RUN_ID_RE.fullmatch(text) is None:
        return None, "wave4_run_id_required"
    return text, None


def _count(cell: Mapping[str, Any], name: str) -> tuple[int | None, str | None]:
    if name not in cell or cell.get(name) is None:
        return None, None
    value = cell.get(name)
    if type(value) is int and value >= 0:
        return value, None
    return None, "count_not_integer"


def _metrics(cell: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    missing = cell.get("missing")
    if missing is None:
        missing_names: list[str] = []
    elif not isinstance(missing, list):
        return None, "missing_not_a_list"
    else:
        missing_names = []
        for item in missing:
            if not isinstance(item, str) or not item.strip():
                return None, "missing_field_blank"
            missing_names.append(item.strip())
    raw = cell.get("metrics")
    if raw is None:
        return {"missing": missing_names, "values": {}}, None
    if not isinstance(raw, Mapping):
        return None, "metrics_not_an_object"
    values: dict[str, int | float | None] = {}
    missing_set = set(missing_names)
    for key, value in raw.items():
        if key in _PASS_RATE_KEYS:
            if value is not None:
                return None, "invented_pass_rate"
            continue
        if key not in METRIC_KEYS:
            return None, "metric_not_in_contract"
        if value is None or value == "?":
            if key in missing_set:
                values[key] = None
                continue
            return None, "missing_is_not_pass" if cell.get("integrity") == "passed" else "metric_unlabeled_null"
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None, "metric_not_number"
        if key in missing_set:
            if value == 0:
                return None, "null_metric_is_not_zero"
            return None, "missing_field_has_value"
        values[key] = value
    if cell.get("integrity") == "passed" and any(item is None for item in values.values()):
        return None, "missing_is_not_pass"
    return {"missing": missing_names, "values": values}, None


def _parse_cell(cell: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    tool = _tool_name(cell.get("tool"))
    if tool is None:
        return None, "tool_not_in_contract"
    integrity = cell.get("integrity")
    if integrity not in INTEGRITY:
        return None, "integrity_not_in_contract"
    for key in _PASS_RATE_KEYS:
        if key in cell and cell.get(key) is not None:
            return None, "invented_pass_rate"
    if cell.get("formal_done") is True:
        return None, "formal_done_refused"
    parsed_metrics, metric_reason = _metrics(cell)
    if metric_reason or parsed_metrics is None:
        return None, metric_reason or "metrics_not_an_object"
    succeeded, succeeded_reason = _count(cell, "succeeded")
    if succeeded_reason:
        return None, succeeded_reason
    failed, failed_reason = _count(cell, "failed")
    if failed_reason:
        return None, failed_reason
    if integrity == "not_in_scope":
        if cell.get("run_id") not in (None, ""):
            return None, "not_in_scope_is_not_measured"
        if succeeded is not None or failed is not None or parsed_metrics["values"]:
            return None, "not_in_scope_is_not_measured"
        return {
            "tool": tool,
            "integrity": integrity,
            "run_id": None,
            "succeeded": None,
            "failed": None,
            "missing": parsed_metrics["missing"],
            "metrics": {},
        }, None
    if integrity == "passed":
        if succeeded is None or failed is None:
            return None, "passed_requires_counts"
        if parsed_metrics["missing"]:
            return None, "missing_is_not_pass"
    run_id, run_reason = _wave4_run_id(cell)
    if run_reason or run_id is None:
        return None, run_reason or "wave4_run_id_required"
    return {
        "tool": tool,
        "integrity": integrity,
        "run_id": run_id,
        "succeeded": succeeded,
        "failed": failed,
        "missing": parsed_metrics["missing"],
        "metrics": parsed_metrics["values"],
    }, None


def _dataset_identity(row: Mapping[str, Any]) -> tuple[tuple[str, str | None] | None, str | None]:
    name = row.get("dataset")
    if name == "random":
        return ("random", None), None
    if name == SHARED_DATASET:
        return (SHARED_DATASET, None), None
    if name != "shared":
        return None, "dataset_not_in_contract"
    dataset_id = row.get("dataset_id")
    if dataset_id == SHARED_DATASET:
        return (SHARED_DATASET, None), None
    if dataset_id != "other":
        return None, "shared_dataset_required"
    documented = row.get("documented_as")
    if not isinstance(documented, str) or not documented.strip():
        return None, "shared_dataset_not_documented"
    if _zero_text(documented) or documented.strip().casefold() == "random":
        return None, "random_is_not_shared"
    return ("other", documented.strip()), None


def _parse_dataset(row: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    identity, reason = _dataset_identity(row)
    if reason or identity is None:
        return None, reason or "dataset_not_in_contract"
    cells = row.get("cells")
    if not isinstance(cells, list) or not cells:
        return None, "cells_required"
    parsed: list[dict[str, Any]] = []
    seen: set[str] = set()
    for cell in cells:
        if not isinstance(cell, Mapping):
            return None, "cells_required"
        item, cell_reason = _parse_cell(cell)
        if cell_reason or item is None:
            return None, cell_reason or "cells_required"
        if item["tool"] in seen:
            return None, "duplicate_tool"
        seen.add(item["tool"])
        parsed.append(item)
    measured = {item["tool"] for item in parsed if item["integrity"] in _MEASURED}
    if OURS not in measured:
        return None, "ours_required"
    if not any(tool in COMPETITORS for tool in measured):
        return None, "competitor_required"
    return {
        "dataset": identity[0],
        "documented_as": identity[1],
        "cells": parsed,
        "measured_tools": tuple(tool for tool in COMPETITOR_CATALOG if tool in measured),
    }, None


def _check_image(engine: str, image_id: str) -> str | None:
    if PRIOR_IMAGE_PREFIX in image_id:
        return "prior_image_is_not_wave4"
    if any(marker in image_id for marker in PUBLISHED_IMAGE_MARKERS):
        return "published_image_is_not_wave4"
    if engine == "sglang":
        if IMAGE_PREFIX not in image_id:
            return "image_prefix_mismatch"
        return None
    if IMAGE_PREFIX in image_id:
        return "image_engine_mismatch"
    return None


def _parse_engine(engine: str, row: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    image_id = row.get("image_id")
    if not isinstance(image_id, str) or not image_id.strip():
        return None, "image_id_required"
    image_id = image_id.strip()
    image_reason = _check_image(engine, image_id)
    if image_reason:
        return None, image_reason
    repo = row.get("image_repo")
    if repo != _IMAGE_REPOS[engine]:
        return None, "image_repo_mismatch"
    if engine == "sglang":
        if row.get("container") != SGLANG_CONTAINER:
            if row.get("container") in (None, ""):
                return None, "container_required"
            return None, "container_mismatch"
    elif row.get("container") == SGLANG_CONTAINER:
        return None, "container_engine_mismatch"
    if row.get("owned_by") != engine:
        return None, "owned_by_mismatch"
    if row.get("metrics") != "on":
        return None, "metrics_off_is_not_remeasure"
    model = row.get("model")
    if model is not None and model != EXPECTED_MODEL:
        return None, "model_mismatch"
    rows = row.get("datasets")
    if not isinstance(rows, list):
        return None, "datasets_required"
    datasets: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in rows:
        if not isinstance(item, Mapping):
            return None, "datasets_required"
        parsed, reason = _parse_dataset(item)
        if reason or parsed is None:
            return None, reason or "datasets_required"
        if parsed["dataset"] in seen:
            return None, "duplicate_dataset"
        seen.add(parsed["dataset"])
        datasets.append(parsed)
    if "random" not in seen:
        return None, "random_required"
    shared = [item for item in datasets if item["dataset"] != "random"]
    if len(shared) != 1:
        return None, "shared_dataset_required"
    tool_sets = {item["measured_tools"] for item in datasets}
    if len(tool_sets) != 1:
        return None, "tool_set_mismatch"
    return {
        "engine": engine,
        "image_id": image_id,
        "image_repo": repo,
        "datasets": datasets,
        "shared": (shared[0]["dataset"], shared[0]["documented_as"]),
        "measured_tools": datasets[0]["measured_tools"],
    }, None


def _expected_engines(capture: Mapping[str, Any]) -> tuple[tuple[str, ...], str | None]:
    scope = capture.get("engine_scope")
    if scope in (None, ""):
        return ENGINE_ORDER, None
    if scope not in ENGINE_ORDER:
        return (), "engine_scope_mismatch"
    if capture.get("scoped_by") != "eng":
        return (), "eng_scope_required"
    return (scope,), None


def _parse_engines(capture: Mapping[str, Any]) -> tuple[list[dict[str, Any]] | None, str | None]:
    expected, scope_reason = _expected_engines(capture)
    if scope_reason:
        return None, scope_reason
    rows = capture.get("engines")
    if not isinstance(rows, list) or len(rows) != len(expected):
        return None, "sglang_then_vllm_required" if len(expected) == 2 else "engine_scope_mismatch"
    parsed: list[dict[str, Any]] = []
    for engine_name, row in zip(expected, rows, strict=True):
        if not isinstance(row, Mapping) or row.get("engine") != engine_name:
            return None, "sglang_then_vllm_required" if len(expected) == 2 else "engine_scope_mismatch"
        engine, reason = _parse_engine(engine_name, row)
        if reason or engine is None:
            return None, reason or "sglang_then_vllm_required"
        parsed.append(engine)
    shared = {engine["shared"] for engine in parsed}
    if len(shared) != 1:
        return None, "dataset_mismatch"
    tools = {engine["measured_tools"] for engine in parsed}
    if len(tools) != 1:
        return None, "tool_set_mismatch"
    run_ids = [
        cell["run_id"]
        for engine in parsed
        for dataset in engine["datasets"]
        for cell in dataset["cells"]
        if cell["run_id"]
    ]
    if len(run_ids) != len(set(run_ids)):
        return None, "distinct_run_ids_required"
    return parsed, None


def _explicit_zero(engines: list[dict[str, Any]]) -> bool:
    for engine in engines:
        for dataset in engine["datasets"]:
            for cell in dataset["cells"]:
                if cell["succeeded"] == 0:
                    return True
                if any(value == 0 for value in cell["metrics"].values()):
                    return True
    return False


def _unobserved_metric(engines: list[dict[str, Any]]) -> bool:
    for engine in engines:
        for dataset in engine["datasets"]:
            for cell in dataset["cells"]:
                if cell["integrity"] == "not_in_scope":
                    continue
                if cell["succeeded"] is None or cell["failed"] is None:
                    return True
                if cell["missing"]:
                    return True
                if any(value is None for value in cell["metrics"].values()):
                    return True
    return False


def record_compare(capture: Mapping[str, Any] | None) -> dict[str, Any]:
    """Record one reviewer compare, or reject a claim that is not that remasure."""
    result = _shell()
    if not isinstance(capture, Mapping) or not capture:
        result.update(verdict="unobserved", reason="no_live_capture")
        return result
    if capture.get("formal_done") is True or capture.get("formal_clear") is True:
        return _reject(result, "formal_done_refused")
    if capture.get("acceptance") == "accepted":
        return _reject(result, "formal_done_refused")
    if capture.get("eng_accepts_formal_soft_ok") is True:
        return _reject(result, "formal_done_refused")
    if any(capture.get(flag) is True for flag in _ZERO_FLAGS):
        return _reject(result, "zero_claim_refused")
    if any(_zero_text(capture.get(key)) for key in ("conclusion", "note", "claim")):
        return _reject(result, "zero_claim_refused")
    source = capture.get("source")
    if source in _REDO or capture.get("reused_matrix") is True:
        return _reject(result, _REDO.get(source, "soft_ok_matrix_is_not_wave4"))
    if source != "live":
        return _reject(result, "source_is_not_live")
    for key in _PASS_RATE_KEYS:
        if key in capture and capture.get(key) is not None:
            return _reject(result, "invented_pass_rate")
    if capture.get("not_reproduced") is True:
        if capture.get("engines"):
            return _reject(result, "not_reproduced_has_no_matrix")
        result.update(
            verdict="not_reproduced",
            reason="not_reproduced",
            formal_done=False,
            formal_soft_ok=False,
            pass_rate=None,
            null_metrics_as_zero=False,
            matrix_reused_as_formal=False,
            comparison_executed=False,
            run_ids=None,
        )
        return result
    if capture.get("model") != EXPECTED_MODEL:
        return _reject(result, "model_mismatch")
    base_url = capture.get("base_url")
    if base_url is not None and (not isinstance(base_url, str) or _host(base_url) != LIVE_BASE_URL):
        return _reject(result, "host_mismatch")
    engines, reason = _parse_engines(capture)
    if reason or engines is None:
        return _reject(result, reason or "sglang_then_vllm_required")
    run_ids: dict[str, dict[str, dict[str, str]]] = {}
    not_in_scope: dict[str, dict[str, list[str]]] = {}
    for engine in engines:
        run_ids[engine["engine"]] = {}
        not_in_scope[engine["engine"]] = {}
        for dataset in engine["datasets"]:
            measured: dict[str, str] = {}
            skipped: list[str] = []
            for cell in dataset["cells"]:
                if cell["integrity"] == "not_in_scope":
                    skipped.append(cell["tool"])
                else:
                    measured[cell["tool"]] = cell["run_id"]
            run_ids[engine["engine"]][dataset["dataset"]] = measured
            not_in_scope[engine["engine"]][dataset["dataset"]] = skipped
    shared_name, documented = engines[0]["shared"]
    result.update(
        verdict="live_remeasure_recorded",
        reason="live_capture",
        capture_recorded=True,
        formal_done=False,
        formal_soft_ok=False,
        pass_rate=None,
        zero_claim=False,
        null_metrics_as_zero=False,
        matrix_reused_as_formal=False,
        matrix_numbers_invented=False,
        comparison_executed=False,
        observation_started=False,
        competitors_started=False,
        image_verified=False,
        metrics_on=True,
        engines=[engine["engine"] for engine in engines],
        datasets=["random", shared_name],
        shared_dataset=shared_name,
        documented_as=documented,
        competitor_set=[tool for tool in engines[0]["measured_tools"] if tool != OURS],
        ours=OURS,
        run_ids=run_ids,
        not_in_scope=not_in_scope,
        explicit_zero_observed=_explicit_zero(engines),
        unobserved_metric=_unobserved_metric(engines),
        base_url=LIVE_BASE_URL,
        model=EXPECTED_MODEL,
        image_ids={engine["engine"]: engine["image_id"] for engine in engines},
    )
    return result


def _service(base_url: str | None) -> dict[str, Any]:
    return {
        "soft_ok": True,
        "soft_ok_closes_formal": False,
        "blocked_on_host_closes_formal": False,
        "no_host_requested_closes_formal": False,
        "no_host_requested_is_formal_soft_ok": False,
        "no_host_requested_is_host_unavailable": False,
        "formal_soft_ok": False,
        "clear": CLEAR,
        "acceptance": ACCEPTANCE,
        "formal_done": False,
        "label": BLOCKED,
        "pass_rate": None,
        "null_metrics_as_zero": False,
        "zero_claim": False,
        "matrix_reused_as_formal": False,
        "run_ids": None,
        "comparison_executed": False,
        "observation_started": False,
        "competitors_started": False,
        "vllm_phase": "not_executed",
        "endpoint": base_url,
        "models_http_status": None,
        "metrics_http_status": None,
    }


class UrllibTransport:
    """Direct HTTP. No proxy, so a Tailscale address is not sent elsewhere."""

    def __init__(self, *, timeout: float = PROBE_TIMEOUT_S):
        self.timeout = timeout
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _open(self, url: str) -> dict[str, Any]:
        request = urllib.request.Request(url, headers={"Accept": "*/*"}, method="GET")
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                status = int(getattr(response, "status", 200))
                raw = response.read(65536)
                return {"status": status, "nbytes": len(raw), "raw": raw, "error": None}
        except urllib.error.HTTPError as exc:
            return {"status": exc.code, "nbytes": 0, "raw": b"", "error": None}
        except (OSError, urllib.error.URLError, TimeoutError) as exc:
            return {"status": None, "nbytes": 0, "raw": b"", "error": type(exc).__name__}

    def models(self, base_url: str) -> dict[str, Any]:
        opened = self._open(_host(base_url) + "/v1/models")
        raw = opened.pop("raw", b"")
        model_ids: list[str] = []
        owned_by: dict[str, str] = {}
        if opened.get("status") == 200 and raw:
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (UnicodeError, json.JSONDecodeError):
                payload = None
            data = payload.get("data") if isinstance(payload, dict) else None
            if isinstance(data, list):
                for item in data:
                    if not isinstance(item, dict):
                        continue
                    model_id = item.get("id")
                    if not isinstance(model_id, str) or not model_id:
                        continue
                    model_ids.append(model_id)
                    owner = item.get("owned_by")
                    if isinstance(owner, str) and owner:
                        owned_by[model_id] = owner
        opened["model_ids"] = model_ids
        opened["owned_by"] = owned_by
        return opened

    def metrics(self, base_url: str) -> dict[str, Any]:
        opened = self._open(_host(base_url) + "/metrics")
        opened.pop("raw", None)
        return opened


def _call(method: Any, base_url: str) -> dict[str, Any]:
    try:
        result = method(base_url)
    except (OSError, urllib.error.URLError, TimeoutError) as exc:
        return {"status": None, "error": type(exc).__name__, "nbytes": 0}
    if not isinstance(result, Mapping):
        return {"status": None, "error": "probe_failed", "nbytes": 0}
    return dict(result)


def _mark_unavailable(service: dict[str, Any], base_url: str, probe_result: Mapping[str, Any]) -> None:
    service.update(
        mode=BLOCKED,
        reason="host_unavailable",
        target=base_url,
        probe_result=dict(probe_result),
        probed_at=_now(),
    )


def attempt_probe(base_url: str | None = None, *, transport: Any = None) -> dict[str, Any]:
    """Probe models and metrics. Never starts a competitor compare."""
    service = _service(base_url)
    if not base_url:
        service.update(mode=BLOCKED, reason="no_host_requested")
        return {"service": service, "live": None}
    client = transport if transport is not None else UrllibTransport()
    models = _call(client.models, base_url)
    service["models_http_status"] = models.get("status")
    if models.get("error") or models.get("status") is None:
        _mark_unavailable(service, base_url, {"models": models.get("error") or "unreachable"})
        service["error"] = models.get("error")
        return {"service": service, "live": None}
    if models.get("status") != 200:
        service.update(mode=BLOCKED, reason="service_down")
        return {"service": service, "live": None}
    model_ids = models.get("model_ids")
    if not isinstance(model_ids, list) or EXPECTED_MODEL not in model_ids:
        service.update(mode=BLOCKED, reason="model_mismatch", model_ids=model_ids or [])
        return {"service": service, "live": None}
    owners = models.get("owned_by") if isinstance(models.get("owned_by"), Mapping) else {}
    owner = owners.get(EXPECTED_MODEL)
    service["owned_by"] = owner
    if owner != EXPECTED_OWNED_BY:
        service.update(mode=BLOCKED, reason="owned_by_mismatch")
        return {"service": service, "live": None}
    metrics = _call(client.metrics, base_url)
    service["metrics_http_status"] = metrics.get("status")
    if metrics.get("error") or metrics.get("status") is None:
        service.update(
            mode=BLOCKED,
            reason="metrics_unreachable",
            error=metrics.get("error"),
            target=base_url,
            probe_result={"metrics": metrics.get("error") or "unreachable"},
            probed_at=_now(),
        )
        return {"service": service, "live": None}
    nbytes = metrics.get("nbytes")
    if metrics.get("status") != 200 or not isinstance(nbytes, int) or nbytes <= 0:
        service.update(mode=BLOCKED, reason="metrics_off")
        return {"service": service, "live": None}
    service.update(
        mode="metrics_on",
        reason="live_contrast_not_executed",
        label="live_contrast_not_executed",
        metrics_on=True,
        metrics_nbytes=nbytes,
        model=EXPECTED_MODEL,
        probed_engine="sglang",
    )
    return {"service": service, "live": None}


def _outcome(service: Mapping[str, Any], live: Mapping[str, Any] | None) -> str:
    verdict = live.get("verdict") if live else None
    if verdict == "live_remeasure_recorded":
        return "live_remeasure_recorded"
    if verdict == "not_reproduced":
        return "not_reproduced"
    if verdict == "rejected":
        return "rejected"
    if service.get("reason") == "live_contrast_not_executed":
        return "live_contrast_not_executed"
    if service.get("reason") in _HOST_BLOCK or verdict in {None, "unobserved"}:
        return BLOCKED
    return BLOCKED


def _history_present(comparison: str, results: str) -> bool:
    return (
        "原始七工具结果" in comparison
        and "GSM8K" in comparison
        and "随机" in comparison
        and "七工具" in results
    )


def build_report(
    comparison_text: str,
    results_text: str,
    *,
    base_url: str | None = None,
    transport: Any = None,
    capture: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Cite the published MATRIX. A capture does not close Formal W4-1."""
    probe = attempt_probe(base_url, transport=transport)
    live = record_compare(capture) if capture else None
    service = probe["service"]
    outcome = _outcome(service, live)
    recorded = outcome == "live_remeasure_recorded"
    soft = outcome in {BLOCKED, "live_contrast_not_executed", "not_reproduced"}
    if recorded:
        reason = "live_capture"
    elif outcome == "not_reproduced":
        reason = "not_reproduced"
    elif outcome == "rejected" and live is not None:
        reason = live.get("reason")
    else:
        reason = service.get("reason")
    return {
        "card": CARD,
        "wave": WAVE,
        "tip": TIP,
        "parent_tip": PARENT_TIP,
        "formal_stamp_tip": FORMAL_STAMP_TIP,
        "tip_move": TIP_MOVE,
        "formal_stamp": "Wave-4 OPEN",
        "clear": CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "outcome": outcome,
        "reason": reason,
        "acceptance": ACCEPTANCE,
        "formal_done": False,
        "formal_soft_ok": False,
        "soft_ok": soft,
        "soft_ok_label": reason if soft else None,
        "soft_ok_closes_formal": False,
        "blocked_on_host_closes_formal": False,
        "no_host_requested_closes_formal": False,
        "no_host_requested_is_host_unavailable": False,
        "no_host_requested_is_formal_soft_ok": False,
        "eng_allows_blocked_on_host_as_done": False,
        "eng_prefers_live": True,
        "pass_rate": None,
        "zero_claim": False,
        "null_metrics_as_zero": False,
        "matrix_reused_as_formal": False,
        "matrix_numbers_invented": False,
        "metrics_on": bool(service.get("metrics_on") or (live and live.get("metrics_on"))),
        "w4_2_redone": False,
        "w4_3_redone": False,
        "w4_4_redone": False,
        "history_rewritten": False,
        "formula_changed": False,
        "observation_started": False,
        "competitors_started": False,
        "comparison_executed": False,
        "image_verified": False,
        "dig_hold": True,
        "scope": "W4-1",
        "excluded": [
            "W4-2",
            "W4-3 redo",
            "W4-4 redo",
            "dig",
            "homepage",
            "alloy",
            "codex residual",
            "weekly docs",
        ],
        "gap": GAP,
        "history_present": _history_present(comparison_text, results_text),
        "not_closed_by": list(NOT_CLOSED_BY),
        "live_base_url": LIVE_BASE_URL,
        "base_url": base_url,
        "configured_sglang_image_prefix": IMAGE_PREFIX,
        "configured_vllm_image_prefix": VLLM_IMAGE_PREFIX,
        "configured_sglang_image_repo": SGLANG_IMAGE_REPO,
        "configured_vllm_image_repo": VLLM_IMAGE_REPO,
        "prior_image_prefix": PRIOR_IMAGE_PREFIX,
        "engine_order": list(ENGINE_ORDER),
        "datasets": list(live.get("datasets")) if recorded and live else list(DATASETS),
        "shared_dataset": live.get("shared_dataset") if recorded and live else SHARED_DATASET,
        "competitor_catalog": list(COMPETITOR_CATALOG),
        "run_id_pattern": RUN_PREFIX + "<12 lowercase hex>",
        "evidence_dir": EVIDENCE_DIR,
        "required_host": required_host(),
        "service": service,
        "live": live,
        "run_ids": live.get("run_ids") if recorded else None,
        "citations": CITATIONS,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="W4-1 competitor random + shared remasure")
    parser.add_argument("--comparison", type=Path, default=DEFAULT_COMPARISON)
    parser.add_argument("--results", type=Path, default=DEFAULT_RESULTS)
    parser.add_argument("--base-url", default=LIVE_BASE_URL)
    parser.add_argument("--capture", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument(
        "--no-probe",
        action="store_true",
        help="Skip the host probe. Do not start a competitor compare either way.",
    )
    args = parser.parse_args(argv)
    capture = None
    if args.capture is not None:
        capture = json.loads(args.capture.read_text(encoding="utf-8"))
        if not isinstance(capture, dict):
            raise SystemExit("capture JSON must be an object")
    report = build_report(
        args.comparison.read_text(encoding="utf-8"),
        args.results.read_text(encoding="utf-8"),
        base_url=None if args.no_probe else args.base_url,
        capture=capture,
    )
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    summary = {
        "clear": report["clear"],
        "outcome": report["outcome"],
        "reason": report["reason"],
        "acceptance": report["acceptance"],
        "formal_done": report["formal_done"],
        "soft_ok": report["soft_ok"],
        "soft_ok_closes_formal": report["soft_ok_closes_formal"],
        "pass_rate": report["pass_rate"],
        "null_metrics_as_zero": report["null_metrics_as_zero"],
        "zero_claim": report["zero_claim"],
        "matrix_reused_as_formal": report["matrix_reused_as_formal"],
        "comparison_executed": report["comparison_executed"],
        "base_url": report["base_url"],
        "dig_hold": report["dig_hold"],
    }
    if args.output is None:
        print(payload, end="")
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload, encoding="utf-8")
        print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
