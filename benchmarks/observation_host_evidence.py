"""Codex #116 residual: Observation on/off host-evidence honesty.

LR-2/#116 Soft-OK, RS-9 Soft-OK, and W4-3 Formal stay history. This module
probes a Formal host or records one supplied on-minus-off number. It does not
start an Observation run.

Unconfigured `no_host_requested` is not host-unavailable and is not Formal
Soft-OK. A probed miss cites time, target URL, and probe result under
`host_unavailable`. `overhead=null` is not zero and is not a monitoring-overhead
pass. Prior Soft-OK run ids are not this Formal proof.
"""

from __future__ import annotations

import argparse
import json
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from benchmarks.observation_dcp_overhead import CLEAR as RS9_CLEAR
from benchmarks.observation_dcp_overhead import PUBLISHED_RUN_IDS
from benchmarks.observation_live_overhead import CLEAR as LR2_CLEAR
from benchmarks.observation_live_overhead import record_live_overhead


TIP = "539e12501305abcecd2ac2c7e6cd951412a90043"
TIP_SHORT = "539e1250"
STAMP_BASE = "53bb46cfdba903f90ce08f6c6e0b45db323a9a93"
STAMP_SHORT = "53bb46cf"
CARD = "Codex #116 residual"
CLEAR = "obs_host_evidence_honest"
CLEAR_MEANS = (
    "live Formal host evidence for Obs on/off overhead honesty with new run ids "
    "prefer run-cx116-… (host UP preferred); Soft-OK blocked_on_host is honesty "
    "only unless Eng accepts Formal Soft-OK after probed evidence"
)
CLEAR_DOES_NOT_MEAN = (
    "reuse LR-2/#116 Soft-OK blocked_on_host / no_host_requested alone; "
    "no_host_requested as host-unavailable; overhead=null as zero/pass; "
    "redo W4-3 obs_on_off_remeasure as this card; dig unlock; "
    "MATRIX Formal reopen; homepage/weekly"
)
ACCEPTANCE = "not_yet_accepted"
BLOCKED = "blocked_on_host"
W43_CLEAR = "obs_on_off_remeasure"
LIVE_BASE_URL = "http://100.113.93.11:30000"
SGLANG_IMAGE = "docker.xuanyuan.run/lmsysorg/sglang:latest"
VLLM_IMAGE = "docker.xuanyuan.run/vllm/vllm-openai:latest"
IMAGES = (SGLANG_IMAGE, VLLM_IMAGE)
RUN_PREFIX = "run-cx116-"
PROBE_TIMEOUT_S = 5
OPEN_ROW = "Observation 深度与开销"
OPEN_EVIDENCE = (
    "两引擎各 45 秒真实监控可用；WSL DCGM 基础 GPU 三字段通过，DCP profiling 不支持"
)
OPEN_MISSING = "需要支持 profiling 的环境；监控开/关同条件性能对照尚未验收"
LOCK_PATH = "researchy/ac-lock-2026-11-04-codex116-obs-host-evidence-honest.md"
LOCK_SHA256 = "107f3a28d1b54c7b83034bc7aa88847d912afda121f5ea9c5759a5691e2b8a69"
NOTION = "https://app.notion.com/p/40e91aaf20ca81799fbde64c7ab9e536"
REPO = Path(__file__).resolve().parents[1]
DEFAULT_COMPARISON = (
    REPO / "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
)
CITATIONS = {
    "tip": TIP,
    "tip_short": TIP_SHORT,
    "stamp_base": STAMP_BASE,
    "stamp_short": STAMP_SHORT,
    "lock": LOCK_PATH,
    "lock_sha256": LOCK_SHA256,
    "notion": NOTION,
    "comparison": (
        "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
    ),
    "open_observation_row": OPEN_ROW,
    "results": "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
    "labeler": "benchmarks/observation_dcp_overhead.py",
    "tests": "tests/performance/test_observation_dcp_overhead.py",
    "harness": "benchmarks/observation_host_evidence.py",
    "narrative": "docs/research/observation-host-evidence-2026-11-04.md",
    "live_host": LIVE_BASE_URL,
    "images": list(IMAGES),
    "image_order": "sglang_then_vllm",
    "run_id_prefix": RUN_PREFIX,
    "history_only": {
        "lr2_lock": "researchy/ac-lock-2026-10-30-lr2-obs-overhead.md",
        "lr2_clear_note": "researchy/clear-2026-10-31-pr116-lr2-obs-overhead.md",
        "lr2_harness": "benchmarks/observation_live_overhead.py",
        "lr2_narrative": "docs/research/observation-live-overhead-2026-10-30.md",
        "w4_3_lock": "researchy/ac-lock-2026-11-01-w4-3-obs-on-off-remeasure.md",
        "w4_3_harness": "benchmarks/observation_on_off_remeasure.py",
        "w4_3_narrative": "docs/research/observation-on-off-remeasure-2026-11-01.md",
        "joseph_formal_ac": (
            "researchy/formal-ac-2026-11-01-joseph-codex-no-host-requested.md"
        ),
        "rs9_lock": "researchy/ac-lock-2026-10-29-rs9-observation-dcp-overhead.md",
        "rs9_narrative": "docs/research/observation-dcp-overhead-2026-10-29.md",
        "soft_ok_124": "Soft-OK #124 local-only hygiene; not this Formal remasure",
    },
}
_PRIOR = {
    "lr2": "lr2_soft_ok_is_not_this_formal",
    "#116": "lr2_soft_ok_is_not_this_formal",
    "pr116": "lr2_soft_ok_is_not_this_formal",
    "obs_on_off_overhead": "lr2_soft_ok_is_not_this_formal",
    "blocked_on_host": "blocked_on_host_alone_is_not_formal_proof",
    "no_host_requested": "no_host_requested_is_not_formal_proof",
    "rs9": "rs9_soft_ok_is_not_this_card",
    "rs9_soft_ok": "rs9_soft_ok_is_not_this_card",
    "dcp_capability_and_overhead": "rs9_soft_ok_is_not_this_card",
    "#107": "rs9_soft_ok_is_not_this_card",
    "w4-3": "w4_3_is_not_this_card",
    "w4_3": "w4_3_is_not_this_card",
    "obs_on_off_remeasure": "w4_3_is_not_this_card",
}
_ZERO_MARKERS = (
    "零开销已验证",
    "已验证零开销",
    "overhead is zero",
    "zero overhead verified",
    "proves zero overhead",
)
_TEXT_FIELDS = ("conclusion", "note", "verdict")
_PROBE_KEYS = ("probed_at", "target", "probe_result")


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _host(base_url: str) -> str:
    return base_url.strip().rstrip("/")


