"""Capture a Wave-4 each-normalization remasure. Probe only.

The default path calls ``GET /v1/models`` and ``GET /metrics``. It does not
import ``perf_benchmark``, does not start ``normalization_matrix.py``, and
does not rewrite the 2026-10-28 normalization tables. A reviewer capture can
record new ``run-w4-`` + 12 hex run ids for each in-scope normalization
plugin, SGLang then vLLM, with an honesty label on every plugin.

``formal_done`` stays false. Soft-OK environment paths do not close Formal
W4-2. A per-plugin honesty label is a product outcome of a capture, and it
is not an environment Soft-OK path. ``pass_rate`` stays null. This module
does not claim 43/43.

Pairing with the existing matrix is ``adapt_matrix_row``: it maps one fresh
``normalization_matrix.py`` result row onto a capture cell. It refuses
``prepared_only`` and published 2026-10-28 run ids.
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


TIP = "c081f5e8483b1ff0ac3fd79adb42d08d701e3e5d"
PARENT_TIP = "cf546068dbeaa6587674fd0472e17a6f8b5c81d2"
FORMAL_STAMP_TIP = "0f3df1030814ebb73d1fb91023fa666712b03531"
TIP_MOVE = "after #120"
CARD = "W4-2"
WAVE = "W4-2"
CLEAR = "each_normalization_live"
CLEAR_MEANS = (
    "measured each-normalization live remasure with new run ids "
    "(host UP preferred); Soft-OK blocked_on_host is honesty only unless Eng accepts Formal Soft-OK"
)
CLEAR_DOES_NOT_MEAN = (
    "Soft-OK MATRIX / Soft-OK normalization tables alone; invent pass rates; "
    "rewrite 2026-10-28 tables; claim 43/43; "
    "Soft-OK blocked_on_host / no_host_requested alone while Eng prefers live; "
    "dig unlock; W4-1/W4-3/W4-4 redo"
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
MATRIX_MODULE = "benchmarks/real_serving_validation_2026_10_28/normalization_matrix.py"
# Status strings written by normalization_matrix.py run/prepare. The adapter
# maps a fresh row. It does not read the 2026-10-28 product tables.
MATRIX_PASSED = "passed"
MATRIX_FAILED = "failed"
MATRIX_CONTEXT = "unsupported_context"
MATRIX_PREPARED = "prepared_only"
HONESTY_PASSED = "passed"
HONESTY_FAIL = "fail"
HONESTY_TEMPLATE = "template_limit"
HONESTY_CONTEXT = "context_exceed"
HONESTY_UNSUPPORTED = "unsupported"
HONESTY_INDETERMINATE = "indeterminate"
HONESTY_OUT = "not_in_scope"
MEASURED_HONESTY = frozenset(
    (
        HONESTY_PASSED,
        HONESTY_FAIL,
        HONESTY_TEMPLATE,
        HONESTY_CONTEXT,
        HONESTY_UNSUPPORTED,
        HONESTY_INDETERMINATE,
    )
)
_HONESTY = {
    "passed": HONESTY_PASSED,
    "fail": HONESTY_FAIL,
    "failed": HONESTY_FAIL,
    "template_limit": HONESTY_TEMPLATE,
    "template-limit": HONESTY_TEMPLATE,
    "context_exceed": HONESTY_CONTEXT,
    "context-exceed": HONESTY_CONTEXT,
    "unsupported": HONESTY_UNSUPPORTED,
    "indeterminate": HONESTY_INDETERMINATE,
    "not_in_scope": HONESTY_OUT,
}
NOT_CLOSED_BY = (
    "W4-1",
    "W4-3",
    "W4-4",
    "Soft-OK MATRIX",
    "Soft-OK normalization tables",
    "43/43",
)
GAP = (
    "Wave-4 Formal remasure of each in-scope normalization plugin on the live "
    "Formal host, SGLang then vLLM, with a new run-w4- hex run id and an honesty "
    "label per plugin. The 2026-10-28 normalization tables are history."
)
EVIDENCE_DIR = "qa/w4-2-each-normalization-live"
REPO = Path(__file__).resolve().parents[1]
DEFAULT_NORMALIZATION = (
    REPO / "benchmarks/real_serving_validation_2026_10_28/normalization_results.md"
)
DEFAULT_COMPARISON = (
    REPO / "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
)
DEFAULT_RESULTS = REPO / "benchmarks/real_serving_validation_2026_10_28/RESULTS.md"
PUBLISHED_RUN_IDS = frozenset(
    (
        "run-849b63ad58fa",
        "run-737a4b7247b1",
        "run-795bc86d52f3",
        "run-50087256c92f",
        "run-71d3b99f7630",
        "run-9c46e6cf8774",
        "run-ad11394042b4",
        "run-eaa7ac5919d4",
        "run-40b3744b5399",
        "run-97a47be2c9d5",
        "run-160f76008214",
        "run-c7f206df8beb",
    )
)
PUBLISHED_IMAGE_MARKERS = ("9c0bebd40abe", "b5416a515191", PRIOR_IMAGE_PREFIX)
_REDO = {
    "matrix": "soft_ok_normalization_is_not_wave4",
    "soft_ok_matrix": "soft_ok_normalization_is_not_wave4",
    "normalization_results": "soft_ok_normalization_is_not_wave4",
    "comparison_tables": "soft_ok_normalization_is_not_wave4",
    "results": "soft_ok_normalization_is_not_wave4",
    "2026-10-28": "soft_ok_normalization_is_not_wave4",
    "prepared_only": "prepared_only_is_not_live",
    "w4-1": "w4_1_is_not_this_card",
    "w4_1": "w4_1_is_not_this_card",
    "competitor_random_shared": "w4_1_is_not_this_card",
    "w4-3": "w4_3_is_not_this_card",
    "w4_3": "w4_3_is_not_this_card",
    "obs_on_off_remeasure": "w4_3_is_not_this_card",
    "observation": "w4_3_is_not_this_card",
    "w4-4": "w4_4_is_not_this_card",
    "w4_4": "w4_4_is_not_this_card",
    "cache_salt": "w4_4_is_not_this_card",
    "cache_salt_prefix_dual_run": "w4_4_is_not_this_card",
    "dig": "out_of_scope",
    "estimate": "estimate_is_not_measured",
    "stitched": "stitched_history_is_not_formal",
    "multi_round": "stitched_history_is_not_formal",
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
_SUMMARY_KEYS = frozenset(("passed_count", "pass_count", "success_count"))
_ZERO_FLAGS = ("zero_claim", "zero_pass", "null_as_zero", "matrix_closes_formal")
_ZERO_MARKERS = (
    "pass rate is zero",
    "success rate is zero",
    "null is zero",
    "missing is pass",
    "null is pass",
    "soft-ok matrix closes",
)
_CLAIM_MARKERS = ("43/43", "43 of 43")
_IMAGE_REPOS = {"sglang": SGLANG_IMAGE_REPO, "vllm": VLLM_IMAGE_REPO}
_PLUGIN_NAME = re.compile(r'\bname="([^"]+)"')


def catalog_plugins(root: Path | None = None) -> tuple[str, ...]:
    """Registered normalization names, read from plugin sources.

    This does not import ``perf_benchmark``. Names are the ``name=`` argument
    on ``@register_plugin`` in each normalization package.
    """
    base = (root or REPO) / "perf_benchmark" / "plugins" / "normalization"
    names: list[str] = []
    for directory in sorted(path for path in base.iterdir() if path.is_dir()):
        source = directory / "__init__.py"
        if not source.is_file():
            continue
        text = source.read_text(encoding="utf-8")
        start = text.find("@register_plugin(")
        if start < 0:
            continue
        match = _PLUGIN_NAME.search(text[start : start + 500])
        if match is None:
            raise RuntimeError(f"normalization plugin name missing: {directory.name}")
        names.append(match.group(1))
    if not names:
        raise RuntimeError("normalization catalog is empty")
    if len(names) != len(set(names)):
        raise RuntimeError("duplicate normalization plugin name")
    return tuple(names)


CATALOG = catalog_plugins()
CATALOG_SET = frozenset(CATALOG)
CITATIONS = {
    "tip": TIP,
    "parent_tip": PARENT_TIP,
    "formal_stamp_tip": FORMAL_STAMP_TIP,
    "tip_move": TIP_MOVE,
    "formal_stamp": "Wave-4 OPEN",
    "lock": "researchy/ac-lock-2026-11-01-w4-2-each-normalization-live.md",
    "notion": "https://app.notion.com/p/40a91aaf20ca8149acd4d1851888f654",
    "epic": "https://app.notion.com/p/40a91aaf20ca817ba41ce41ba6e5d6db",
    "map": "researchy/real-serving-open-issues-map-2026-10-28.md",
    "narrative": "docs/research/each-normalization-live-2026-11-01.md",
    "evidence": EVIDENCE_DIR,
    "run_id_minting": EVIDENCE_DIR + "/run-id-minting.md",
    "normalization_results": (
        "benchmarks/real_serving_validation_2026_10_28/normalization_results.md"
    ),
    "comparison": (
        "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
    ),
    "results": "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
    "matrix": MATRIX_MODULE,
    "w4_1_lock": "researchy/ac-lock-2026-11-01-w4-1-competitor-random-shared.md",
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
    "catalog_size": len(CATALOG),
    "history_only": [
        "benchmarks/real_serving_validation_2026_10_28/normalization_results.md",
        "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md",
        "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
    ],
}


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
        "claimed_43_of_43": False,
        "zero_claim": False,
        "null_metrics_as_zero": False,
        "matrix_reused_as_formal": False,
        "history_rewritten": False,
        "normalization_tables_rewritten": False,
        "historical_table_is_formal_proof": False,
        "capture_recorded": False,
        "normalization_executed": False,
        "matrix_started": False,
        "w4_1_redone": False,
        "w4_3_redone": False,
        "w4_4_redone": False,
        "formula_changed": False,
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
        claimed_43_of_43=False,
        zero_claim=False,
        null_metrics_as_zero=False,
        matrix_reused_as_formal=False,
        history_rewritten=False,
        normalization_tables_rewritten=False,
        historical_table_is_formal_proof=False,
        capture_recorded=False,
        normalization_executed=False,
        matrix_started=False,
        run_ids=None,
    )
    return result


def required_host() -> dict[str, Any]:
    """Pointer at the Formal host. Recording it does not run the matrix."""
    return {
        "role": "required_not_measured",
        "kind": "windows_docker_formal_sglang_then_vllm",
        "executed": False,
        "measured": False,
        "formal_done": False,
        "pass_rate": None,
        "claimed_43_of_43": False,
        "base_url": LIVE_BASE_URL,
        "order": list(ENGINE_ORDER),
        "model": EXPECTED_MODEL,
        "plugins": list(CATALOG),
        "catalog_size": len(CATALOG),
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
            "SGLang first, then vLLM, on this Windows Docker host. Each in-scope "
            "normalization plugin gets a new run-w4- hex run id and an honesty "
            "label. A models/metrics probe does not start normalization_matrix.py "
            "and does not invent a pass rate. The 2026-10-28 normalization tables "
            "are not this remasure, and 43/43 is not a claim this card makes."
        ),
    }


def _host(url: str) -> str:
    return url.strip().rstrip("/")


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _lower_text(value: object) -> str:
    return value.casefold() if isinstance(value, str) else ""


def _zero_text(value: object) -> bool:
    lowered = _lower_text(value)
    return any(marker in lowered for marker in _ZERO_MARKERS)


def _claim_text(value: object) -> bool:
    lowered = _lower_text(value)
    return any(marker in lowered for marker in _CLAIM_MARKERS)


def _honesty(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    return _HONESTY.get(value.strip().casefold())


def _wave4_run_id(run_id: object) -> tuple[str | None, str | None]:
    if not isinstance(run_id, str):
        return None, "wave4_run_id_required"
    text = run_id.strip()
    if text in PUBLISHED_RUN_IDS:
        return None, "published_run_is_not_live"
    if RUN_ID_RE.fullmatch(text) is None:
        return None, "wave4_run_id_required"
    return text, None


def _missing(cell: Mapping[str, Any], honesty: str) -> tuple[list[str] | None, str | None]:
    raw_missing = cell.get("missing")
    if raw_missing is None:
        missing: list[str] = []
    elif not isinstance(raw_missing, list):
        return None, "missing_not_a_list"
    else:
        missing = []
        for item in raw_missing:
            if not isinstance(item, str) or not item.strip():
                return None, "missing_field_blank"
            missing.append(item.strip())
    if honesty == HONESTY_PASSED and missing:
        return None, "missing_is_not_pass"
    raw_metrics = cell.get("metrics")
    if raw_metrics is None:
        return missing, None
    if not isinstance(raw_metrics, Mapping):
        return None, "metrics_not_an_object"
    missing_set = set(missing)
    for key, value in raw_metrics.items():
        if key in _PASS_RATE_KEYS and value is not None:
            return None, "invented_pass_rate"
        if value is None or value == "?":
            if key in missing_set:
                continue
            if honesty == HONESTY_PASSED:
                return None, "missing_is_not_pass"
            return None, "metric_unlabeled_null"
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None, "metric_not_number"
        if key in missing_set and value == 0:
            return None, "null_metric_is_not_zero"
    return missing, None


def _parse_plugin(cell: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    plugin = cell.get("plugin")
    if plugin not in CATALOG_SET:
        return None, "plugin_not_in_catalog"
    honesty = _honesty(cell.get("honesty"))
    if honesty is None:
        return None, "honesty_not_in_contract"
    for key in _PASS_RATE_KEYS:
        if key in cell and cell.get(key) is not None:
            return None, "invented_pass_rate"
    if cell.get("formal_done") is True:
        return None, "formal_done_refused"
    if _claim_text(cell.get("note")) or _claim_text(cell.get("claim")):
        return None, "claim_43_of_43_refused"
    missing, missing_reason = _missing(cell, honesty)
    if missing_reason or missing is None:
        return None, missing_reason or "missing_not_a_list"
    if honesty == HONESTY_OUT:
        if cell.get("run_id") not in (None, ""):
            return None, "not_in_scope_is_not_measured"
        if missing or cell.get("metrics"):
            return None, "not_in_scope_is_not_measured"
        return {"plugin": plugin, "honesty": honesty, "run_id": None, "missing": []}, None
    run_id, run_reason = _wave4_run_id(cell.get("run_id"))
    if run_reason or run_id is None:
        return None, run_reason or "wave4_run_id_required"
    return {
        "plugin": plugin,
        "honesty": honesty,
        "run_id": run_id,
        "missing": missing,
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


def _parse_plugins(
    rows: object,
    expected: tuple[str, ...],
    *,
    scoped: bool,
) -> tuple[list[dict[str, Any]] | None, str | None]:
    if not isinstance(rows, list) or not rows:
        return None, "plugins_required"
    parsed: list[dict[str, Any]] = []
    seen: set[str] = set()
    expected_set = set(expected)
    for row in rows:
        if not isinstance(row, Mapping):
            return None, "plugins_required"
        item, reason = _parse_plugin(row)
        if reason or item is None:
            return None, reason or "plugins_required"
        if item["plugin"] in seen:
            return None, "duplicate_plugin"
        seen.add(item["plugin"])
        in_scope = item["plugin"] in expected_set
        if item["honesty"] == HONESTY_OUT:
            if not scoped:
                return None, "not_in_scope_requires_eng_scope"
            if in_scope:
                return None, "in_scope_plugin_unmeasured"
            parsed.append(item)
            continue
        if not in_scope:
            return None, "plugin_outside_scope"
        parsed.append(item)
    if any(name not in seen for name in expected):
        return None, "plugin_missing"
    return parsed, None


def _parse_engine(
    engine: str,
    row: Mapping[str, Any],
    expected: tuple[str, ...],
    *,
    scoped: bool,
    condition: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    for key, value in condition.items():
        if key in row and row.get(key) != value:
            return None, "same_condition_mismatch"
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
    plugins, reason = _parse_plugins(row.get("plugins"), expected, scoped=scoped)
    if reason or plugins is None:
        return None, reason or "plugins_required"
    return {
        "engine": engine,
        "image_id": image_id,
        "image_repo": repo,
        "plugins": plugins,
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


def _expected_plugins(capture: Mapping[str, Any]) -> tuple[tuple[str, ...], bool, str | None]:
    scope = capture.get("plugin_scope")
    if scope in (None, ""):
        return CATALOG, False, None
    if capture.get("scoped_by") != "eng":
        return (), False, "eng_scope_required"
    if not isinstance(scope, list) or not scope:
        return (), False, "plugin_scope_mismatch"
    names: list[str] = []
    for item in scope:
        if item not in CATALOG_SET:
            return (), False, "plugin_not_in_catalog"
        if item in names:
            return (), False, "duplicate_plugin"
        names.append(item)
    return tuple(names), True, None


def _same_condition(capture: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    if capture.get("model") != EXPECTED_MODEL:
        return None, "model_mismatch"
    concurrency = capture.get("concurrency")
    if type(concurrency) is not int or concurrency <= 0:
        return None, "concurrency_required"
    output_cap = capture.get("output_cap")
    if type(output_cap) is not int or output_cap <= 0:
        return None, "output_cap_required"
    eos = capture.get("eos")
    if not isinstance(eos, str) or not eos.strip():
        return None, "eos_required"
    window = capture.get("metric_window")
    if not isinstance(window, str) or not window.strip():
        return None, "metric_window_required"
    return {
        "model": EXPECTED_MODEL,
        "concurrency": concurrency,
        "output_cap": output_cap,
        "eos": eos.strip(),
        "metric_window": window.strip(),
    }, None


def _parse_engines(
    capture: Mapping[str, Any],
    condition: Mapping[str, Any],
) -> tuple[list[dict[str, Any]] | None, str | None]:
    expected_engines, engine_reason = _expected_engines(capture)
    if engine_reason:
        return None, engine_reason
    expected_plugins, scoped, plugin_reason = _expected_plugins(capture)
    if plugin_reason:
        return None, plugin_reason
    rows = capture.get("engines")
    if not isinstance(rows, list) or len(rows) != len(expected_engines):
        if len(expected_engines) == 2:
            return None, "sglang_then_vllm_required"
        return None, "engine_scope_mismatch"
    parsed: list[dict[str, Any]] = []
    for engine_name, row in zip(expected_engines, rows, strict=True):
        if not isinstance(row, Mapping) or row.get("engine") != engine_name:
            if len(expected_engines) == 2:
                return None, "sglang_then_vllm_required"
            return None, "engine_scope_mismatch"
        engine, reason = _parse_engine(
            engine_name,
            row,
            expected_plugins,
            scoped=scoped,
            condition=condition,
        )
        if reason or engine is None:
            return None, reason or "sglang_then_vllm_required"
        parsed.append(engine)
    plugin_sets = {
        tuple(item["plugin"] for item in engine["plugins"] if item["honesty"] != HONESTY_OUT)
        for engine in parsed
    }
    ordered = [tuple(sorted(names)) for names in plugin_sets]
    if len(set(ordered)) != 1:
        return None, "plugin_set_mismatch"
    run_ids = [item["run_id"] for engine in parsed for item in engine["plugins"] if item["run_id"]]
    if len(run_ids) != len(set(run_ids)):
        return None, "distinct_run_ids_required"
    return parsed, None


def _claim_fields(capture: Mapping[str, Any]) -> str | None:
    if capture.get("claim_43_of_43") is True or capture.get("claimed_43_of_43") is True:
        return "claim_43_of_43_refused"
    for key in ("conclusion", "note", "claim", "eos", "metric_window"):
        if _claim_text(capture.get(key)):
            return "claim_43_of_43_refused"
    for key in _SUMMARY_KEYS:
        value = capture.get(key)
        if value is None and key not in capture:
            continue
        if value is not None:
            if value == 43 or _claim_text(value):
                return "claim_43_of_43_refused"
            return "invented_pass_rate"
    return None


def _honesty_counts(engines: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    counts: dict[str, dict[str, int]] = {}
    for engine in engines:
        bucket: dict[str, int] = {}
        for item in engine["plugins"]:
            if item["honesty"] == HONESTY_OUT:
                continue
            bucket[item["honesty"]] = bucket.get(item["honesty"], 0) + 1
        counts[engine["engine"]] = bucket
    return counts


def _unobserved(engines: list[dict[str, Any]]) -> bool:
    for engine in engines:
        for item in engine["plugins"]:
            if item["honesty"] == HONESTY_OUT:
                continue
            if item["honesty"] == HONESTY_INDETERMINATE or item["missing"]:
                return True
    return False


def record_remasure(capture: Mapping[str, Any] | None) -> dict[str, Any]:
    """Record one reviewer remasure, or reject a claim that is not that remasure."""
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
    claim = _claim_fields(capture)
    if claim:
        return _reject(result, claim)
    source = capture.get("source")
    reused = (
        capture.get("reused_matrix") is True or capture.get("reused_normalization_table") is True
    )
    if source in _REDO or reused:
        return _reject(result, _REDO.get(source, "soft_ok_normalization_is_not_wave4"))
    if source != "live":
        return _reject(result, "source_is_not_live")
    for key in _PASS_RATE_KEYS:
        if key in capture and capture.get(key) is not None:
            return _reject(result, "invented_pass_rate")
    if capture.get("not_reproduced") is True:
        if capture.get("engines") or capture.get("plugins"):
            return _reject(result, "not_reproduced_has_no_plugins")
        result.update(
            verdict="not_reproduced",
            reason="not_reproduced",
            formal_done=False,
            formal_soft_ok=False,
            pass_rate=None,
            claimed_43_of_43=False,
            null_metrics_as_zero=False,
            matrix_reused_as_formal=False,
            normalization_executed=False,
            run_ids=None,
        )
        return result
    condition, condition_reason = _same_condition(capture)
    if condition_reason or condition is None:
        return _reject(result, condition_reason or "concurrency_required")
    base_url = capture.get("base_url")
    if base_url is not None and (not isinstance(base_url, str) or _host(base_url) != LIVE_BASE_URL):
        return _reject(result, "host_mismatch")
    engines, reason = _parse_engines(capture, condition)
    if reason or engines is None:
        return _reject(result, reason or "sglang_then_vllm_required")
    run_ids: dict[str, dict[str, str]] = {}
    honesty: dict[str, dict[str, str]] = {}
    not_in_scope: dict[str, list[str]] = {}
    expected_plugins, scoped, _plugin_reason = _expected_plugins(capture)
    for engine in engines:
        measured: dict[str, str] = {}
        labels: dict[str, str] = {}
        skipped = [item["plugin"] for item in engine["plugins"] if item["honesty"] == HONESTY_OUT]
        seen = {item["plugin"] for item in engine["plugins"]}
        if scoped:
            for name in CATALOG:
                if name not in seen and name not in expected_plugins:
                    skipped.append(name)
        for item in engine["plugins"]:
            if item["honesty"] == HONESTY_OUT:
                continue
            measured[item["plugin"]] = item["run_id"]
            labels[item["plugin"]] = item["honesty"]
        run_ids[engine["engine"]] = measured
        honesty[engine["engine"]] = labels
        not_in_scope[engine["engine"]] = skipped
    result.update(
        verdict="live_remeasure_recorded",
        reason="live_capture",
        capture_recorded=True,
        formal_done=False,
        formal_soft_ok=False,
        pass_rate=None,
        claimed_43_of_43=False,
        zero_claim=False,
        null_metrics_as_zero=False,
        matrix_reused_as_formal=False,
        history_rewritten=False,
        normalization_tables_rewritten=False,
        historical_table_is_formal_proof=False,
        normalization_executed=False,
        matrix_started=False,
        image_verified=False,
        metrics_on=True,
        engines=[engine["engine"] for engine in engines],
        plugin_scope=list(expected_plugins),
        catalog_size=len(CATALOG),
        scoped_by_eng=bool(capture.get("plugin_scope") or capture.get("engine_scope")),
        same_condition=dict(condition),
        honesty=honesty,
        honesty_counts=_honesty_counts(engines),
        run_ids=run_ids,
        not_in_scope=not_in_scope,
        unobserved_metric=_unobserved(engines),
        base_url=LIVE_BASE_URL,
        model=EXPECTED_MODEL,
        image_ids={engine["engine"]: engine["image_id"] for engine in engines},
    )
    return result


def adapt_matrix_row(row: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """Map one fresh normalization_matrix.py result row to a capture cell.

    ``prepared_only`` and a published 2026-10-28 run id stay out of the
    capture. A failed or context-exceeded row is not relabeled ``passed``.
    """
    if not isinstance(row, Mapping) or not row:
        return None, "matrix_row_required"
    source = row.get("source")
    if source in _REDO or row.get("historical") is True:
        return None, _REDO.get(source, "soft_ok_normalization_is_not_wave4")
    preparation = row.get("preparation")
    prepared = row.get("status") == MATRIX_PREPARED or (
        isinstance(preparation, Mapping) and preparation.get("status") == MATRIX_PREPARED
    )
    if prepared or (row.get("inference_verified") is False and "run_id" not in row):
        return None, "prepared_only_is_not_live"
    explicit = None
    if row.get("honesty") is not None:
        explicit = _honesty(row.get("honesty"))
        if explicit is None:
            return None, "honesty_not_in_contract"
    status = row.get("status")
    if status == MATRIX_PASSED:
        if explicit not in (None, HONESTY_PASSED):
            return None, "honesty_status_conflict"
        honesty = HONESTY_PASSED
    elif status == MATRIX_FAILED:
        if explicit == HONESTY_PASSED:
            return None, "fail_is_not_pass"
        if explicit in MEASURED_HONESTY:
            honesty = explicit
        elif explicit is None:
            honesty = HONESTY_FAIL
        else:
            return None, "honesty_status_conflict"
    elif status == MATRIX_CONTEXT:
        if explicit == HONESTY_PASSED:
            return None, "context_exceed_is_not_pass"
        honesty = HONESTY_CONTEXT
    elif status == "not_run":
        return None, "not_measured"
    elif explicit in MEASURED_HONESTY:
        honesty = explicit
    else:
        return None, "matrix_status_not_in_contract"
    plugin = row.get("plugin")
    if plugin not in CATALOG_SET:
        return None, "plugin_not_in_catalog"
    run_id, run_reason = _wave4_run_id(row.get("run_id"))
    if run_reason or run_id is None:
        return None, run_reason or "wave4_run_id_required"
    missing, missing_reason = _missing(row, honesty)
    if missing_reason or missing is None:
        return None, missing_reason or "missing_not_a_list"
    return {"plugin": plugin, "honesty": honesty, "run_id": run_id, "missing": missing}, None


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
        "claimed_43_of_43": False,
        "null_metrics_as_zero": False,
        "zero_claim": False,
        "matrix_reused_as_formal": False,
        "historical_table_is_formal_proof": False,
        "run_ids": None,
        "normalization_executed": False,
        "matrix_started": False,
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


def _mark_unavailable(
    service: dict[str, Any], base_url: str, probe_result: Mapping[str, Any]
) -> None:
    service.update(
        mode=BLOCKED,
        reason="host_unavailable",
        target=base_url,
        probe_result=dict(probe_result),
        probed_at=_now(),
    )


def attempt_probe(base_url: str | None = None, *, transport: Any = None) -> dict[str, Any]:
    """Probe models and metrics. Never starts the normalization matrix."""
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


def _history_present(normalization: str, comparison: str, results: str) -> bool:
    return (
        "43 项 normalization" in normalization
        and "Normalization 服务能力/模板限制" in comparison
        and "不能说 43/43 全通过" in comparison
        and "该数字不是把不同轮次包装为一次 43/43 通过" in results
    )


def build_report(
    normalization_text: str,
    comparison_text: str,
    results_text: str,
    *,
    base_url: str | None = None,
    transport: Any = None,
    capture: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Cite the published normalization tables. A capture does not close Formal W4-2."""
    probe = attempt_probe(base_url, transport=transport)
    live = record_remasure(capture) if capture else None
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
        "claimed_43_of_43": False,
        "zero_claim": False,
        "null_metrics_as_zero": False,
        "matrix_reused_as_formal": False,
        "history_rewritten": False,
        "normalization_tables_rewritten": False,
        "historical_table_is_formal_proof": False,
        "metrics_on": bool(service.get("metrics_on") or (live and live.get("metrics_on"))),
        "w4_1_redone": False,
        "w4_3_redone": False,
        "w4_4_redone": False,
        "formula_changed": False,
        "observation_started": False,
        "competitors_started": False,
        "normalization_executed": False,
        "matrix_started": False,
        "image_verified": False,
        "dig_hold": True,
        "scope": "W4-2",
        "excluded": [
            "W4-1 redo",
            "W4-3 redo",
            "W4-4 redo",
            "dig",
            "homepage",
            "alloy",
            "codex residual",
            "weekly docs",
            "43/43",
        ],
        "gap": GAP,
        "history_present": _history_present(normalization_text, comparison_text, results_text),
        "not_closed_by": list(NOT_CLOSED_BY),
        "live_base_url": LIVE_BASE_URL,
        "base_url": base_url,
        "configured_sglang_image_prefix": IMAGE_PREFIX,
        "configured_vllm_image_prefix": VLLM_IMAGE_PREFIX,
        "configured_sglang_image_repo": SGLANG_IMAGE_REPO,
        "configured_vllm_image_repo": VLLM_IMAGE_REPO,
        "prior_image_prefix": PRIOR_IMAGE_PREFIX,
        "engine_order": list(ENGINE_ORDER),
        "catalog": list(CATALOG),
        "catalog_size": len(CATALOG),
        "plugin_scope": list(live.get("plugin_scope")) if recorded and live else list(CATALOG),
        "run_id_pattern": RUN_PREFIX + "<12 lowercase hex>",
        "evidence_dir": EVIDENCE_DIR,
        "required_host": required_host(),
        "service": service,
        "live": live,
        "run_ids": live.get("run_ids") if recorded else None,
        "citations": CITATIONS,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="W4-2 each-normalization live remasure")
    parser.add_argument("--normalization", type=Path, default=DEFAULT_NORMALIZATION)
    parser.add_argument("--comparison", type=Path, default=DEFAULT_COMPARISON)
    parser.add_argument("--results", type=Path, default=DEFAULT_RESULTS)
    parser.add_argument("--base-url", default=LIVE_BASE_URL)
    parser.add_argument("--capture", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument(
        "--no-probe",
        action="store_true",
        help="Skip the host probe. Do not start the normalization matrix either way.",
    )
    args = parser.parse_args(argv)
    capture = None
    if args.capture is not None:
        capture = json.loads(args.capture.read_text(encoding="utf-8"))
        if not isinstance(capture, dict):
            raise SystemExit("capture JSON must be an object")
    report = build_report(
        args.normalization.read_text(encoding="utf-8"),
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
        "claimed_43_of_43": report["claimed_43_of_43"],
        "null_metrics_as_zero": report["null_metrics_as_zero"],
        "zero_claim": report["zero_claim"],
        "matrix_reused_as_formal": report["matrix_reused_as_formal"],
        "normalization_executed": report["normalization_executed"],
        "base_url": report["base_url"],
        "dig_hold": report["dig_hold"],
        "catalog_size": report["catalog_size"],
    }
    if args.output is None:
        print(payload, end="")
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload, encoding="utf-8")
        print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
