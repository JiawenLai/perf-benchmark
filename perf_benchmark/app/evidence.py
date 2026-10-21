"""Body-free experiment conditions and external EvalScope association."""
import json
import math
import os
import re
import socket
import subprocess
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import yaml


from perf_benchmark.core.profiles import GENERATION_KEYS
from perf_benchmark.core.validation import positive_int
from perf_benchmark.pipeline.preparation.tool_content import dataset_mode

_DECLARED = ("deployment", "cache", "quantization", "template", "server_version", "launch_args")
_LEAK = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|[a-z][a-z0-9+.-]*://[^\s/@]+:[^\s/@]+@"
    r"|\bbearer\s+\S+"
    r"|\bauthorization\b"
    r"|\bsk-[A-Za-z0-9_-]{8,}\b",
    re.IGNORECASE,
)
_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def fingerprint_condition(fingerprints) -> dict:
    """One prepared profile fingerprint string, or an explicit unknown."""
    unique = sorted({item for item in fingerprints if isinstance(item, str) and item})
    if len(unique) == 1:
        return {"value": unique[0], "status": "observed"}
    if len(unique) > 1:
        return {"value": None, "status": "unknown", "reason": "conflicting_tokenizer_fingerprints"}
    return {"value": None, "status": "unknown", "reason": "tokenizer_fingerprint_not_observed"}


def _leaks(value) -> bool:
    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=False)
        except TypeError:
            return False
    return _LEAK.search(text) is not None


def _tool_root() -> Path:
    start = Path(__file__).resolve()
    found = next((parent for parent in start.parents if (parent / ".git").exists()), None)
    if found is not None:
        return found
    return start.parents[min(2, len(start.parents) - 1)]


def _tool_git_sha() -> dict:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=_tool_root(),
            capture_output=True,
            text=True,
            timeout=5,
            stdin=subprocess.DEVNULL,
            check=False,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except FileNotFoundError:
        return {"value": None, "status": "unknown", "reason": "git_not_installed"}
    except (OSError, subprocess.TimeoutExpired):
        return {"value": None, "status": "unknown", "reason": "git_rev_parse_failed"}
    long = completed.stdout.strip().lower()
    if completed.returncode != 0 or _SHA.fullmatch(long) is None:
        return {"value": None, "status": "unknown", "reason": "git_rev_parse_failed"}
    return {"value": {"short": long[:12], "long": long}, "status": "observed"}


def _hostname() -> dict:
    try:
        value = socket.gethostname()
    except OSError:
        return {"value": None, "status": "unknown", "reason": "hostname_unavailable"}
    if not isinstance(value, str) or not value.strip():
        return {"value": None, "status": "unknown", "reason": "hostname_unavailable"}
    return {"value": value, "status": "observed"}


def _tokenizer_version(config, base_dir: Path | None) -> dict:
    unknown = {"value": None, "status": "unknown", "reason": "tokenizer_version_not_observed"}
    settings = config.get("pipeline", {}).get("normalization", {}).get("settings", {})
    path = settings.get("tokenizer_path") if isinstance(settings, dict) else None
    if not isinstance(path, str) or not path:
        return unknown
    try:
        from perf_benchmark.core.tokenization import resolve_tokenizer_path

        root = resolve_tokenizer_path(path, base_dir=base_dir or Path("."))
        payload = json.loads((root / "tokenizer_config.json").read_text())
    except (OSError, ValueError, json.JSONDecodeError, TypeError):
        return unknown
    name = payload.get("tokenizer_class") if isinstance(payload, dict) else None
    if not isinstance(name, str) or not name or len(name) > 200 or _leaks(name):
        return unknown
    return {"value": name, "status": "observed"}


def _generation(settings):
    result = {key: value for key, value in settings.get("extra_body", {}).items()
              if key in GENERATION_KEYS}
    if "max_tokens" in settings:
        result["max_tokens"] = settings["max_tokens"]
    return result


def _location(value):
    if isinstance(value, list):
        return [_location(item) for item in value]
    if isinstance(value, dict):
        return {key: _location(item) for key, item in value.items()}
    if isinstance(value, str) and "://" in value:
        parsed = urlsplit(value)
        host = parsed.hostname or ""
        if ":" in host:
            host = "[" + host + "]"
        return urlunsplit((parsed.scheme, host + (":" + str(parsed.port) if parsed.port else ""), parsed.path, "", ""))
    return value