def _shell() -> dict[str, Any]:
    return {
        "card": CARD,
        "clear": CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "acceptance": ACCEPTANCE,
        "formal_done": False,
        "formal_soft_ok": False,
        "overhead": None,
        "overhead_unit": None,
        "overhead_with_unit": None,
        "overhead_null_is_zero": False,
        "overhead_null_is_pass": False,
        "overhead_null_is_monitoring_pass": False,
        "zero_overhead": False,
        "monitoring_overhead_pass": False,
        "measured": False,
        "same_condition": False,
        "soft_ok_closes_formal": False,
        "blocked_on_host_closes_formal": False,
        "eng_allows_blocked_on_host_as_done": False,
        "eng_accepts_soft_ok_formal": False,
        "no_host_requested_is_host_unavailable": False,
        "no_host_requested_is_formal_soft_ok": False,
        "lr2_reused_as_formal": False,
        "w4_3_redone": False,
        "rs9_soft_ok_redone": False,
        "history_rewritten": False,
        "formula_changed": False,
        "live_observation_run": False,
        "image_verified": False,
        "new_run_id": None,
        "on_run_id": None,
        "off_run_id": None,
        "lr2_clear": LR2_CLEAR,
        "rs9_clear": RS9_CLEAR,
        "w4_3_clear": W43_CLEAR,
    }


