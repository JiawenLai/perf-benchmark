"""Read-only launch preview: a fixed allowlist, never raw configuration."""

import math

import yaml

from .redaction import contains_secret


_CACHE_WARMUP_FIELDS = {"first_turns": ("sessions",), "token_prefix": ("tokens", "max_requests", "sessions"),
                       "dataset": ("sessions", "max_tokens")}


def config_summary(path):
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or not isinstance(raw.get("pipeline"), dict):
            raise ValueError
        pipeline = raw["pipeline"]
        bindings = {stage: pipeline.get(stage, {}) for stage in ("loader", "normalization", "executor", "scheduler")}
        if any(not isinstance(binding, dict) or not isinstance(binding.get("settings", {}), dict)
               for binding in bindings.values()):
            raise ValueError
        executor, loader, scheduler = (bindings[stage].get("settings", {}) for stage in ("executor", "loader", "scheduler"))
        stop, load, sweep = (scheduler.get(key, {}) for key in ("stop", "load", "sweep"))
        if any(not isinstance(value, dict) for value in (stop, load, sweep)):
            raise ValueError
    except (OSError, UnicodeError, ValueError, yaml.YAMLError):
        # Parser errors may quote credentials or arbitrary YAML source lines.
        raise ValueError("cannot read config summary") from None

    fields = []

    def add(name, value):
        if isinstance(value, str):
            value = value if value.strip() and len(value) <= 200 and not contains_secret(value) and "://" not in value else None
        elif isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            value = None
        fields.append({"field": name, "value": value})

    add("model", executor.get("model"))
    add("protocol", bindings["executor"].get("plugin"))
    add("dataset", loader.get("dataset"))
    add("split", loader.get("split"))
    add("normalization", bindings["normalization"].get("plugin"))
    add("scheduler", bindings["scheduler"].get("plugin"))
    for key in ("max_concurrency", "max_active_sessions", "request_rate", "session_rate"):
        if key in scheduler:
            add(key, scheduler[key])
    for key in ("session_count", "duration_s"):
        if key in stop:
            add(key, stop[key])
    for key in ("ramp_up_s", "hold_s"):
        if key in load:
            add(key, load[key])
    if sweep:
        add("sweep_axis", sweep.get("axis"))
        values = sweep.get("values")
        if isinstance(values, list):
            numeric = all(not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
                          for value in values)
            add("sweep_values", ", ".join(map(str, values)) if numeric else None)
    application = raw.get("application")
    preparation = application.get("preparation") if isinstance(application, dict) else None
    cache_warmup = preparation.get("cache_warmup") if isinstance(preparation, dict) else None
    source = cache_warmup.get("source") if isinstance(cache_warmup, dict) else None
    if isinstance(source, str) and source in _CACHE_WARMUP_FIELDS:
        add("cache_warmup_source", source)
        for key in _CACHE_WARMUP_FIELDS[source]:
            value = cache_warmup.get(key)
            if type(value) is int and abs(value) < 2**53:
                add(f"cache_warmup_{key}", value)
        for key in ("repeats", "concurrency", "request_limit"):
            value = cache_warmup.get(key)
            if type(value) is int and abs(value) < 2**53:
                add(f"cache_warmup_{key}", value)
        if "destinations" in cache_warmup:
            destinations = cache_warmup["destinations"]
            if isinstance(destinations, list):
                add("cache_warmup_destinations", len(destinations))
                add("cache_warmup_routing_mode", "explicit_destinations")
    return {"items": fields}