def conditions(config, declarations, base_dir: Path | None = None):
    if set(declarations) - set(_DECLARED) - {"gpu_count"}:
        raise ValueError(
            "conditions supports deployment, cache, quantization, template, "
            "server_version, launch_args and gpu_count identifiers")
    rows = {}
    def add(key, value, status="observed"):
        rows[key] = {"value": value, "status": "unknown" if value is None else status}
    pipeline = config["pipeline"]
    for stage, keys in {
        "loader": {"dataset", "data_files", "split", "revision", "name"},
        "normalization": {"source", "variant", "mode", "tokenizer_path", "max_context_tokens", "root_interval_s", "block_size"},
        "selector": {"limit", "max_graphs", "max_sessions", "min_input_tokens", "max_input_tokens", "min_output_tokens", "max_output_tokens", "sort_by"},
    }.items():
        binding = pipeline.get(stage, {})
        add(stage + ".plugin", binding.get("plugin"))
        settings = binding.get("settings", {})
        add(stage + ".settings", {k: _location(settings[k]) for k in keys if k in settings})
        if any(_location(settings[k]) != settings[k] for k in keys if k in settings):
            add(stage + ".source_parameters", None)
        # Unknown settings prevent an incomplete whitelist from claiming equivalence.
        add(stage + ".unverified_fields", sorted(set(settings) - keys), "declared")
    executor = pipeline.get("executor", {})
    settings = executor.get("settings", {})
    add("protocol", executor.get("plugin"))
    add("model", settings.get("model"))
    add("seed", config.get("seed", 0))
    add("generation", _generation(settings))
    add("stream", settings.get("stream"))
    scheduler = pipeline.get("scheduler", {})
    add("scheduler.plugin", scheduler.get("plugin"))
    scheduling = scheduler.get("settings", {})
    # Input-independent load controls are compared explicitly; arbitrary request bodies stay out.
    load_keys = {"max_concurrency", "max_active_sessions", "request_rate", "session_rate", "max_pending_requests",
                 "max_pending_sessions", "stop", "on_exhausted", "arrival_distribution", "arrival_gamma_shape",
                 "arrival_ramp", "prefetch", "repetitions", "validity", "time_scale"}
    add("load", {k: scheduling[k] for k in load_keys if k in scheduling})
    add("scheduler.unverified_fields", sorted(set(scheduling) - load_keys - {"sweep"}), "declared")
    sweep = scheduling.get("sweep", {})
    add("sweep", {k: sweep[k] for k in (
        "axis", "values", "search", "slo", "validity", "kind", "sweep_size", "strategy_type", "rampup_duration",
        "nextn", "acceptance_rate", "speculative_acceptance_proxy",
    ) if k in sweep})
    for key in _DECLARED:
        value = declarations.get(key)
        if value is not None and (not isinstance(value, str) or not value):
            raise ValueError(f"{key} must be a nonempty condition identifier")
        add(key, value, "declared")
    if "gpu_count" in declarations:
        add("gpu_count", positive_int(declarations["gpu_count"], "gpu_count"), "declared")
    rows["tokenizer_fingerprint"] = fingerprint_condition(())
    rows["tokenizer_version"] = _tokenizer_version(config, base_dir)
    rows["tool_git_sha"] = _tool_git_sha()
    rows["hostname"] = _hostname()
    if dataset_mode(config) == "text":
        add("tool_content", "text")
    source = {"status": "unknown", "value": None}
    if base_dir is not None and pipeline.get("loader", {}).get("plugin") == "hf-datasets":
        from perf_benchmark.plugins.loader.hf_datasets import source_identity
        source = source_identity(pipeline["loader"].get("settings", {}), base_dir)
    rows["source_identity"] = source
    for key, row in list(rows.items()):
        if isinstance(row, dict) and _leaks(row.get("value")):
            rows[key] = {"value": None, "status": "unknown", "reason": "secret_redacted"}
    return {"conditions": rows, "source_content":
            "已核实固定来源身份" if source["status"] == "observed" else "原始数据内容一致性未验证"}


def apply_gpu_count(config):
    """Copy application.conditions.gpu_count into standard metrics settings.

    The metrics plugin reads only this copied integer. CUDA_VISIBLE_DEVICES is
    never consulted. Absent gpu_count leaves metrics settings unchanged.
    """
    declarations = (config.get("application") or {}).get("conditions") or {}
    if "gpu_count" not in declarations:
        return config
    gpu = positive_int(declarations["gpu_count"], "gpu_count")
    metrics = config.get("pipeline", {}).get("metrics")
    if not isinstance(metrics, dict):
        raise ValueError("application.conditions.gpu_count requires pipeline.metrics")
    settings = metrics.setdefault("settings", {})
    if not isinstance(settings, dict):
        raise ValueError("metrics settings must be an object")
    current = settings.get("gpu_count")
    if current is not None and current != gpu:
        raise ValueError("metrics.settings.gpu_count conflicts with application.conditions.gpu_count")
    settings["gpu_count"] = gpu
    return config