def _reject(result: dict[str, Any], reason: str) -> dict[str, Any]:
    result.update(
        verdict="rejected",
        reason=reason,
        overhead=None,
        overhead_unit=None,
        overhead_with_unit=None,
        measured=False,
        formal_done=False,
        formal_soft_ok=False,
        zero_overhead=False,
        monitoring_overhead_pass=False,
        overhead_null_is_zero=False,
        overhead_null_is_pass=False,
        overhead_null_is_monitoring_pass=False,
    )
    return result


def required_host() -> dict[str, Any]:
    """Pointer at the xuanyuan Windows Docker host. Recording it does not probe."""
    return {
        "role": "required_not_measured",
        "kind": "windows_docker",
        "provider": "xuanyuan",
        "executed": False,
        "measured": False,
        "overhead": None,
        "formal_done": False,
        "base_url": LIVE_BASE_URL,
        "images": list(IMAGES),
        "image_order": "sglang_then_vllm",
        "run_id_prefix": RUN_PREFIX,
        "what": (
            "One same-condition Observation on/off overhead on Windows Docker "
            "xuanyuan, SGLang image then vLLM, with new run-cx116- ids. "
            "A probed miss records time, target URL, and probe result. "
            "no_host_requested is not that miss. null overhead is not zero."
        ),
    }


def _claims_zero(capture: Mapping[str, Any]) -> bool:
    if capture.get("zero_overhead") is True:
        return True
    blob = " ".join(str(capture.get(key) or "") for key in _TEXT_FIELDS).lower()
    return any(marker.lower() in blob for marker in _ZERO_MARKERS)


def _claims_pass(capture: Mapping[str, Any]) -> bool:
    return (
        capture.get("pass") is True
        or capture.get("monitoring_overhead_pass") is True
        or capture.get("monitoring_overhead_formal_pass") is True
    )


def _windows_docker(capture: Mapping[str, Any]) -> bool:
    host = capture.get("host")
    if host == "windows_docker":
        return True
    return isinstance(host, dict) and host.get("kind") == "windows_docker"


def _image_name(capture: Mapping[str, Any]) -> str | None:
    image = capture.get("image")
    if isinstance(image, str) and image in IMAGES:
        return image
    return None


def _run_problem(run_id: Any, eng_named: bool) -> str | None:
    if not isinstance(run_id, str) or not run_id.strip():
        return "cx116_run_id_required"
    run_id = run_id.strip()
    if run_id in PUBLISHED_RUN_IDS:
        return "published_run_is_not_this_formal"
    if run_id.startswith("run-w4-"):
        return "w4_3_run_is_not_this_card"
    if run_id.startswith(RUN_PREFIX) and len(run_id) > len(RUN_PREFIX):
        return None
    if eng_named and run_id.startswith("run-") and len(run_id) > len("run-"):
        return None
    return "cx116_run_id_required"


def _unit(capture: Mapping[str, Any]) -> tuple[str | None, str | None]:
    metric = capture.get("metric")
    inferred = None
    if isinstance(metric, str) and metric.endswith("_ms"):
        inferred = "ms"
    elif isinstance(metric, str) and metric.endswith("_s"):
        inferred = "s"
    given = capture.get("unit")
    if given is None:
        if inferred is None:
            return None, "unit_required"
        return inferred, None
    if not isinstance(given, str) or not given.strip():
        return None, "unit_required"
    given = given.strip()
    if inferred is not None and given != inferred:
        return None, "unit_disagrees"
    return given, None


def _probe_triple(record: Mapping[str, Any]) -> dict[str, str] | None:
    values = [record.get(key) for key in _PROBE_KEYS]
    if not all(isinstance(value, str) and value.strip() for value in values):
        return None
    probed_at, target, probe_result = (value.strip() for value in values)
    if not (target.startswith("http://") or target.startswith("https://")):
        return None
    return {"probed_at": probed_at, "target": target, "probe_result": probe_result}


