"""Record a Wave-4 Observation on/off remeasure with server metrics on.

LR-2 (`obs_on_off_overhead`) and RS-9 Soft-OK stay as they are. This module
reuses the LR-2 same-condition on-minus-off check and adds the Wave-4 gates:
metrics on, the xuanyuan image prefix, and new Wave-4 run ids.

It probes `GET /v1/models` and `GET /metrics`. It does not start an
Observation run. An open metrics port is not a measured overhead. A supplied
pair is that pair's on-minus-off number. `formal_done` stays false: Soft-OK
`blocked_on_host` does not close Formal W4-3, and dual-green is outside this
repository.
"""

from __future__ import annotations

import argparse
import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Mapping

from benchmarks.observation_dcp_overhead import CLEAR as RS9_CLEAR
from benchmarks.observation_live_overhead import CLEAR as LR2_CLEAR
from benchmarks.observation_live_overhead import PUBLISHED_RUN_IDS, record_live_overhead


TIP = "8d511c8c5304fcc7543f3a3420bcb76a463c0aa6"
FORMAL_STAMP_TIP = "0f3df1030814ebb73d1fb91023fa666712b03531"
TIP_MOVE = "docs-only #111+#113"
CARD = "W4-3"
WAVE = "W4-3"
CLEAR = "obs_on_off_remeasure"
CLEAR_MEANS = (
    "live same-condition Observation on/off remeasure with metrics on "
    "(new Wave-4 run ids), or honest blocked_on_host with formal_done false"
)
CLEAR_DOES_NOT_MEAN = (
    "Soft-OK blocked_on_host closes Formal; overhead is zero; "
    "redo of LR-2 or RS-9; docs #111/#113 creep"
)
ACCEPTANCE = "not_yet_accepted"
BLOCKED = "blocked_on_host"
LIVE_BASE_URL = "http://100.113.93.11:30000"
IMAGE_PREFIX = "f832b5c39559"
PRIOR_IMAGE_PREFIX = "06e4f2ed21af"
IMAGE_REPO = "docker.xuanyuan.run/lmsysorg/sglang:latest"
CONTAINER = "perf-validation-sglang"
EXPECTED_MODEL = "Qwen3.5-4B"
EXPECTED_OWNED_BY = "sglang"
PROBE_TIMEOUT_S = 5
RUN_PREFIX = "run-w4-"
NOT_CLOSED_BY = ("LR-2", "RS-9")
OPEN_ROW = "Observation 深度与开销"
GAP = (
    "Wave-4 live same-condition Observation on/off remeasure with metrics on, beyond LR-2 and RS-9"
)
REPO = Path(__file__).resolve().parents[1]
DEFAULT_COMPARISON = (
    REPO / "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
)
CITATIONS = {
    "tip": TIP,
    "formal_stamp_tip": FORMAL_STAMP_TIP,
    "tip_move": TIP_MOVE,
    "lock": "researchy/ac-lock-2026-11-01-w4-3-obs-on-off-remeasure.md",
    "notion": "https://app.notion.com/p/40a91aaf20ca81e187d1e3569044bdbf",
    "comparison": (
        "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
    ),
    "open_observation_row": OPEN_ROW,
    "results": "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
    "map": "researchy/real-serving-open-issues-map-2026-10-28.md",
    "observation": "docs/observation.md",
    "lr2_lock": "researchy/ac-lock-2026-10-30-lr2-obs-overhead.md",
    "lr2_harness": "benchmarks/observation_live_overhead.py",
    "lr2_narrative": "docs/research/observation-live-overhead-2026-10-30.md",
    "rs9_lock": "researchy/ac-lock-2026-10-29-rs9-observation-dcp-overhead.md",
    "rs9_labeler": "benchmarks/observation_dcp_overhead.py",
    "rs9_narrative": "docs/research/observation-dcp-overhead-2026-10-29.md",
    "narrative": "docs/research/observation-on-off-remeasure-2026-11-01.md",
    "live_host": LIVE_BASE_URL,
    "models_path": "/v1/models",
    "metrics_path": "/metrics",
    "configured_image_repo": IMAGE_REPO,
    "configured_image_prefix": IMAGE_PREFIX,
    "prior_image_prefix": PRIOR_IMAGE_PREFIX,
    "configured_container": CONTAINER,
    "configured_model": EXPECTED_MODEL,
    "configured_owned_by": EXPECTED_OWNED_BY,
}
_REDO = {
    "lr2": "lr2_is_not_wave4_remeasure",
    "obs_on_off_overhead": "lr2_is_not_wave4_remeasure",
    "rs9": "rs9_soft_ok_is_not_wave4_remeasure",
    "rs9_soft_ok": "rs9_soft_ok_is_not_wave4_remeasure",
    "estimate": "estimate_is_not_measured",
    "published_link": "link_up_is_not_overhead",
    "link_up": "link_up_is_not_overhead",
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


def _shell() -> dict[str, Any]:
    return {
        "card": CARD,
        "clear": CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "acceptance": ACCEPTANCE,
        "formal_done": False,
        "overhead": None,
        "zero_overhead": False,
        "metrics_on": False,
        "lr2_redone": False,
        "rs9_soft_ok_redone": False,
        "formula_changed": False,
        "history_rewritten": False,
        "measured": False,
        "same_condition": False,
        "capture_recorded": False,
        "live_observation_run": False,
        "image_verified": False,
        "soft_ok_closes_formal": False,
        "blocked_on_host_closes_formal": False,
        "not_closed_by": list(NOT_CLOSED_BY),
        "lr2_clear": LR2_CLEAR,
        "rs9_clear": RS9_CLEAR,
    }


def _reject(result: dict[str, Any], reason: str) -> dict[str, Any]:
    result.update(
        verdict="rejected",
        reason=reason,
        overhead=None,
        measured=False,
        formal_done=False,
        zero_overhead=False,
        metrics_on=False,
    )
    return result


def required_host() -> dict[str, Any]:
    """Pointer at the metrics-on host. Recording it does not run the pair."""
    return {
        "role": "required_not_measured",
        "kind": "windows_docker_xuanyuan_sglang_metrics_on",
        "executed": False,
        "measured": False,
        "overhead": None,
        "formal_done": False,
        "base_url": LIVE_BASE_URL,
        "image_repo": IMAGE_REPO,
        "image_prefix": IMAGE_PREFIX,
        "prior_image_prefix": PRIOR_IMAGE_PREFIX,
        "container": CONTAINER,
        "model": EXPECTED_MODEL,
        "owned_by": EXPECTED_OWNED_BY,
        "metrics": "on",
        "what": (
            "One same-condition pair on this host: Observation on and off, "
            "server metrics enabled, shared workload, model, engine, and "
            "concurrency, with new Wave-4 run ids. LR-2 and RS-9 are not this "
            "remeasure. An open /metrics port does not start the pair."
        ),
    }


def _host(url: str) -> str:
    return url.strip().rstrip("/")


def _wave4_run_id(side: Mapping[str, Any]) -> str | None:
    run_id = side.get("run_id")
    if not isinstance(run_id, str):
        return None
    text = run_id.strip()
    if not text.startswith(RUN_PREFIX) or text == RUN_PREFIX:
        return None
    if text in PUBLISHED_RUN_IDS:
        return None
    return text


def record_remeasure(capture: Mapping[str, Any] | None) -> dict[str, Any]:
    """Expose one metrics-on on-minus-off number, or reject a non-Wave-4 claim."""
    result = _shell()
    if not isinstance(capture, Mapping) or not capture:
        result.update(verdict="unobserved", reason="no_live_capture")
        return result
    if capture.get("formal_done") is True:
        return _reject(result, "formal_done_refused")
    source = capture.get("source")
    if source in _REDO:
        return _reject(result, _REDO[source])
    if source != "live":
        return _reject(result, "source_is_not_live")
    image_id = capture.get("image_id")
    if not isinstance(image_id, str) or not image_id.strip():
        return _reject(result, "image_id_required")
    image_id = image_id.strip()
    if PRIOR_IMAGE_PREFIX in image_id:
        return _reject(result, "prior_image_is_not_wave4")
    if IMAGE_PREFIX not in image_id:
        return _reject(result, "image_prefix_mismatch")
    if capture.get("metrics_enabled") is not True:
        return _reject(result, "metrics_off_is_not_remeasure")
    if capture.get("model") != EXPECTED_MODEL or capture.get("engine") != EXPECTED_OWNED_BY:
        return _reject(result, "model_mismatch")
    base_url = capture.get("base_url")
    if base_url is not None and (not isinstance(base_url, str) or _host(base_url) != LIVE_BASE_URL):
        return _reject(result, "host_mismatch")
    container = capture.get("container")
    if container is not None and container != CONTAINER:
        return _reject(result, "container_mismatch")
    on = capture.get("on")
    off = capture.get("off")
    if not isinstance(on, Mapping) or not isinstance(off, Mapping):
        return _reject(result, "on_off_not_toggled")
    for side in (on, off):
        if side.get("metrics") != "on":
            return _reject(result, "metrics_off_is_not_remeasure")
        if _wave4_run_id(side) is None:
            published = side.get("run_id")
            if isinstance(published, str) and published.strip() in PUBLISHED_RUN_IDS:
                return _reject(result, "published_run_is_not_live")
            return _reject(result, "wave4_run_id_required")
    live = record_live_overhead(capture)
    if live.get("verdict") != "measured_same_condition":
        return _reject(result, str(live.get("reason") or "rejected"))
    on_id = _wave4_run_id(on)
    off_id = _wave4_run_id(off)
    result.update(
        verdict="live_remeasure_recorded",
        capture_recorded=True,
        measured=True,
        same_condition=True,
        metrics_on=True,
        measurement_source="live_sides",
        overhead=live.get("overhead"),
        on_value=live.get("on_value"),
        off_value=live.get("off_value"),
        metric=live.get("metric"),
        on_run_id=on_id,
        off_run_id=off_id,
        condition_id=capture.get("condition_id"),
        image_id=image_id,
        image_prefix_matches=True,
        image_verified=False,
        base_url=LIVE_BASE_URL,
        model=EXPECTED_MODEL,
        formal_done=False,
        zero_overhead=False,
        lr2_redone=False,
        rs9_soft_ok_redone=False,
        live_observation_run=False,
    )
    return result


def _service(base_url: str | None) -> dict[str, Any]:
    return {
        "soft_ok": True,
        "soft_ok_closes_formal": False,
        "blocked_on_host_closes_formal": False,
        "clear": CLEAR,
        "acceptance": ACCEPTANCE,
        "formal_done": False,
        "label": BLOCKED,
        "overhead": None,
        "new_run_id": None,
        "on_run_id": None,
        "off_run_id": None,
        "live_observation_run": False,
        "zero_overhead": False,
        "metrics_on": False,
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


def attempt_probe(
    base_url: str | None = None,
    *,
    transport: Any = None,
) -> dict[str, Any]:
    """Probe models and metrics. Never starts an Observation run."""
    service = _service(base_url)
    if not base_url:
        service.update(mode=BLOCKED, reason="no_host_requested")
        return {"service": service, "live": None}
    client = transport if transport is not None else UrllibTransport()
    models = _call(client.models, base_url)
    service["models_http_status"] = models.get("status")
    if models.get("error") or models.get("status") is None:
        service.update(mode=BLOCKED, reason="host_unavailable", error=models.get("error"))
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
        )
        return {"service": service, "live": None}
    nbytes = metrics.get("nbytes")
    if metrics.get("status") != 200 or not isinstance(nbytes, int) or nbytes <= 0:
        service.update(mode=BLOCKED, reason="metrics_off")
        return {"service": service, "live": None}
    service.update(
        mode="metrics_on",
        reason="live_contrast_not_executed",
        metrics_on=True,
        metrics_nbytes=nbytes,
        model=EXPECTED_MODEL,
    )
    return {"service": service, "live": None}


def _outcome(service: Mapping[str, Any], live: Mapping[str, Any] | None) -> str:
    verdict = live.get("verdict") if live else None
    if verdict == "live_remeasure_recorded":
        return "live_remeasure_recorded"
    if verdict == "rejected":
        return "rejected"
    reason = service.get("reason")
    if reason == "live_contrast_not_executed":
        return "live_contrast_not_executed"
    if reason in _HOST_BLOCK or verdict in {None, "unobserved"}:
        return BLOCKED
    return BLOCKED


def build_report(
    text: str,
    *,
    base_url: str | None = None,
    transport: Any = None,
    capture: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Cite the open Observation row. A capture does not close Formal W4-3."""
    present = OPEN_ROW in text
    probe = attempt_probe(base_url, transport=transport)
    live = record_remeasure(capture) if capture else None
    service = probe["service"]
    recorded = bool(live and live.get("verdict") == "live_remeasure_recorded")
    return {
        "card": CARD,
        "wave": WAVE,
        "tip": TIP,
        "formal_stamp_tip": FORMAL_STAMP_TIP,
        "tip_move": TIP_MOVE,
        "clear": CLEAR,
        "clear_means": CLEAR_MEANS,
        "clear_does_not_mean": CLEAR_DOES_NOT_MEAN,
        "outcome": _outcome(service, live),
        "acceptance": ACCEPTANCE,
        "formal_done": False,
        "soft_ok": not recorded,
        "soft_ok_label": BLOCKED if not recorded else None,
        "soft_ok_closes_formal": False,
        "blocked_on_host_closes_formal": False,
        "eng_allows_blocked_on_host_as_done": False,
        "overhead": live.get("overhead") if recorded else None,
        "zero_overhead": False,
        "metrics_on": bool(service.get("metrics_on") or (live and live.get("metrics_on"))),
        "lr2_redone": False,
        "rs9_soft_ok_redone": False,
        "lr2_clear": LR2_CLEAR,
        "rs9_clear": RS9_CLEAR,
        "history_rewritten": False,
        "formula_changed": False,
        "live_observation_run": False,
        "image_verified": False,
        "dig_hold": True,
        "scope": "W4-3",
        "excluded": [
            "W4-1",
            "W4-2",
            "W4-4",
            "dig",
            "homepage",
            "#111",
            "#113",
            "LR-2 redo",
            "RS-9 redo",
        ],
        "gap": GAP,
        "gap_row_present": present,
        "not_closed_by": list(NOT_CLOSED_BY),
        "live_base_url": LIVE_BASE_URL,
        "base_url": base_url,
        "configured_image_prefix": IMAGE_PREFIX,
        "configured_image_repo": IMAGE_REPO,
        "prior_image_prefix": PRIOR_IMAGE_PREFIX,
        "required_host": required_host(),
        "service": service,
        "live": live,
        "on_run_id": live.get("on_run_id") if recorded else None,
        "off_run_id": live.get("off_run_id") if recorded else None,
        "citations": CITATIONS,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="W4-3 Observation on/off remeasure with metrics on"
    )
    parser.add_argument("--comparison", type=Path, default=DEFAULT_COMPARISON)
    parser.add_argument("--base-url", default=LIVE_BASE_URL)
    parser.add_argument("--capture", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument(
        "--no-probe",
        action="store_true",
        help="Skip the host probe. Do not start an Observation run either way.",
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
        "acceptance": report["acceptance"],
        "formal_done": report["formal_done"],
        "soft_ok": report["soft_ok"],
        "soft_ok_closes_formal": report["soft_ok_closes_formal"],
        "overhead": report["overhead"],
        "zero_overhead": report["zero_overhead"],
        "metrics_on": report["metrics_on"],
        "live_observation_run": report["live_observation_run"],
        "base_url": report["base_url"],
        "service": report["service"].get("reason"),
        "dig_hold": report["dig_hold"],
    }
    if args.output is None:
        print(payload, end="")
    else:
        args.output.write_text(payload, encoding="utf-8")
        print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