def quality(settings, config, base) -> dict:
    anonymous_trace = config["pipeline"]["normalization"]["plugin"] in {
        "agentx", "qwen-bailian", "mooncake", "burstgpt", "azure-2024", "servegen"}
    if not settings:
        return {"status": "not_applicable" if anonymous_trace else "unverified",
                "reason": "anonymous_trace" if anonymous_trace else "quality_not_imported"}
    if set(settings) - {"report", "config", "tool_version", "metric", "threshold", "direction", "template_id", "samples"}:
        raise ValueError("unknown EvalScope association setting")
    for key in ("report", "config", "tool_version", "metric", "threshold"):
        if key not in settings:
            raise ValueError(f"EvalScope {key} is required")
    report_path = (base / settings["report"]).resolve(strict=True)
    config_path = (base / settings["config"]).resolve(strict=True)
    report = json.loads(report_path.read_text())
    evaluated = yaml.safe_load(config_path.read_text())
    matches = [m for m in report.get("metrics", []) if m.get("name") == settings["metric"]]
    if len(matches) != 1:
        raise ValueError("EvalScope selected metric must match exactly once")
    score, threshold = matches[0].get("score"), settings["threshold"]
    if any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) for x in (score, threshold)):
        raise ValueError("quality score and threshold must be finite numbers")
    direction = settings.get("direction", "higher")
    if direction not in {"higher", "lower"}:
        raise ValueError("quality direction must be higher or lower")
    executor = config["pipeline"]["executor"]["settings"]
    identity = config.get("application", {}).get("conditions", {})
    expected = {"model": executor.get("model"), "quantization": identity.get("quantization"),
                "template": identity.get("template"), "generation": _generation(executor)}
    actual = {"model": evaluated.get("model"), "quantization": evaluated.get("model_args", {}).get("quantization"),
              "template": settings.get("template_id"), "generation": {k: v for k, v in evaluated.get("generation_config", {}).items() if k in GENERATION_KEYS}}
    checks = {k: "unverified" if actual[k] is None or expected[k] is None else "match" if actual[k] == expected[k] else "mismatch" for k in expected}
    if report.get("model_name") != actual["model"]:
        checks["report_model"] = "mismatch" if report.get("model_name") and actual["model"] else "unverified"
    passed = score >= threshold if direction == "higher" else score <= threshold
    status = "fail" if "mismatch" in checks.values() else "unverified" if "unverified" in checks.values() else "pass" if passed else "fail"
    if anonymous_trace:
        status = "not_applicable"
    result = {"status": status, "identity": expected, "identity_checks": checks, "score": score, "threshold": threshold, "direction": direction,
            "metric": settings["metric"], "score_passed": passed, "tool": "EvalScope", "tool_version": settings["tool_version"],
            "dataset": report.get("dataset_name"), "scoring_method": settings["metric"],
            "report": str(report_path), "evaluation_config": str(config_path)}
    if "samples" in settings:
        if not isinstance(settings["samples"], str) or not settings["samples"]:
            raise ValueError("quality samples must be a path")
        sample_path = (base / settings["samples"]).resolve(strict=True)
        result["samples_file"] = str(sample_path)
        result["samples"] = _quality_samples(sample_path, settings["metric"])
    return result


def _quality_samples(path: Path, metric: str) -> list[dict]:
    """JSONL rows sharing request_id with normalized dataset samples.

    sample_id is an alias: a row may omit either id and the other is copied.
    """
    rows = []
    seen = set()
    for line_no, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"quality sample line {line_no} is not JSON") from exc
        if not isinstance(item, dict):
            raise ValueError(f"quality sample line {line_no} must be an object")
        unknown = set(item) - {"request_id", "sample_id", "metric", "score"}
        if unknown:
            raise ValueError("unknown quality sample field: " + ", ".join(sorted(unknown)))
        request_id = item.get("request_id", item.get("sample_id"))
        sample_id = item.get("sample_id", request_id)
        row_metric = item.get("metric", metric)
        score = item.get("score")
        _sample_id(request_id, "request_id", line_no)
        _sample_id(sample_id, "sample_id", line_no)
        if not isinstance(row_metric, str) or not row_metric:
            raise ValueError(f"quality sample line {line_no} metric must be text")
        if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score):
            raise ValueError(f"quality sample line {line_no} score must be a finite number")
        key = (request_id, row_metric)
        if key in seen:
            raise ValueError(f"duplicate quality sample {request_id} metric {row_metric}")
        seen.add(key)
        rows.append({"request_id": request_id, "sample_id": sample_id, "metric": row_metric, "score": float(score)})
    return rows


def _sample_id(value, name: str, line_no: int) -> None:
    if not isinstance(value, str) or not value or len(value) > 4096:
        raise ValueError(f"quality sample line {line_no} {name} must be non-empty text")