def _has_pair(capture: Mapping[str, Any]) -> bool:
    return isinstance(capture.get("on"), Mapping) and isinstance(capture.get("off"), Mapping)


class UrllibTransport:
    """Direct HTTP. No proxy, so a Tailscale address is not sent elsewhere."""

    def __init__(self, *, timeout: float = PROBE_TIMEOUT_S):
        self.timeout = timeout
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def open(self, url: str) -> dict[str, Any]:
        request = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                status = int(getattr(response, "status", 200))
                response.read(256)
                return {"status": status, "error": None}
        except urllib.error.HTTPError as exc:
            return {"status": int(exc.code), "error": None}
        except (OSError, urllib.error.URLError, TimeoutError) as exc:
            reason = getattr(exc, "reason", None)
            if reason is None or isinstance(reason, str):
                detail = str(reason if reason is not None else exc)
            else:
                detail = type(reason).__name__ if not str(reason) else str(reason)
            return {"status": None, "error": f"{type(exc).__name__}: {detail}"[:200]}


def probe_host(
    base_url: str | None = None,
    *,
    transport: Any = None,
    clock: Callable[[], str] | None = None,
) -> dict[str, Any]:
    """Probe one models URL. Never starts an Observation run."""
    service: dict[str, Any] = {
        "mode": "unconfigured",
        "reason": "no_host_requested",
        "probed": False,
        "probed_at": None,
        "target": None,
        "probe_result": None,
        "label": BLOCKED,
        "formal_done": False,
        "formal_soft_ok": False,
        "overhead": None,
        "new_run_id": None,
        "live_observation_run": False,
        "endpoint": None,
        "host_unavailable": False,
    }
    if base_url is None or not str(base_url).strip():
        return service
    target = _host(base_url) + "/v1/models"
    probed_at = (clock or _now)()
    client = transport if transport is not None else UrllibTransport()
    try:
        opened = client.open(target)
    except urllib.error.HTTPError as exc:
        opened = {"status": int(exc.code), "error": None}
    except (OSError, urllib.error.URLError, TimeoutError) as exc:
        opened = {"status": None, "error": f"{type(exc).__name__}: {exc}"[:200]}
    if not isinstance(opened, Mapping):
        opened = {"status": None, "error": "probe_failed"}
    status = opened.get("status")
    error = opened.get("error")
    if error or status is None:
        probe_result = error if isinstance(error, str) and error.strip() else "probe_failed"
        reason = "host_unavailable"
        mode = BLOCKED
    elif status != 200:
        probe_result = f"http_{status}"
        reason = "service_down"
        mode = BLOCKED
    else:
        probe_result = "http_200"
        reason = "live_contrast_not_executed"
        mode = "service_up"
    service.update(
        mode=mode,
        reason=reason,
        probed=True,
        probed_at=probed_at,
        target=target,
        probe_result=probe_result,
        label=BLOCKED if reason != "live_contrast_not_executed" else reason,
        endpoint=_host(base_url),
        host_unavailable=reason == "host_unavailable",
    )
    return service


def assess_capture(capture: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Accept one live pair or an honest residual. Refuse reused Soft-OK proof."""
    if capture is None:
        return None
    result = _shell()
    if not isinstance(capture, Mapping):
        return _reject(result, "capture_not_object")
    source = capture.get("source")
    if source in _PRIOR:
        return _reject(result, _PRIOR[source])
    if capture.get("formal_done") is True:
        return _reject(result, "formal_done_refused")
    null_overhead = capture.get("overhead") is None
    if null_overhead and (_claims_zero(capture) or _claims_pass(capture)):
        return _reject(result, "null_overhead_is_not_zero")
    if _claims_zero(capture):
        return _reject(result, "zero_overhead_claim")
    if _claims_pass(capture):
        return _reject(result, "monitoring_overhead_pass_refused")
    reason = capture.get("reason")
    marks_unavailable = capture.get("host_unavailable") is True or reason == "host_unavailable"
    if reason == "no_host_requested" and marks_unavailable:
        return _reject(result, "no_host_requested_is_not_host_unavailable")
    if source == "no_host_requested" or (
        reason == "no_host_requested" and not _has_pair(capture)
    ):
        return _reject(result, "no_host_requested_is_not_formal_proof")
    if capture.get("eng_accepts_soft_ok_formal") is True and not _has_pair(capture):
        return _reject(result, "eng_accept_does_not_close_formal")
    if (source == "host_unavailable" or reason == "host_unavailable") and not _has_pair(capture):
        triple = _probe_triple(capture)
        if triple is None:
            return _reject(result, "host_unavailable_requires_probe")
        result.update(verdict="probed_blocked", reason="host_unavailable", host_unavailable=triple)
        return result
    if capture.get("not_reproduced") is True:
        if source != "live":
            return _reject(result, "not_reproduced_requires_live_provenance")
        if capture.get("overhead") not in (None,):
            return _reject(result, "not_reproduced_has_no_overhead_number")
        problem = _run_problem(capture.get("run_id"), capture.get("eng_named") is True)
        if problem is not None:
            return _reject(result, problem)
        if not _windows_docker(capture):
            return _reject(result, "host_not_windows_docker")
        if _image_name(capture) is None:
            return _reject(result, "image_not_xuanyuan")
        result.update(
            verdict="not_reproduced",
            reason="not_reproduced",
            new_run_id=str(capture.get("run_id")).strip(),
        )
        return result
    if source != "live":
        return _reject(result, "source_is_not_live")
    if not _windows_docker(capture):
        return _reject(result, "host_not_windows_docker")
    image = _image_name(capture)
    if image is None:
        return _reject(result, "image_not_xuanyuan")
    eng_named = capture.get("eng_named") is True
    on = capture.get("on")
    off = capture.get("off")
    if not isinstance(on, Mapping) or not isinstance(off, Mapping):
        return _reject(result, "on_off_not_toggled")
    for side in (on, off):
        problem = _run_problem(side.get("run_id"), eng_named)
        if problem is not None:
            return _reject(result, problem)
    unit, unit_problem = _unit(capture)
    if unit_problem is not None:
        return _reject(result, unit_problem)
    live = record_live_overhead(capture)
    if live.get("verdict") != "measured_same_condition":
        return _reject(result, str(live.get("reason") or "rejected"))
    overhead = live.get("overhead")
    result.update(
        verdict="measured_same_condition",
        reason="live_overhead_recorded",
        measured=True,
        same_condition=live.get("same_condition") is True,
        overhead=overhead,
        overhead_unit=unit,
        overhead_with_unit=f"{overhead} {unit}",
        on_run_id=live.get("on_run_id"),
        off_run_id=live.get("off_run_id"),
        metric=live.get("metric"),
        image=image,
        host="windows_docker",
        formal_done=False,
        zero_overhead=False,
        monitoring_overhead_pass=False,
    )
    return result


def _host_unavailable_block(
    service: Mapping[str, Any],
    live: Mapping[str, Any] | None,
) -> dict[str, str] | None:
    if service.get("reason") == "host_unavailable":
        return _probe_triple(service)
    if live and live.get("verdict") == "probed_blocked":
        triple = live.get("host_unavailable")
        if isinstance(triple, Mapping):
            return _probe_triple(triple)
    return None


def _outcome(service: Mapping[str, Any], live: Mapping[str, Any] | None) -> tuple[str, str]:
    if live is None:
        reason = str(service.get("reason"))
        if reason == "live_contrast_not_executed":
            return reason, reason
        return BLOCKED, reason
    verdict = live.get("verdict")
    if verdict == "rejected":
        return "rejected", str(live.get("reason"))
    if verdict == "measured_same_condition":
        return "live_overhead_recorded", "live_overhead_recorded"
    if verdict == "not_reproduced":
        return "not_reproduced", "not_reproduced"
    if verdict == "probed_blocked":
        return BLOCKED, "host_unavailable"
    reason = str(service.get("reason"))
    if reason == "live_contrast_not_executed":
        return reason, reason
    return BLOCKED, reason


def build_report(
    text: str,
    *,
    base_url: str | None = None,
    transport: Any = None,
    clock: Callable[[], str] | None = None,
    capture: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Cite the open Observation row. A capture does not rewrite that row."""
    present = OPEN_ROW in text and OPEN_EVIDENCE in text and OPEN_MISSING in text
    service = probe_host(base_url, transport=transport, clock=clock)
    live = assess_capture(capture)
    outcome, reason = _outcome(service, live)
    recorded = outcome == "live_overhead_recorded"
    unavailable = None if recorded else _host_unavailable_block(service, live)
    overhead = live.get("overhead") if recorded and live else None
    unit = live.get("overhead_unit") if recorded and live else None
    return {
        **_shell(),
        "outcome": outcome,
        "reason": reason,
        "soft_ok": outcome not in {"live_overhead_recorded", "rejected"},
        "soft_ok_label": BLOCKED if outcome == BLOCKED else None,
        "overhead": overhead,
        "overhead_unit": unit,
        "overhead_with_unit": f"{overhead} {unit}" if recorded else None,
        "measured": recorded,
        "same_condition": bool(live and live.get("same_condition")) and recorded,
        "host_evidence": "measured_overhead" if recorded else (
            "probed_host_unavailable" if unavailable else "unconfigured"
            if reason == "no_host_requested" else reason
        ),
        "gap_row_present": present,
        "dig_hold": True,
        "squash_hold": True,
        "scope": CARD,
        "excluded": [
            "dig",
            "homepage",
            "weekly",
            "MATRIX Formal",
            "Wave-3 Formal reopen",
            "W4-3 redo",
            "RS-9 redo",
            "LR-2 Formal reopen",
        ],
        "local_only": {
            "agentx_harness": "third_party/agentx-harness/",
            "qa_packs": "/qa/",
            "researchy_notes": "researchy/",
            "pushed": False,
        },
        "live_base_url": LIVE_BASE_URL,
        "base_url": None if not (base_url and str(base_url).strip()) else _host(str(base_url)),
        "required_host": required_host(),
        "service": service,
        "host_unavailable": unavailable,
        "live": live,
        "on_run_id": live.get("on_run_id") if recorded and live else None,
        "off_run_id": live.get("off_run_id") if recorded and live else None,
        "new_run_id": live.get("new_run_id") if live and outcome == "not_reproduced" else None,
        "citations": CITATIONS,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Codex #116 Obs host-evidence honesty")
    parser.add_argument("--comparison", type=Path, default=DEFAULT_COMPARISON)
    parser.add_argument("--base-url", default=LIVE_BASE_URL)
    parser.add_argument("--capture", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument(
        "--no-probe",
        action="store_true",
        help="Leave the host unconfigured. Do not start an Observation run either way.",
    )
    args = parser.parse_args(argv)
    capture = None
    if args.capture is not None:
        capture = json.loads(args.capture.read_text(encoding="utf-8"))
        if not isinstance(capture, dict):
            raise SystemExit("capture JSON must be an object")
    report = build_report(
        args.comparison.read_text(encoding="utf-8"),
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
        "formal_soft_ok": report["formal_soft_ok"],
        "overhead": report["overhead"],
        "overhead_unit": report["overhead_unit"],
        "overhead_null_is_zero": report["overhead_null_is_zero"],
        "overhead_null_is_pass": report["overhead_null_is_pass"],
        "host_unavailable": report["host_unavailable"],
        "service_reason": report["service"].get("reason"),
        "squash_hold": report["squash_hold"],
    }
    if args.output is None:
        print(payload, end="")
    else:
        args.output.write_text(payload, encoding="utf-8")
        print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
